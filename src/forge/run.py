"""``forge run``: every stage of a trial for every document of its corpus,
then the stored forms (contract/README.md, section 9).

For each document the stages run in trial order, and each one gets the
outputs of the stages it reads. A failed stage is recorded and the run goes
on: the stages after it run with whatever upstream files exist. Nothing is
stored for a failure, so the next run tries again.

At the end the run writes ``out/<trial>/assertions.jsonl`` with ``stack``
filled on every row, ``out/<trial>/run_report.json``, the trial's committed
``results/summary.json``, and the generated ``trials/index.json``. The exit
code is 1 when anything failed.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

import forge_contract as kc

from forge.cache import RUN_REPORT_FILE, now_iso, read_json, write_json
from forge.component import load_components
from forge.docker import Docker
from forge.errors import HarnessError
from forge.paths import Repo
from forge.report import StageRecord
from forge.stage import StageOptions, StageRunner
from forge.trial import Trial, coverage_warnings, load_trial

Row = dict[str, Any]
MAX_MISMATCH_EXAMPLES = 20
#: The fixed keys of ``results/summary.json`` (ADR-0003), in order.
SUMMARY_KEYS = (
    "trial",
    "trial_hash",
    "title",
    "corpus",
    "schema",
    "stages",
    "doc_ids",
    "gpus",
    "cache",
    "started",
    "finished",
    "duration_s",
    "stage_runs",
    "cached",
    "failed",
    "rows",
    "rows_by_stage",
    "rows_by_type",
    "stage_seconds_s",
    "stage_gpu_delta_mib",
    "type_mismatches",
    "contract",
    "runner",
)


def runner_version() -> str:
    try:
        return package_version("kg-forge")
    except PackageNotFoundError:  # a source tree without an installed dist
        return "0"


def resolve_docs(repo: Repo, corpus: str, doc_ids: Sequence[str] | None) -> list[str]:
    """The documents to run: those named, or every parsed document of the
    corpus."""
    if doc_ids:
        missing = [
            doc_id for doc_id in doc_ids if not repo.sentences_path(corpus, doc_id).is_file()
        ]
        if missing:
            raise HarnessError(
                f"no parsed document for: {', '.join(missing)} in corpus/{corpus}/sentences/"
            )
        return list(doc_ids)
    found = repo.corpus_doc_ids(corpus)
    if not found:
        raise HarnessError(
            f"no parsed documents in corpus/{corpus}/sentences/; parse the corpus first"
        )
    return found


def load_docs(repo: Repo, corpus: str, doc_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """The parsed documents of the run. One that breaks the contract stops
    the run before any container starts."""
    docs: dict[str, dict[str, Any]] = {}
    for doc_id in doc_ids:
        path = repo.sentences_path(corpus, doc_id)
        try:
            docs[doc_id] = kc.load_sentences(str(path))
        except (kc.ContractError, OSError, ValueError) as error:
            raise HarnessError(f"{repo.rel(path)} is not a usable document: {error}") from error
    return docs


def type_mismatches(rows: Sequence[Row], schema: kc.Schema) -> dict[str, Any]:
    """Relation rows whose endpoint types break what the schema expects of
    their label (contract/README.md, section 3). They are counted, not
    dropped."""
    by_relation: Counter[str] = Counter()
    examples: list[dict[str, str]] = []
    for row in rows:
        if row["record_type"] != "relation" or not row["predicate"]:
            continue
        definition = schema.relations.get(row["predicate"])
        if definition is None:
            continue
        broken = [
            f"{side}_type {row[f'{side}_type']!r}, expected one of {', '.join(definition[side])}"
            for side in ("subject", "object")
            if definition.get(side)
            and row[f"{side}_type"]
            and row[f"{side}_type"] not in definition[side]
        ]
        if not broken:
            continue
        by_relation[row["predicate"]] += 1
        if len(examples) < MAX_MISMATCH_EXAMPLES:
            examples.append(
                {
                    "sent_id": row["sent_id"],
                    "triple": f"{row['subject']} | {row['predicate']} | {row['object']}",
                    "problem": "; ".join(broken),
                }
            )
    return {
        "total": sum(by_relation.values()),
        "by_relation": dict(sorted(by_relation.items())),
        "examples": examples,
    }


def merged_rows(
    trial: Trial,
    schema: kc.Schema,
    docs: dict[str, dict[str, Any]],
    outputs: dict[tuple[str, str], Path | None],
    per_stage: dict[str, int],
    surviving: dict[str, int],
) -> list[Row]:
    """Every stored row of the run, ``stack`` filled and validated again.
    ``per_stage`` collects the rows each stage truly emitted, in stage order;
    ``surviving`` the rows that reach the aggregate — a stage named by a
    later stage's ``replaces`` (ADR-0005) contributes none."""
    superseded = {name for spec in trial.stages for name in spec.replaces}
    rows: list[Row] = []
    for doc_id, doc in docs.items():
        index = kc.sentence_index(doc)
        for spec in trial.stages:
            path = outputs.get((spec.name, doc_id))
            if path is None:
                continue
            stage_rows = kc.read_assertions(str(path), sentences=index, schema=schema)
            per_stage[spec.name] += len(stage_rows)
            if spec.name in superseded:
                continue
            surviving[spec.name] += len(stage_rows)
            for row in stage_rows:
                row["stack"] = trial.name
                rows.append(row)
    problems = kc.validate_rows(rows, schema=schema, require_stack=True)
    if problems:
        raise HarnessError(f"stored rows do not pass the contract: {'; '.join(problems[:5])}")
    return rows


