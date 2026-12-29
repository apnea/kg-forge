"""``forge run``: every stage of a trial, cached, timed, with failures
recorded and the run going on (contract/README.md, sections 6 to 9)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import forge_contract as kc
import pytest
from conftest import add_doc, crash, exit_zero_without_output, fixture_rows_for, write_rows

from forge.cli import main
from forge.docker import Docker
from forge.errors import HarnessError
from forge.paths import Repo
from forge.run import SUMMARY_KEYS, resolve_docs, run_trial, type_mismatches
from forge.stage import StageOptions, StageRunner
from forge.trial import load_trial

READY = "http://localhost:9000/ready"

#: A trial whose last stage replaces the two row-emitting stages before it.
REPL_TRIAL = (
    "trial: t_repl\n"
    "corpus: standin\n"
    "schema: schema/scierc.json\n"
    "stages:\n"
    "  - stage: tie\n"
    "    component: tie\n"
    "  - stage: mark\n"
    "    component: mark\n"
    "  - stage: bind\n"
    "    component: bind\n"
    "    reads: [tie, mark]\n"
    "  - stage: redo\n"
    "    component: combo\n"
    "    reads: [tie, mark]\n"
    "    replaces: [tie, mark]\n"
)


def write_repl_trial(repo: Repo) -> None:
    path = repo.trial_path("t_repl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(REPL_TRIAL, encoding="utf-8")


def run(repo: Repo, name: str, docker: Docker, lines: list[str], docs=None, **options):
    return run_trial(repo, name, docs, StageOptions(**options), docker, lines.append)


def report_of(repo: Repo, name: str = "t1") -> dict:
    return json.loads((repo.out_dir(name) / "run_report.json").read_text(encoding="utf-8"))


def records_of(repo: Repo, name: str = "t1") -> list[tuple[str, str, str]]:
    return [(r["stage"], r["status"], r["outcome"]) for r in report_of(repo, name)["records"]]


def test_a_clean_run_writes_the_stored_forms(fake_docker, docker, repo, lines):
    assert run(repo, "t1", docker, lines) == 0
    assert len(fake_docker.run_calls()) == 3
    out = repo.out_dir("t1")
    assert sorted(path.name for path in out.iterdir()) == ["assertions.jsonl", "run_report.json"]

    rows = [
        json.loads(line)
        for line in (out / "assertions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 7  # one coref, three entity and three relation rows
    assert {row["stack"] for row in rows} == {"t1"}
    assert {row["component"] for row in rows} == {"tie", "mark", "bind"}
    assert {row["doc_id"] for row in rows} == {"standin_00"}
    assert kc.validate_rows(rows, None, None, require_stack=True) == []
    schema = kc.load_schema(str(repo.path("schema", "scierc.json")))
    assert kc.validate_rows(rows, None, schema) == []
    assert list(rows[0]) == list(kc.ROW_KEYS)  # written in row-key order
    assert lines[0].startswith("t1:")
    assert any("3 of 3 stage run(s) ok" in line for line in lines)


def test_the_report_lists_each_stage_with_its_time_and_gpu(fake_docker, docker, repo, lines):
    assert run(repo, "t1", docker, lines) == 0
    report = report_of(repo)
    assert report["trial"] == "t1" and report["stages"] == ["tie", "mark", "bind"]
    assert len(report["trial_hash"]) == 64
    assert report["corpus"] == "standin" and report["doc_ids"] == ["standin_00"]
    assert (report["n_records"], report["n_cached"], report["n_failed"], report["rows"]) == (
        3,
        0,
        0,
        7,
    )
    assert report["rows_by_stage"] == {"bind": 3, "mark": 3, "tie": 1}
    assert report["type_mismatches"]["total"] == 0
    assert report["gpus"] is False and report["no_cache"] is False
    tie = report["records"][0]
    assert tie["status"] == "ok" and tie["outcome"] is None and tie["cached"] is False
    assert tie["exit_code"] == 0 and tie["seconds"] >= 0 and tie["rows"] == 1
    assert tie["rows_by_type"] == {"entity": 0, "relation": 0, "coref": 1}
    assert set(tie["gpu_mib"]) == {"baseline_mib", "peak_mib", "delta_mib", "samples"}
    assert tie["command"][:3] == ["docker", "run", "--rm"]
    assert tie["cache_dir"].startswith("cache/tie/")
    assert tie["version"].startswith("aaaaaaaaaaaa-") and len(tie["config_hash"]) == 64


def test_the_summary_has_the_fixed_schema_and_the_index_joins_on_the_hash(
    fake_docker, docker, repo, lines
):
    assert run(repo, "t1", docker, lines) == 0
    summary = json.loads(repo.results_path("t1").read_text(encoding="utf-8"))
    assert list(summary) == list(SUMMARY_KEYS)
    assert summary["stages"] == ["tie", "mark", "bind"]
    assert summary["stage_runs"] == 3 and summary["cached"] == 0 and summary["failed"] == 0
    assert summary["rows"] == 7 and summary["rows_by_type"]["relation"] == 3
    assert summary["rows_by_stage"] == {"bind": 3, "mark": 3, "tie": 1}
    assert summary["type_mismatches"] == 0
    assert summary["cache"] is True and summary["gpus"] is False
    assert summary["contract"] == kc.__version__ and summary["runner"]
    assert summary["stage_seconds_s"] == {"tie": 0.0, "mark": 0.0, "bind": 0.0} or all(
        value >= 0 for value in summary["stage_seconds_s"].values()
    )
    index = json.loads(repo.index_path().read_text(encoding="utf-8"))
    assert [row["trial"] for row in index if row["trial"] == "t1"] == ["t1"]
    assert index[0]["trial_hash"] == summary["trial_hash"]
    # the summary is written even when a stage failed: the attempt is a fact
    fake_docker.behaviour["/work/bind.py"] = crash(1)
    assert run(repo, "t1", docker, lines, no_cache=True) == 1
    failed = json.loads(repo.results_path("t1").read_text(encoding="utf-8"))
    assert failed["failed"] == 1 and failed["rows"] == 4  # tie and mark rows; bind failed
    del fake_docker.behaviour["/work/bind.py"]


def test_no_nested_key_is_mistaken_for_a_record(fake_docker, docker, repo, lines):
    from forge.report import RESERVED_KEYS, skeleton, uses_reserved_keys

    assert run(repo, "t1", docker, lines) == 0
    report = report_of(repo)
    assert not [key for key in report if skeleton(key) in RESERVED_KEYS]
    for record in report["records"]:
        assert uses_reserved_keys(record["details"]) == []
        assert uses_reserved_keys(record["gpu_mib"]) == []
        assert uses_reserved_keys(record["rows_by_type"]) == []


@pytest.mark.parametrize(
    ("exit_code", "outcome"),
    [(1, "crash"), (139, "crash"), (125, "crash"), (2, "contract_error")],
)
def test_a_failing_stage_is_recorded_and_the_run_goes_on(
    fake_docker, docker, repo, lines, exit_code, outcome
):
    add_doc(repo, "standin_01")
    fake_docker.behaviour["/work/bind.py"] = crash(exit_code)
    assert run(repo, "t1", docker, lines) == 1
    assert records_of(repo) == [
        ("tie", "ok", None),
        ("mark", "ok", None),
        ("bind", "failed", outcome),
        ("tie", "ok", None),
        ("mark", "ok", None),
        ("bind", "failed", outcome),
    ]
    failed = [record for record in report_of(repo)["records"] if record["status"] == "failed"]
    assert all(record["exit_code"] == exit_code for record in failed)
    assert all(record["error"] == f"exit code {exit_code}" for record in failed)
    assert all("torch exploded" in record["stderr_tail"] for record in failed)
    assert all(record["seconds"] >= 0 for record in failed)
    assert not list(repo.cache_root().glob("bind/*"))
    merged = [
        json.loads(line)
        for line in (repo.out_dir("t1") / "assertions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(merged) == 8  # coref and entity rows of both documents
    assert any(line.startswith("FAIL bind standin_00: ") for line in lines)
    assert any("torch exploded" in line for line in lines)  # the stderr tail is printed


def test_a_missing_image_is_a_recorded_failure_not_a_crash(fake_docker, docker, repo, lines):
    fake_docker.images.pop("kgp/combo:0.1.0")
    assert run(repo, "t3", docker, lines) == 1
    assert records_of(repo, "t3") == [("combo", "failed", "image_missing")]
    assert fake_docker.run_calls() == []
    assert "not installed" in report_of(repo, "t3")["records"][0]["error"]
    assert (
        not (repo.out_dir("t3") / "assertions.jsonl").exists()
        or (repo.out_dir("t3") / "assertions.jsonl").read_text() == ""
    )


def test_a_container_that_writes_nothing_is_a_crash(fake_docker, docker, repo, lines):
    fake_docker.behaviour["/work/tie.py"] = exit_zero_without_output
    assert run(repo, "t1", docker, lines) == 1
    assert records_of(repo)[0] == ("tie", "failed", "crash")
    assert "wrote no /output/assertions.jsonl" in report_of(repo)["records"][0]["error"]


def test_rows_that_break_the_contract_are_a_contract_error(fake_docker, docker, repo, lines):
    bad = fixture_rows_for("standin_00", ("entity",), "mark")
    bad[0]["subject_type"] = "Gadget"
    fake_docker.behaviour["/work/mark.py"] = lambda mounts, out: (
        write_rows(out / "assertions.jsonl", bad) or subprocess.CompletedProcess(["docker"], 0)
    )
    assert run(repo, "t1", docker, lines) == 1
    record = report_of(repo)["records"][1]
    assert (record["status"], record["outcome"]) == ("failed", "contract_error")
    assert "Gadget" in record["error"] and record["exit_code"] == 0
    assert not list(repo.cache_root().glob("mark/*"))


def test_a_hanging_container_is_stopped_and_recorded(fake_docker, docker, repo, lines):
    def hang(mounts, output_dir):
        raise subprocess.TimeoutExpired(["docker", "run"], 1.0)

    fake_docker.behaviour["/work/tie.py"] = hang
    assert run(repo, "t1", docker, lines, job_timeout=1.0) == 1
    record = report_of(repo)["records"][0]
    assert (record["status"], record["outcome"]) == ("failed", "timeout")
    assert "limit of 1 s" in record["error"]
    assert len(fake_docker.removed) == 1 and fake_docker.removed[0].startswith(
        "forge-tie-standin_00-"
    )


def test_a_mixed_output_stage_is_one_invocation(fake_docker, docker, repo, lines):
    seen = {}

    def note_upstream(mounts, output_dir):
        seen["upstream"] = sorted(os.listdir(mounts["/input/upstream"]))
        return fake_docker.default("/work/combo.py", mounts, output_dir)

    fake_docker.behaviour["/work/combo.py"] = note_upstream
    assert run(repo, "t3", docker, lines) == 0
    assert len(fake_docker.run_calls()) == 1
    assert seen["upstream"] == []  # it consumes nothing, so nothing is staged
    merged = [
        json.loads(line)
        for line in (repo.out_dir("t3") / "assertions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert {row["component"] for row in merged} == {"combo"}
    assert sorted(row["record_type"] for row in merged) == ["entity"] * 3 + ["relation"] * 3


def test_a_replaces_stage_supersedes_the_stages_it_names(fake_docker, docker, repo, lines):
    write_repl_trial(repo)
    assert run(repo, "t_repl", docker, lines) == 0
    rows = [
        json.loads(line)
        for line in (repo.out_dir("t_repl") / "assertions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert {row["component"] for row in rows} == {"bind", "combo"}  # tie and mark are superseded
    assert sorted(row["record_type"] for row in rows) == ["entity"] * 3 + ["relation"] * 6
    summary = json.loads(repo.results_path("t_repl").read_text(encoding="utf-8"))
    assert summary["rows"] == 9
    assert summary["rows_by_stage"] == {"tie": 0, "mark": 0, "bind": 3, "redo": 6}
    assert report_of(repo, "t_repl")["rows_by_stage"] == {
        "tie": 1,
        "mark": 3,
        "bind": 3,
        "redo": 6,
    }


def test_the_resolved_config_serializes_replaces_only_when_set(fake_docker, docker, repo):
    write_repl_trial(repo)
    with_replaces = StageRunner(repo, load_trial(repo, "t_repl")).resolved_config()
    assert with_replaces["stages"][3]["replaces"] == ["tie", "mark"]
    without = StageRunner(repo, load_trial(repo, "t1")).resolved_config()
    assert all("replaces" not in entry for entry in without["stages"])


def test_each_stage_gets_the_files_of_the_types_it_consumes(fake_docker, docker, repo, lines):
    seen = {}

    def note_bind(mounts, output_dir):
        seen["bind"] = sorted(os.listdir(mounts["/input/upstream"]))
        seen["schema"] = Path(mounts["/input/schema.json"]).read_text(encoding="utf-8")[:20]
        return fake_docker.default("/work/bind.py", mounts, output_dir)

    def note_tie(mounts, output_dir):
        seen["tie"] = sorted(os.listdir(mounts["/input/upstream"]))
        return fake_docker.default("/work/tie.py", mounts, output_dir)

    fake_docker.behaviour["/work/bind.py"] = note_bind
    fake_docker.behaviour["/work/tie.py"] = note_tie
    assert run(repo, "t1", docker, lines) == 0
    assert seen["tie"] == [] and seen["bind"] == [
        "coref.assertions.jsonl",
        "entity.assertions.jsonl",
    ]
    assert '"schema_id"' in seen["schema"]


def test_a_service_stage_runs_its_own_code_on_the_host(
    fake_docker, docker, repo, lines, monkeypatch
):
    import forge.stage

    monkeypatch.setattr(forge.stage, "probe", lambda url, timeout=30.0: url == READY)
    assert run(repo, "t2", docker, lines) == 0
    assert records_of(repo, "t2") == [("mark", "ok", None), ("glue", "ok", None)]
    service = report_of(repo, "t2")["records"][1]
    assert service["kind"] == "service" and service["exit_code"] == 0 and service["rows"] == 3
    assert "--endpoint" in service["command"]
    assert service["command"][service["command"].index("--endpoint") + 1] == "http://localhost:9000"
    assert service["cache_dir"].startswith("cache/glue/") and service["version"].startswith(
        "cccccccccccc-"
    )
    assert len(fake_docker.run_calls()) == 1  # only the mark job went through Docker
    rows = kc.read_assertions(
        str(repo.path(service["cache_dir"], "assertions.jsonl")),
        schema=kc.load_schema(str(repo.path("schema", "scierc.json"))),
    )
    assert all(row["predicate"] == "used-for" for row in rows)


def test_a_down_service_is_a_recorded_failure(fake_docker, docker, repo, lines, monkeypatch):
    import forge.stage

    monkeypatch.setattr(forge.stage, "probe", lambda url, timeout=30.0: False)
    assert run(repo, "t2", docker, lines) == 1
    assert records_of(repo, "t2") == [
        ("mark", "ok", None),
        ("glue", "failed", "service_error"),
    ]
    error = report_of(repo, "t2")["records"][1]["error"]
    assert "not ready" in error and "forge services up probe" in error
    assert not list(repo.cache_root().glob("glue/*"))


def test_an_endpoint_override_reaches_the_component(fake_docker, docker, repo, lines, monkeypatch):
    import forge.stage

    monkeypatch.setattr(forge.stage, "probe", lambda url, timeout=30.0: True)
    assert run(repo, "t2r", docker, lines) == 0
    service = report_of(repo, "t2r")["records"][0]
    assert (
        service["command"][service["command"].index("--endpoint") + 1]
        == "http://example.invalid:9000"
    )


def test_a_host_stage_runs_in_the_forge_environment(fake_docker, docker, repo, lines):
    assert run(repo, "t_host", docker, lines) == 0
    assert fake_docker.calls == []  # nothing was containerized
    record = report_of(repo, "t_host")["records"][0]
    assert record["kind"] == "host" and record["exit_code"] == 0 and record["rows"] == 1
    assert record["command"][0] != "docker"
    assert record["version"].startswith("noimage-")
    merged = (repo.out_dir("t_host") / "assertions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(merged) == 1 and json.loads(merged[0])["stack"] == "t_host"


def test_a_host_stage_that_breaks_the_contract_is_a_contract_error(
    fake_docker, docker, repo, lines, tmp_path
):
    script = repo.path("components", "echo-host", "code", "echo.py")
    script.write_text(
        script.read_text(encoding="utf-8").replace(
            'subject_type="Method"', 'subject_type="Gadget"'
        ),
        encoding="utf-8",
    )
    assert run(repo, "t_host", docker, lines, no_cache=True) == 1
    record = report_of(repo, "t_host")["records"][0]
    assert (record["status"], record["outcome"]) == ("failed", "contract_error")
    assert "exit code 2" in record["error"] and "Gadget" in record["stderr_tail"]


def test_a_hanging_host_stage_is_stopped_and_recorded(fake_docker, docker, repo, lines):
    script = repo.path("components", "echo-host", "code", "echo.py")
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    assert run(repo, "t_host", docker, lines, no_cache=True, job_timeout=1.0) == 1
    record = report_of(repo, "t_host")["records"][0]
    assert (record["status"], record["outcome"]) == ("failed", "timeout")


def test_type_expectation_breaks_are_counted_not_dropped(fake_docker, docker, repo, lines):
    rows = fixture_rows_for("standin_00", ("relation",), "bind")
    evaluated = next(row for row in rows if row["predicate"] == "evaluate-for")
    evaluated["subject_type"] = (
        "Material"  # evaluate-for wants a Method or an OtherScientificTerm as subject
    )
    fake_docker.behaviour["/work/bind.py"] = lambda mounts, out: (
        write_rows(out / "assertions.jsonl", rows) or subprocess.CompletedProcess(["docker"], 0)
    )
    assert run(repo, "t1", docker, lines) == 0
    mismatches = report_of(repo)["type_mismatches"]
    assert mismatches["total"] == 1 and mismatches["by_relation"] == {"evaluate-for": 1}
    merged = (repo.out_dir("t1") / "assertions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(merged) == 7
    assert any("break a label's expected types" in line for line in lines)


def test_type_mismatches_on_plain_rows():
    schema = kc.load_schema(str(Path(__file__).resolve().parents[1] / "schema" / "scierc.json"))
    rows = [
        kc.relation("p", "p-S0001", "t", "PE", "data", predicate="evaluate-for", raw_predicate="x"),
        kc.relation(
            "p",
            "p-S0002",
            "t",
            "PE",
            "data",
            predicate="evaluate-for",
            raw_predicate="x",
            subject_type="Material",
        ),
        kc.relation(
            "p",
            "p-S0003",
            "t",
            "m",
            "PE",
            predicate="feature-of",
            raw_predicate="x",
            subject_type="OtherScientificTerm",
        ),
        kc.relation(
            "p",
            "p-S0004",
            "t",
            "PE",
            "m",
            predicate="feature-of",
            raw_predicate="x",
            subject_type="Method",
        ),
        kc.relation("p", "p-S0005", "t", "PE", "m", predicate="", raw_predicate="has"),
        kc.entity("p", "p-S0006", "t", "PE", "Material"),
    ]
    found = type_mismatches(rows, schema)
    assert found["total"] == 2 and found["by_relation"] == {"evaluate-for": 1, "feature-of": 1}
    assert [example["sent_id"] for example in found["examples"]] == ["p-S0002", "p-S0004"]
    assert "subject_type 'Material'" in found["examples"][0]["problem"]


def test_docs_runs_a_subset(fake_docker, docker, repo, lines):
    add_doc(repo, "standin_01")
    assert run(repo, "t1", docker, lines, docs=["standin_01"]) == 0
    assert report_of(repo)["doc_ids"] == ["standin_01"]
    merged = (repo.out_dir("t1") / "assertions.jsonl").read_text(encoding="utf-8").splitlines()
    assert {json.loads(line)["doc_id"] for line in merged} == {"standin_01"}
    assert [record["doc_id"] for record in report_of(repo)["records"]] == ["standin_01"] * 3
    assert run(repo, "t1", docker, lines) == 0  # everyone again; the first doc is new to the cache
    assert len(fake_docker.run_calls()) == 6  # the first document's stages ran now


def test_a_broken_document_stops_the_run_before_any_container_starts(
    fake_docker, docker, repo, lines
):
    repo.sentences_path("standin", "standin_00").write_text(
        '{"doc_id": "standin_00"}', encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="not a usable document"):
        run(repo, "t1", docker, lines)
    assert fake_docker.calls == []


def test_docs_that_are_not_parsed_are_refused(repo):
    with pytest.raises(HarnessError, match="no parsed document for: nope"):
        resolve_docs(repo, "standin", ["nope"])
    repo.sentences_path("standin", "standin_00").unlink()
    with pytest.raises(HarnessError, match="no parsed documents"):
        resolve_docs(repo, "standin", None)


def test_the_cli_exit_codes(fake_docker, docker, repo, capsys):
    assert main(["run", "--trial", "t9", "--root", str(repo.root)], docker=docker) == 2
    assert "no trial file" in capsys.readouterr().err
    assert (
        main(["run", "--trial", "t1", "--root", str(repo.root), "--docs", "nope"], docker=docker)
        == 2
    )
    assert main(["run", "--trial", "t1", "--root", str(repo.root)], docker=docker) == 0
    assert (
        main(["run", "--trial", "t1", "--root", str(repo.root), "--no-cache"], docker=docker) == 0
    )
    assert main(["run", "--trial", "t1", "--root", str(repo.root), "--gpus"], docker=docker) == 0
    assert len(fake_docker.run_calls()) == 6  # --gpus is not part of the cache key: all cached
    assert (
        main(
            ["run", "--trial", "t1", "--root", str(repo.root), "--gpus", "--no-cache"],
            docker=docker,
        )
        == 0
    )
    assert all("--gpus" in argv for argv in fake_docker.run_calls()[-3:])
    fake_docker.behaviour["/work/mark.py"] = crash(1)
    assert main(["run", "--trial", "t1", "--root", str(repo.root)], docker=docker) == 0  # cached
    failing = ["run", "--trial", "t1", "--root", str(repo.root), "--no-cache"]
    assert main(failing, docker=docker) == 1
    with pytest.raises(SystemExit) as stopped:  # argparse: --trial is required
        main(["run"], docker=docker)
    assert stopped.value.code == 2
