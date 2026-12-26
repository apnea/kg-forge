"""Shared fixtures of the runner tests.

``repo`` builds a small forge in a temporary directory: components with real
code directories, a service template, the schema, and the contract fixture
parsed as the one document of corpus ``standin``. ``fake_docker`` answers
like the Docker client: it records every command line and plays container,
writing the rows of the contract fixture into whatever directory is mounted
at ``/output``. Job stages run through that fake; host and service stages run
their real scripts as subprocesses, exactly as a run would.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from forge.docker import Docker
from forge.paths import Repo

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "contract" / "tests" / "fixtures"

IMAGES = {
    "kgp/gliner:0.1.0": "sha256:" + "a" * 64,
    "kgp/combo:0.1.0": "sha256:" + "b" * 64,
    "kgp/corenlp:4.6.0": "sha256:" + "c" * 64,
}

COMPONENTS = {
    "tie": """
component: tie
description: "fixture job: one coref row"
kind: job
image: kgp/gliner:0.1.0
build: images/gliner/0.1.0
script: tie.py
warmup: warmup.py
volumes: ["kgp_hf_cache:/hf_cache"]
consumes: []
emits: [coref]
""",
    "mark": """
component: mark
description: "fixture job: three entity rows"
kind: job
image: kgp/gliner:0.1.0
build: images/gliner/0.1.0
script: mark.py
warmup: warmup.py
volumes: ["kgp_hf_cache:/hf_cache"]
consumes: []
emits: [entity]
""",
    "bind": """
component: bind
description: "fixture job: three relation rows from upstream"
kind: job
image: kgp/gliner:0.1.0
build: images/gliner/0.1.0
script: bind.py
warmup: warmup.py
volumes: ["kgp_hf_cache:/hf_cache"]
consumes: [entity, coref]
emits: [relation]
""",
    "combo": """
component: combo
description: "fixture job: mixed record types in one output"
kind: job
image: kgp/combo:0.1.0
build: images/combo/0.1.0
script: combo.py
consumes: []
emits: [entity, relation]
""",
    "glue": """
component: glue
description: "fixture service component: relation rows from upstream entities"
kind: service
service: probe
script: glue.py
consumes: [entity]
emits: [relation]
""",
    "echo-host": """
component: echo-host
description: "fixture host component: one entity row"
kind: host
script: echo.py
consumes: []
emits: [entity]
""",
}

TRIALS = {
    "t1": """
trial: t1
title: "Three job stages"
corpus: standin
schema: schema/scierc.json
stages:
  - stage: tie
    component: tie
  - stage: mark
    component: mark
    params: {model: "gliner-community/gliner_medium-v2.5", threshold: 0.5}
  - stage: bind
    component: bind
    reads: [tie, mark]
""",
    "t2": """
trial: t2
title: "A job and a service stage"
corpus: standin
schema: schema/scierc.json
stages:
  - stage: mark
    component: mark
    params: {model: "gliner-community/gliner_medium-v2.5", threshold: 0.5}
  - stage: glue
    component: glue
    reads: [mark]
""",
    "t2r": """
trial: t2r
title: "The service stage on another host"
corpus: standin
schema: schema/scierc.json
settings:
  endpoints: {probe: "http://example.invalid:9000"}
stages:
  - stage: glue
    component: glue
""",
    "t3": """
trial: t3
title: "One mixed-output stage"
corpus: standin
schema: schema/scierc.json
stages:
  - stage: combo
    component: combo
""",
    "t_host": """
trial: t_host
title: "One host stage"
corpus: standin
schema: schema/scierc.json
stages:
  - stage: echo
    component: echo-host
""",
}

SERVICES = {
    "probe": """
service: probe
description: "fixture service template"
image: kgp/corenlp:4.6.0
container_name: forge-probe
restart: unless-stopped
ports: ["127.0.0.1:9000:9000"]
healthcheck:
  url: http://localhost:9000/ready
  interval: 10s
  timeout: 5s
  retries: 6
  start_period: 120s