def run_report(
    trial: Trial,
    trial_hash: str,
    doc_ids: Sequence[str],
    options: StageOptions,
    started: str,
    seconds: float,
    records: Sequence[StageRecord],
    rows: Sequence[Row],
    per_stage_rows: dict[str, int],
    schema: kc.Schema,
) -> dict[str, Any]:
    """``run_report.json``. Its top level holds no key that the evaluation's
    reader takes for a record; the records are the list under ``records``.
    ``rows_by_stage`` holds each stage's true emitted count, even for a stage
    a later ``replaces`` supersedes (ADR-0005)."""
    return {
        "trial": trial.name,
        "trial_hash": trial_hash,
        "title": trial.title,
        "corpus": trial.corpus,
        "schema": str(trial.schema),
        "stages": [spec.name for spec in trial.stages],
        "gpus": options.gpus,
        "no_cache": options.no_cache,
        "started": started,
        "finished": now_iso(),
        "duration_s": round(seconds, 3),
        "doc_ids": list(doc_ids),
        "n_records": len(records),
        "n_cached": sum(1 for record in records if record.cached),
        "n_failed": sum(1 for record in records if record.failed),
        "rows": len(rows),
        "rows_by_stage": dict(sorted(per_stage_rows.items())),
        "type_mismatches": type_mismatches(rows, schema),
        "records": [record.to_json() for record in records],
    }


def summary(
    trial: Trial,
    trial_hash: str,
    doc_ids: Sequence[str],
    options: StageOptions,
    started: str,
    duration_s: float,
    records: Sequence[StageRecord],
    rows: Sequence[Row],
    per_stage_rows: dict[str, int],
    mismatches: int,
    schema: kc.Schema,
) -> dict[str, Any]:
    """``results/summary.json``: the fixed-key schema of ADR-0003. Metrics a
    scorer computes join later, as new keys of this same schema.
    ``rows_by_stage`` counts only rows surviving into the aggregate
    (ADR-0005)."""
    stage_seconds = {
        spec.name: round(sum(record.seconds for record in records if record.stage == spec.name), 3)
        for spec in trial.stages
    }
    gpu_deltas = {
        spec.name: [
            record.gpu_mib.get("delta_mib")
            for record in records
            if record.stage == spec.name and record.gpu_mib.get("delta_mib") is not None
        ]
        for spec in trial.stages
    }
    content: dict[str, Any] = {
        "trial": trial.name,
        "trial_hash": trial_hash,
        "title": trial.title,
        "corpus": trial.corpus,
        "schema": str(trial.schema),
        "stages": [spec.name for spec in trial.stages],
        "doc_ids": list(doc_ids),
        "gpus": options.gpus,
        "cache": not options.no_cache,
        "started": started,
        "finished": now_iso(),
        "duration_s": round(duration_s, 3),
        "stage_runs": len(records),
        "cached": sum(1 for record in records if record.cached),
        "failed": sum(1 for record in records if record.failed),
        "rows": len(rows),
        "rows_by_stage": dict(sorted(per_stage_rows.items())),
        "rows_by_type": dict(sorted(kc.summarize(rows).items())),
        "stage_seconds_s": stage_seconds,
        "stage_gpu_delta_mib": {
            name: max(values) if values else None for name, values in gpu_deltas.items()
        },
        "type_mismatches": mismatches,
        "contract": kc.__version__,
        "runner": runner_version(),
    }
    if list(content) != list(SUMMARY_KEYS):
        raise AssertionError("summary keys drifted from SUMMARY_KEYS")
    return content


