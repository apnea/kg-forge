"""Running one stage of a trial for one document, through the cache.

The order is the cache rule of contract/README.md, section 8: compute the
key, return a stored output when its key matches, else run the stage and
store what it produced. A failure is recorded and nothing is stored, so the
next run tries again.

Every kind runs the same command line (contract/README.md, section 6): a
script that reads ``--input`` sentences, ``--schema``, ``--upstream`` and
writes ``--output``. A job stage launches one container. A service or host
stage runs the component's own code in the forge's environment as a
subprocess; a service stage first health-checks the service template its
component names, and passes the endpoint as ``--endpoint``. All three are
timed, and all get their GPU memory sampled while they run.

A stage consumes the record types its component declares: the runner stages
one ``<record_type>.assertions.jsonl`` per type from the outputs of the
stages it reads (possibly empty), so component code never needs to know
stage names.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import forge_contract as kc

from forge.cache import (
    ASSERTIONS_FILE,
    META_FILE,
    CacheKey,
    config_digest,
    digest_bytes,
    digest_object,
    every_file,
    harness_code_hash,
    hash_code,
    input_digest,
    now_iso,
    sha256_file,
    version_of,
    write_json,
)
from forge.component import Component, load_components
from forge.docker import Docker, Mount, container_command, host_user, job_command, param_flags, tail
from forge.errors import HarnessError
from forge.gpu import GpuReading, GpuSampler
from forge.paths import Repo
from forge.report import CACHED, FAILED, OK, StageRecord
from forge.service import ServiceTemplate, load_services, probe
from forge.trial import StageSpec, Trial

RUNNER_NAME = "forge"
#: One health probe waits at most this long, whatever the request timeout.
PROBE_LIMIT = 30.0
UPSTREAM_SUFFIX = ".assertions.jsonl"


@dataclass
class StageOptions:
    """How stages run."""

    gpus: bool = False
    no_cache: bool = False
    #: Wall-clock limit for one stage invocation; 0 means no limit.
    job_timeout: float = 3600.0
    #: Limit for one health probe of a service.
    request_timeout: float = 300.0
    #: The ``--user`` a job container runs as.
    user: str = field(default_factory=host_user)


def store_stage(
    cache_dir: Path,
    meta: dict[str, Any],
    rows: list[dict[str, Any]] | None,
    source: Path | None = None,
) -> None:
    """Put ``assertions.jsonl`` and ``meta.json`` in ``cache_dir`` in one
    step, so a half-written entry is never visible under its final name.
    ``source`` is a file to copy; without it, ``rows`` are written."""
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = cache_dir.parent / f".staging-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        if source is not None:
            shutil.copyfile(source, staging / ASSERTIONS_FILE)
        else:
            kc.write_assertions(rows or [], str(staging / ASSERTIONS_FILE))
        write_json(staging / META_FILE, meta)
        if cache_dir.exists():
            shutil.rmtree(cache_dir)
        os.replace(staging, cache_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


class StageRunner:
    """Runs the stages of one trial. One per ``forge run``: it remembers the
    image ids and the code hashes it has looked up, and knows the trial
    hash once :meth:`prepare` has run."""

    def __init__(
        self,
        repo: Repo,
        trial: Trial | None,
        docker: Docker | None = None,
        options: StageOptions | None = None,
        log: Callable[[str], None] = lambda message: None,
    ) -> None:
        self.repo = repo
        self.trial = trial
        self.schema_path = trial.schema if trial is not None else repo.path("schema", "schema.json")
        self.schema = kc.load_schema(str(self.schema_path)) if trial is not None else None
        self.docker = docker or Docker()
        self.options = options or StageOptions()
        self.components = load_components(repo)
        self.services = load_services(repo)
        self._log = log
        self._image_ids: dict[str, str | None] = {}
        self._code_hashes: dict[tuple[str, str], str] = {}
        self.stage_versions: dict[str, str] = {}
        self.trial_hash: str | None = None

    # -- lookups ------------------------------------------------------------

    def image_id(self, image: str) -> str | None:
        if image not in self._image_ids:
            self._image_ids[image] = self.docker.image_id(image)
        return self._image_ids[image]

    def code_hash(self, component: Component, kind: str) -> str:
        """A hash of the component's code. A service or host stage runs code
        in the forge's environment, so its version also covers the forge's
        own modules."""
        cached = self._code_hashes.get((component.name, kind))
        if cached is None:
            code = hash_code(self.repo, (component.code,))
            if kind != "job":
                code = digest_bytes(
                    [code.encode("ascii"), harness_code_hash(self.repo).encode("ascii")]
                )
            self._code_hashes[(component.name, kind)] = code
        return cached or ""

    def stage_image(self, spec: StageSpec) -> str | None:
        """The image a stage runs in: the job's own, or the service
        template's. A host stage runs on the host: no image."""
        component = self.components[spec.component]
        if spec.kind == "job":
            return component.image
        if spec.kind == "service":
            template = self.services[spec.service or ""]
            return template.image
        return None

    # -- preparation ------------------------------------------------------------

    def resolved_config(self) -> dict[str, Any]:
        """The resolved trial config the trial hash digests. A stage's
        ``replaces`` appears only when the stage has one: a trial without
        ``replaces`` hashes byte-identically to before the key existed
        (ADR-0005)."""
        if self.trial is None:  # pragma: no cover - warmup has no trial hash
            raise HarnessError("a trial is needed for the trial hash")
        return {
            "name": self.trial.name,
            "title": self.trial.title,
            "corpus": self.trial.corpus,
            "schema": self.repo.rel(self.trial.schema),
            "settings": dict(self.trial.settings),
            "stages": [
                {
                    "stage": spec.name,
                    "component": spec.component,
                    "kind": spec.kind,
                    "params": spec.params,
                    "reads": list(spec.reads),
                    "service": spec.service,
                    **({"replaces": list(spec.replaces)} if spec.replaces else {}),
                }
                for spec in self.trial.stages
            ],
        }

    def prepare(self) -> str:
        """Compute every stage's version and the trial hash, before anything
        runs. A missing image surfaces later, as that stage's recorded
        failure."""
        if self.trial is None:  # pragma: no cover - warmup has no trial hash
            raise HarnessError("a trial is needed for the trial hash")
        for spec in self.trial.stages:
            component = self.components[spec.component]
            image = self.stage_image(spec)
            image_id = self.image_id(image) if image is not None else None
            self.stage_versions[spec.name] = version_of(
                image_id, self.code_hash(component, spec.kind)
            )
        resolved = self.resolved_config()
        corpus_dir = self.repo.corpus_path(self.trial.corpus)
        corpus_hashes = [
            (self.repo.rel(path), sha256_file(path)) for path in every_file(corpus_dir)
        ]
        self.trial_hash = digest_object(
            {
                "trial": resolved,
                "stages": [
                    (spec.name, self.stage_versions[spec.name]) for spec in self.trial.stages
                ],
                "corpus": corpus_hashes,
                "schema": sha256_file(self.trial.schema),
                "contract": kc.__version__,
            }
        )
        return self.trial_hash

    # -- one stage ------------------------------------------------------------

    def run(
        self,
        doc_id: str,
        doc: dict[str, Any],
        spec: StageSpec,
        upstream: Mapping[str, Path | None],
    ) -> tuple[StageRecord, Path | None]:
        """Run ``spec`` for one document. ``upstream`` maps each stage name
        it reads to the file that stands for it, or to ``None``.

        Returns the record and the stored ``assertions.jsonl``, which is
        ``None`` when the stage failed.
        """
        component = self.components[spec.component]
        record = StageRecord(stage=spec.name, doc_id=doc_id, kind=spec.kind)
        sentences_path = self.repo.sentences_path(self._corpus(), doc_id)
        image = self.stage_image(spec)
        image_id = self.image_id(image) if image is not None else None
        if spec.kind == "job" and image_id is None:
            return self._failed(
                record,
                "image_missing",
                f"image {image} is not installed (build it with: forge images)",
            )
        script_path = self.repo.resolve(component.code) / (component.script or "")
        if spec.kind != "job" and not script_path.is_file():
            return self._failed(
                record, "crash", f"the component code {self.repo.rel(script_path)} is missing"
            )

        inputs = [("sentences", sha256_file(sentences_path))]
        for name in spec.reads:
            path = upstream.get(name)
            inputs.append((f"upstream:{name}", sha256_file(path) if path is not None else None))
        key = CacheKey(
            component=component.name,
            version=version_of(image_id, self.code_hash(component, spec.kind)),
            config_hash=config_digest(
                self.repo,
                spec.params,
                self.schema_path,
                {} if spec.kind == "job" else {"contract": kc.__version__},
            ),
            input_hash=input_digest(inputs),
        )
        cache_dir = key.dir(self.repo.cache_root())
        record.version, record.config_hash, record.input_hash = (
            key.version,
            key.config_hash,
            key.input_hash,
        )
        record.cache_dir = self.repo.rel(cache_dir)

        if not self.options.no_cache and (stored := self._stored(cache_dir, doc)) is not None:
            record.status, record.cached, record.seconds, record.exit_code = CACHED, True, 0.0, 0
            record.rows, record.rows_by_type = len(stored), kc.summarize(stored)
            record.gpu_mib = GpuReading(None, None, 0).as_json()  # nothing ran, nothing was read
            return record, cache_dir / ASSERTIONS_FILE

        if spec.kind == "job":
            return self._run_job(component, spec, doc, sentences_path, upstream, record, cache_dir)
        return self._run_local(component, spec, doc, sentences_path, upstream, record, cache_dir)

    def _corpus(self) -> str:
        return self.trial.corpus if self.trial is not None else ""

    # -- the cache --------------------------------------------------------------

    def _stored(self, cache_dir: Path, doc: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The rows of a cached output, or ``None`` when there is none or it
        no longer validates."""
        path = cache_dir / ASSERTIONS_FILE
        if not path.is_file():
            return None
        try:
            return kc.read_assertions(
                str(path),
                sentences=kc.sentence_index(doc),
                schema=self.schema,
            )
        except (kc.ContractError, OSError, ValueError) as error:
            self._log(
                f"{self.repo.rel(path)} is cached but unreadable; the stage runs again: {error}"
            )
            return None

    def _store(
        self,
        cache_dir: Path,
        record: StageRecord,
        rows: list[dict[str, Any]],
        meta: dict[str, Any],
        source: Path | None,
    ) -> tuple[StageRecord, Path]:
        store_stage(cache_dir, meta, rows, source)
        record.status, record.exit_code, record.rows = OK, 0, len(rows)
        record.rows_by_type = kc.summarize(rows)
        return record, cache_dir / ASSERTIONS_FILE

    def _failed(self, record: StageRecord, outcome: str, error: str) -> tuple[StageRecord, None]:
        record.status, record.outcome, record.error = FAILED, outcome, error[:1000]
        return record, None

    def _meta(
        self, component: Component, spec: StageSpec, record: StageRecord, doc_id: str
    ) -> dict[str, Any]:
        return {
            "component": component.name,
            "kind": spec.kind,
            "image": self.stage_image(spec),
            "trial": self.trial.name if self.trial is not None else None,
            "trial_hash": self.trial_hash,
            "doc_id": doc_id,
            "params": spec.params,
            "command": record.command,
            "exit_code": record.exit_code,
            "seconds": round(record.seconds, 3),
            "stderr_tail": record.stderr_tail,
            "stdout_tail": record.stdout_tail,
            "gpu_mib": record.gpu_mib,
            "stats": record.details,
            "version": record.version,
            "config_hash": record.config_hash,
            "input_hash": record.input_hash,
            "created": now_iso(),
        }

    # -- upstream staging ------------------------------------------------------------

    def _stage_upstream(
        self,
        component: Component,
        spec: StageSpec,
        upstream: Mapping[str, Path | None],
        target: Path,
    ) -> None:
        """One ``<record_type>.assertions.jsonl`` per consumed type: the rows
        of that type from every stage this one reads, in reads order. Empty
        when nothing upstream produced the type — the file still exists, so
        component code never special-cases absence."""
        target.mkdir(parents=True, exist_ok=True)
        for record_type in component.consumes:
            rows: list[dict[str, Any]] = []
            for name in spec.reads:
                path = upstream.get(name)
                if path is None:
                    continue
                with open(path, encoding="utf-8") as handle:
                    for line in handle:
                        if not line.strip():
                            continue
                        row = json.loads(line)
                        if row.get("record_type") == record_type:
                            rows.append(row)
            kc.write_assertions(rows, str(target / f"{record_type}{UPSTREAM_SUFFIX}"))

    # -- jobs -----------------------------------------------------------------

    def _run_job(
        self,
        component: Component,
        spec: StageSpec,
        doc: dict[str, Any],
        sentences_path: Path,
        upstream: Mapping[str, Path | None],
        record: StageRecord,
        cache_dir: Path,
    ) -> tuple[StageRecord, Path | None]:
        return self.launch_job(
            record,
            component,
            spec,
            doc,
            sentences_path,
            upstream,
            collect=lambda produced: self._collect(
                component, spec, doc, record, cache_dir, produced
            ),
        )

    def launch_job(
        self,
        record: StageRecord,
        component: Component,
        spec: StageSpec | None,
        doc: dict[str, Any],
        sentences_path: Path,
        upstream: Mapping[str, Path | None],
        collect: Callable[[Path], tuple[StageRecord, Path | None]] | None = None,
        network: bool = False,
    ) -> tuple[StageRecord, Path | None]:
        """Run one job container for one document and fill ``record``.

        The container gets the layout of contract/README.md, section 6. It
        runs with ``--network none`` unless ``network`` is set, which only
        warm-up does. ``collect`` sees the file the container wrote, before
        the temporary directory goes; by default the file is validated and
        returned. A failed container is never collected. ``spec`` is None
        for warm-up, which passes its own params instead.
        """
        doc_id = doc["doc_id"]
        name = f"{RUNNER_NAME}-{component.name}-{doc_id}-{uuid.uuid4().hex[:6]}"
        code_dir = self.repo.resolve(component.code)
        if not code_dir.is_dir():
            return self._failed(
                record, "crash", f"code directory {self.repo.rel(code_dir)} is missing"
            )
        params = spec.params if spec is not None else {}
        with tempfile.TemporaryDirectory(prefix="forge-job-", ignore_cleanup_errors=True) as tmp:
            upstream_dir, output_dir = Path(tmp) / "upstream", Path(tmp) / "out"
            upstream_dir.mkdir()
            output_dir.mkdir()
            if spec is not None:
                self._stage_upstream(component, spec, upstream, upstream_dir)
            mounts = [
                Mount(str(sentences_path), "/input/sentences.json"),
                Mount(str(self.schema_path), "/input/schema.json"),
                Mount(str(upstream_dir), "/input/upstream"),
                Mount(str(output_dir), "/output", "rw"),
                Mount(str(code_dir), "/work"),
            ]
            argv = job_command(
                component.image or "",
                container_command(component.script or "", params),
                mounts,
                volumes=component.volumes,
                name=name,
                gpus=self.options.gpus,
                network=network,
                user=self.options.user,
            )
            record.command = argv
            with GpuSampler() as sampler:
                started = time.perf_counter()
                done, timed_out = self.docker.run(argv, self.options.job_timeout or None)
                record.seconds = time.perf_counter() - started
            record.gpu_mib = sampler.reading().as_json()
            if timed_out:
                self.docker.remove(name)
                limit = self.options.job_timeout
                return self._failed(
                    record,
                    "timeout",
                    f"the container hit the limit of {limit:.0f} s and was removed",
                )
            if done is None:  # pragma: no cover - Docker.run returns one or the other
                return self._failed(record, "crash", "docker run did not finish")
            record.exit_code = done.returncode
            record.stdout_tail, record.stderr_tail = tail(done.stdout), tail(done.stderr)
            if done.returncode != 0:
                outcome = "contract_error" if done.returncode == 2 else "crash"
                return self._failed(record, outcome, f"exit code {done.returncode}")
            produced = output_dir / ASSERTIONS_FILE
            if not produced.is_file():
                return self._failed(
                    record, "crash", "the container exited 0 but wrote no /output/assertions.jsonl"
                )
            if collect is not None:
                return collect(produced)
            rows = self._read_rows(produced, doc)
            if isinstance(rows, str):
                return self._failed(record, "contract_error", rows)
            record.status, record.exit_code, record.rows = OK, 0, len(rows)
            record.rows_by_type = kc.summarize(rows)
            return record, produced

    def _read_rows(self, produced: Path, doc: dict[str, Any]) -> list[dict[str, Any]] | str:
        """The rows of a file a container wrote: validated, or the problem."""
        try:
            return kc.read_assertions(
                str(produced), sentences=kc.sentence_index(doc), schema=self.schema
            )
        except PermissionError as error:
            return f"cannot read what the container wrote: {error}"
        except (kc.ContractError, OSError, ValueError) as error:
            return str(error)

    def _collect(
        self,
        component: Component,
        spec: StageSpec,
        doc: dict[str, Any],
        record: StageRecord,
        cache_dir: Path,
        produced: Path,
    ) -> tuple[StageRecord, Path | None]:
        """Validate what the container wrote, then store it in the cache."""
        rows = self._read_rows(produced, doc)
        if isinstance(rows, str):
            return self._failed(record, "contract_error", rows)
        try:
            return self._store(
                cache_dir,
                record,
                rows,
                self._meta(component, spec, record, doc["doc_id"]),
                produced,
            )
        except OSError as error:
            return self._failed(record, "crash", f"cannot store the output: {error}")

    # -- service and host stages -------------------------------------------------

    def endpoint(self, spec: StageSpec, template: ServiceTemplate) -> str:
        """The endpoint a service stage talks to: the trial's override for
        the template, else the template's own."""
        override = None
        if self.trial is not None:
            override = (self.trial.settings.get("endpoints") or {}).get(spec.service)
        return override or template.base_url()

    def _run_local(
        self,
        component: Component,
        spec: StageSpec,
        doc: dict[str, Any],
        sentences_path: Path,
        upstream: Mapping[str, Path | None],
        record: StageRecord,
        cache_dir: Path,
    ) -> tuple[StageRecord, Path | None]:
        """A service or host stage: the component's own code runs in the
        forge's environment, with the same command line a container gets."""
        base_url: str | None = None
        if spec.kind == "service":
            template = self.services[spec.service or ""]
            base_url = self.endpoint(spec, template)
            health = template.health_url(base_url)
            if not probe(health, timeout=min(self.options.request_timeout, PROBE_LIMIT)):
                return self._failed(
                    record,
                    "service_error",
                    f"the {spec.service} service at {base_url} is not ready "
                    f"(its probe {health}); start it with: forge services up {spec.service}",
                )
        code_dir = self.repo.resolve(component.code)
        with tempfile.TemporaryDirectory(prefix="forge-local-", ignore_cleanup_errors=True) as tmp:
            upstream_dir, output_dir = Path(tmp) / "upstream", Path(tmp) / "out"
            self._stage_upstream(component, spec, upstream, upstream_dir)
            output_dir.mkdir()
            produced = output_dir / ASSERTIONS_FILE
            argv = [
                sys.executable,
                str(code_dir / (component.script or "")),
                "--input",
                str(sentences_path),
                "--schema",
                str(self.schema_path),
                "--upstream",
                str(upstream_dir),
                "--output",
                str(produced),
            ]
            if base_url is not None:
                argv += ["--endpoint", base_url]
            argv += param_flags(spec.params)
            record.command = argv
            started = time.perf_counter()
            try:
                with GpuSampler() as sampler:
                    done = subprocess.run(  # the argv is fully built here
                        argv,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=self.options.job_timeout or None,
                        check=False,
                    )
                record.gpu_mib = sampler.reading().as_json()
            except subprocess.TimeoutExpired:
                record.gpu_mib = GpuReading(None, None, 0).as_json()
                record.seconds = time.perf_counter() - started
                limit = self.options.job_timeout
                return self._failed(record, "timeout", f"the stage hit the limit of {limit:.0f} s")
            record.seconds = time.perf_counter() - started
            record.exit_code = done.returncode
            record.stdout_tail, record.stderr_tail = tail(done.stdout), tail(done.stderr)
            if done.returncode != 0:
                outcome = "contract_error" if done.returncode == 2 else "crash"
                return self._failed(record, outcome, f"exit code {done.returncode}")
            rows = self._read_rows(produced, doc)
            if isinstance(rows, str):
                return self._failed(record, "contract_error", rows)
            try:
                return self._store(
                    cache_dir,
                    record,
                    rows,
                    self._meta(component, spec, record, doc["doc_id"]),
                    produced,
                )
            except OSError as error:
                return self._failed(record, "crash", f"cannot store the output: {error}")