build: images/corenlp/4.6.0
""",
}

#: Which rows of the contract fixture each script writes, and what it needs.
SCRIPTS = {
    "/work/tie.py": ("tie", ("coref",)),
    "/work/mark.py": ("mark", ("entity",)),
    "/work/bind.py": ("bind", ("relation",)),
    "/work/combo.py": ("combo", ("entity", "relation")),
}

#: Real scripts, run as subprocesses by host and service stages.
REAL_SCRIPTS = {
    "glue.py": '''
"""Fixture service component: one relation row per upstream entity row."""
import forge_contract as kc

parser = kc.job_parser("glue")
parser.add_argument("--endpoint", default=None)
args = parser.parse_args()
doc, schema, upstream = kc.load_job_inputs(args)
rows = [
    kc.relation(
        doc["doc_id"], row["sent_id"], "glue",
        subject=row["subject"], predicate="used-for", raw_predicate="used-for",
        obj=row["subject"], subject_type=row["subject_type"], object_type=row["subject_type"],
        subject_start=row["subject_start"], subject_end=row["subject_end"],
        object_start=row["subject_start"], object_end=row["subject_end"],
    )
    for row in upstream.get("entity", [])
]
kc.finish(rows, args)
''',
    "echo.py": '''
"""Fixture host component: one entity row for the first prose sentence."""
import forge_contract as kc

parser = kc.job_parser("echo")
args = parser.parse_args()
doc, schema, upstream = kc.load_job_inputs(args)
sentence = next(s for s in doc["sentences"] if s["kind"] == "prose")
row = kc.entity(
    doc["doc_id"],
    sentence["sent_id"],
    "echo-host",
    subject=sentence["text"][:12],
    subject_type="Method",
    subject_start=0, subject_end=12,
)
kc.finish([row], args)
''',
}

PLACEHOLDER = "# fixture job code; runs only in the fake docker\n"


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _copy_tree(source: Path, target: Path) -> bool:
    if not source.is_dir():
        return False
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache", ".pytest_cache"),
    )
    return True


@pytest.fixture(autouse=True)
def no_real_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point ``DOCKER_HOST`` at a socket that does not exist, so an
    accidental call to the real daemon fails loudly instead of touching
    this host: on 2026-12-26 a service-lifecycle test started a real
    container that collided with a running service on port 9000. Set
    ``FORGE_TESTS_REAL_DOCKER=1`` to opt out."""
    if os.environ.get("FORGE_TESTS_REAL_DOCKER"):
        return
    monkeypatch.setenv("DOCKER_HOST", "unix:///nonexistent-forge-tests.sock")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """A forge with five components, one service template, five trials, the
    schema and the contract fixture parsed as ``standin_00``."""
    for name, text in COMPONENTS.items():
        base = tmp_path / "components" / name
        (base / "code").mkdir(parents=True)
        (base / "component.yaml").write_text(text.strip("\n") + "\n", encoding="utf-8")
        script = text.split("script: ", 1)[1].split("\n", 1)[0].strip()
        (base / "code" / script).write_text(REAL_SCRIPTS.get(script, PLACEHOLDER), encoding="utf-8")
    for name, text in TRIALS.items():
        path = tmp_path / "trials" / name / "trial.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip("\n") + "\n", encoding="utf-8")
    for name, text in SERVICES.items():
        path = tmp_path / "services" / f"{name}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip("\n") + "\n", encoding="utf-8")
    _copy(REPO_ROOT / "schema" / "scierc.json", tmp_path / "schema" / "scierc.json")
    _copy(
        FIXTURES / "standin_00.sentences.json",
        tmp_path / "corpus" / "standin" / "sentences" / "standin_00.sentences.json",
    )
    _copy_tree(FIXTURES, tmp_path / "contract" / "tests" / "fixtures")
    return Repo(tmp_path)