def build_index(repo: Repo) -> list[dict[str, Any]]:
    """``trials/index.json``: one row per trial, its latest summary, sorted
    by trial name. Generated, never hand-edited; the trial hash is the join
    key."""
    rows: list[dict[str, Any]] = []
    for name in repo.trial_names():
        path = repo.results_path(name)
        if path.is_file():
            rows.append(read_json(path))
    write_json(repo.index_path(), rows)
    return rows


def run_trial(
    repo: Repo,
    name: str,
    docs_filter: Sequence[str] | None,
    options: StageOptions | None = None,
    docker: Docker | None = None,
    log: Callable[[str], None] = print,
) -> int:
    """Run one trial. Returns the exit code: 0 when every stage of every
    document succeeded or was cached, 1 otherwise."""
    repo.require()
    trial = load_trial(repo, name)
    for warning in coverage_warnings(trial, load_components(repo)):
        log(f"warning: {warning}")
    doc_ids = resolve_docs(repo, trial.corpus, docs_filter)
    docs = load_docs(repo, trial.corpus, doc_ids)
    options = options or StageOptions()
    runner = StageRunner(repo, trial, docker, options, log)
    trial_hash = runner.prepare()

    log(
        f"{name}: trial {trial_hash[:12]} - {len(trial.stages)} stage(s) on {len(doc_ids)} "
        f"document(s); GPU {'on' if options.gpus else 'off'}; "
        f"cache {'ignored' if options.no_cache else 'on'}"
    )
    started, clock = now_iso(), time.perf_counter()
    records: list[StageRecord] = []
    outputs: dict[tuple[str, str], Path | None] = {}
    for doc_id in doc_ids:
        for spec in trial.stages:
            upstream: dict[str, Path | None] = {}
            for read in spec.reads:
                upstream[read] = outputs.get((read, doc_id))
            record, path = runner.run(doc_id, docs[doc_id], spec, upstream)
            outputs[(spec.name, doc_id)] = path
            records.append(record)
            log("  " + record.one_line())

    per_stage_rows: dict[str, int] = {spec.name: 0 for spec in trial.stages}
    surviving_rows: dict[str, int] = {spec.name: 0 for spec in trial.stages}
    rows = merged_rows(trial, runner.schema, docs, outputs, per_stage_rows, surviving_rows)
    out = repo.out_dir(name)
    written_path = out / "assertions.jsonl"
    kc.write_assertions(rows, str(written_path), require_stack=True)
    report = run_report(
        trial,
        trial_hash,
        doc_ids,
        options,
        started,
        time.perf_counter() - clock,
        records,
        rows,
        per_stage_rows,
        runner.schema,
    )
    write_json(out / RUN_REPORT_FILE, report)
    summary_content = summary(
        trial,
        trial_hash,
        doc_ids,
        options,
        started,
        time.perf_counter() - clock,
        records,
        rows,
        surviving_rows,
        report["type_mismatches"]["total"],
        runner.schema,
    )
    write_json(repo.results_path(name), summary_content)
    build_index(repo)

    log(f"  {len(rows)} row(s) in {repo.rel(written_path)}")
    log(f"  report: {repo.rel(out / RUN_REPORT_FILE)}")
    log(f"  summary: {repo.rel(repo.results_path(name))}; index: {repo.rel(repo.index_path())}")
    mismatches = report["type_mismatches"]
    if mismatches["total"]:
        log(
            f"  {mismatches['total']} relation row(s) break a label's expected types: "
            + ", ".join(f"{label} {count}" for label, count in mismatches["by_relation"].items())
        )
    failed = [record for record in records if record.failed]
    for record in failed:
        log(f"FAIL {record.stage} {record.doc_id}: {record.outcome}: {record.error}")
        if record.stderr_tail:
            log("  stderr tail:\n    " + record.stderr_tail.replace("\n", "\n    "))
    log(
        f"{name}: {len(records) - len(failed)} of {len(records)} stage run(s) ok "
        f"({sum(1 for record in records if record.cached)} cached), {len(failed)} failed"
    )
    return 1 if failed else 0