def add_doc(repo: Repo, doc_id: str = "standin_01") -> Path:
    """A second parsed document: the same sentences under another ``doc_id``."""
    doc = json.loads((FIXTURES / "standin_00.sentences.json").read_text(encoding="utf-8"))
    doc["doc_id"] = doc_id
    for sentence in doc["sentences"]:
        sentence["sent_id"] = sentence["sent_id"].replace("standin_00-", f"{doc_id}-", 1)
    path = repo.sentences_path("standin", doc_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def fixture_rows() -> list[dict[str, Any]]:
    with open(FIXTURES / "standin_00.assertions.jsonl", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def fixture_rows_for(doc_id: str, kinds: tuple[str, ...], component: str) -> list[dict[str, Any]]:
    """The fixture's rows of some record types, re-addressed to a document."""
    rows = []
    for row in fixture_rows():
        if row["record_type"] not in kinds:
            continue
        row = dict(row)
        row["component"] = component
        row["doc_id"] = doc_id
        row["sent_id"] = row["sent_id"].replace("standin_00-", f"{doc_id}-", 1)
        row["object_sent_id"] = row["object_sent_id"].replace("standin_00-", f"{doc_id}-", 1)
        rows.append(row)
    return rows


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def mounts_of(argv: list[str]) -> dict[str, str]:
    """``container path -> host path`` of a ``docker run`` command line."""
    mounts: dict[str, str] = {}
    for position, token in enumerate(argv):
        if token == "-v":
            value = argv[position + 1]
            if ":" in value:
                parts = value.split(":")
                mounts[parts[1]] = parts[0]
    return mounts


#: Options of ``docker run`` that take a value.
OPTIONS_WITH_VALUE = {
    "--name",
    "--user",
    "--network",
    "--entrypoint",
    "-v",
    "--gpus",
    "--env",
    "-e",
    "-w",
}


def image_of(argv: list[str]) -> str:
    """The image a ``docker run`` command line runs: the first word after the
    options that is neither a flag nor the value of one."""
    tokens = iter(argv[2:])
    for token in tokens:
        if token in OPTIONS_WITH_VALUE:
            next(tokens)
        elif not token.startswith("-"):
            return token
    raise AssertionError(f"no image in {argv}")


def script_of(argv: list[str]) -> str:
    """The script a ``docker run`` command line runs, as ``/work/<script>``.
    The volume handover (``--entrypoint python -c``) shows as ``-c``."""
    if "--entrypoint" in argv:
        return "-c"
    return argv[argv.index("python") + 1]


class FakeDocker:
    """Stands in for the Docker client through ``Docker(execute_fn=...)``.

    Every command line is recorded in ``calls``. ``images`` is what is
    installed; ``behaviour`` maps a script (``/work/mark.py``) to a function
    that receives the mounts and the output directory and returns a completed
    process. A script without an entry writes the fixture's rows.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.images: dict[str, str] = dict(IMAGES)
        self.behaviour: dict[
            str, Callable[[dict[str, str], Path], subprocess.CompletedProcess]
        ] = {}
        self.removed: list[str] = []
        #: The volume handovers seen (``--entrypoint python ... -c``) and the
        #: exit code the next one returns.
        self.handovers: list[list[str]] = []
        self.handover_exit = 0

    def run_calls(self) -> list[list[str]]:
        return [argv for argv in self.calls if argv[:2] == ["docker", "run"]]

    def __call__(
        self, argv: list[str], timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if argv[:3] == ["docker", "image", "inspect"]:
            image = argv[-1]
            if image in self.images:
                return subprocess.CompletedProcess(
                    argv, 0, stdout=self.images[image] + "\n", stderr=""
                )
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="Error: No such image")
        if argv[:2] == ["docker", "ps"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:3] == ["docker", "rm", "--force"]:
            self.removed.append(argv[-1])
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[:2] == ["docker", "build"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        assert argv[:2] == ["docker", "run"], argv
        if "-d" in argv:
            # the operator's detached service: recorded, no container played
            return subprocess.CompletedProcess(argv, 0, stdout="abc123\n", stderr="")
        image = image_of(argv)
        if image not in self.images:
            return subprocess.CompletedProcess(
                argv, 125, stdout="", stderr=f"docker: Unable to find image '{image}' locally\n"
            )
        if "--entrypoint" in argv:
            self.handovers.append(list(argv))
            if self.handover_exit != 0:
                return subprocess.CompletedProcess(
                    argv, self.handover_exit, stdout="", stderr="os.chown: Operation not permitted"
                )
            return subprocess.CompletedProcess(argv, 0, stdout="3\n", stderr="")
        mounts = mounts_of(argv)
        script = script_of(argv)
        # a warm-up script has no /output: hand it a path that is never used
        output_dir = Path(mounts.get("/output", "/nonexistent"))
        handler = self.behaviour.get(script)
        if handler is not None:
            return handler(mounts, output_dir)
        return self.default(script, mounts, output_dir)

    def default(
        self, script: str, mounts: dict[str, str], output_dir: Path
    ) -> subprocess.CompletedProcess[str]:
        argv = self.calls[-1]
        if script == "/work/warmup.py":
            return subprocess.CompletedProcess(
                argv, 0, stdout="", stderr="wrote 3 models into /hf_cache\n"
            )
        if script not in SCRIPTS:
            return subprocess.CompletedProcess(
                argv, 127, stdout="", stderr=f"python: can't open file '{script}'"
            )
        sentences = Path(mounts["/input/sentences.json"]).read_text(encoding="utf-8")
        doc_id = json.loads(sentences)["doc_id"]
        component, kinds = SCRIPTS[script]
        upstream = Path(mounts.get("/input/upstream", "/nonexistent")) / "entity.assertions.jsonl"
        if component == "bind" and (not upstream.is_file() or not upstream.read_text().strip()):
            # no entity rows to bind: the stage still runs and finds nothing
            write_rows(output_dir / "assertions.jsonl", [])
            return subprocess.CompletedProcess(
                argv, 0, stdout="", stderr="no upstream entity rows: wrote 0 rows\n"
            )
        write_rows(output_dir / "assertions.jsonl", fixture_rows_for(doc_id, kinds, component))
        return subprocess.CompletedProcess(
            argv, 0, stdout="", stderr=f"wrote {len(kinds)} kind(s) of rows\n"
        )


def crash(
    exit_code: int, message: str = "torch exploded"
) -> Callable[..., subprocess.CompletedProcess]:
    """A script behaviour: the container dies without writing anything."""

    def run(mounts: dict[str, str], output_dir: Path) -> subprocess.CompletedProcess[str]:
        argv = ["docker", "run", "..."]
        return subprocess.CompletedProcess(
            argv, exit_code, stdout="", stderr=f"loading model\n{message}\n"
        )

    return run


def exit_zero_without_output(
    mounts: dict[str, str], output_dir: Path
) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["docker"], 0, stdout="", stderr="")


@pytest.fixture
def fake_docker() -> FakeDocker:
    return FakeDocker()


@pytest.fixture
def docker(fake_docker: FakeDocker) -> Docker:
    return Docker(execute_fn=fake_docker)


@pytest.fixture
def lines() -> list[str]:
    """Collects what a command logs."""
    return []
