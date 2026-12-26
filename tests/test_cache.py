"""The cache key (contract/README.md, section 8): the same input hits, and a
changed parameter, schema, code hash or upstream file misses. The trial hash
(ADR-0003) moves when a resolved input moves."""

from __future__ import annotations

import json
from pathlib import Path

import forge_contract as kc
from conftest import crash, write_rows

from forge.cache import (
    code_files,
    config_digest,
    every_file,
    harness_code_hash,
    hash_code,
    input_digest,
    sha256_file,
    trial_digest,
    version_of,
)
from forge.run import run_trial
from forge.stage import StageOptions


def test_hash_code_follows_content_not_timestamps(repo):
    first = hash_code(repo, ("components/mark/code",))
    (repo.path("components", "mark", "code", "mark.py")).touch()
    assert hash_code(repo, ("components/mark/code",)) == first
    # order and spelling of the paths are part of the key
    assert hash_code(repo, ("components/mark/code", "components/tie/code")) == hash_code(
        repo, ("components/tie/code", "components/mark/code")
    )
    assert hash_code(repo, ("components/mark/code",)) != hash_code(repo, ("components/tie/code",))


def test_hash_code_ignores_caches_and_non_source_files(repo):
    code = repo.path("components", "mark", "code")
    before = hash_code(repo, ("components/mark/code",))
    (code / ".ruff_cache" / "0.17.8").mkdir(parents=True)
    (code / ".ruff_cache" / "0.17.8" / "1234").write_text("x", encoding="utf-8")
    (code / "__pycache__").mkdir(exist_ok=True)
    (code / "__pycache__" / "mark.cpython-312.pyc").write_bytes(b"\x00")
    (code / "notes.log").write_text("run 1\n", encoding="utf-8")
    (code / "mark.py.orig").write_text("old", encoding="utf-8")
    (code / "README.md").write_text("# notes\n", encoding="utf-8")
    assert hash_code(repo, ("components/mark/code",)) == before
    (code / "new_module.py").write_text("x = 1\n", encoding="utf-8")
    assert hash_code(repo, ("components/mark/code",)) != before
    (code / "labels.json").write_text("{}", encoding="utf-8")
    assert hash_code(repo, ("components/mark/code",)) != before


def test_code_files_whitelist(tmp_path):
    (tmp_path / "a.py").write_text("x", encoding="utf-8")
    (tmp_path / "README.log").write_text("x", encoding="utf-8")
    assert [path.name for path in code_files(tmp_path)] == ["a.py"]
    assert code_files(tmp_path / "a.py") == [tmp_path / "a.py"]
    assert code_files(tmp_path / "missing") == []


def test_a_missing_code_path_hashes_as_missing(repo):
    assert hash_code(repo, ("components/nothing/code",)) != hash_code(
        repo, ("components/mark/code",)
    )
    assert len(hash_code(repo, ("components/nothing/code",))) == 64


def test_harness_code_hash_covers_the_forge_modules(repo, tmp_path):
    (repo.path("src", "forge")).mkdir(parents=True)
    (repo.path("src", "forge", "a.py")).write_text("1", encoding="utf-8")
    (repo.path("src", "forge", "sub")).mkdir()
    (repo.path("src", "forge", "sub", "b.py")).write_text("2", encoding="utf-8")
    before = harness_code_hash(repo)
    (repo.path("src", "forge", "sub", "b.py")).write_text("3", encoding="utf-8")
    assert harness_code_hash(repo) == before  # only the top-level modules count
    (repo.path("src", "forge", "a.py")).write_text("4", encoding="utf-8")
    assert harness_code_hash(repo) != before


def test_config_digest_covers_params_schema_and_named_files(repo):
    schema = repo.path("schema", "scierc.json")
    base = config_digest(repo, {"tag": "components/mark/code/mark.py"}, schema, {})
    assert base == config_digest(repo, {"tag": "components/mark/code/mark.py"}, schema, {})
    assert base != config_digest(
        repo, {"tag": "components/mark/code/mark.py", "workers": 2}, schema, {}
    )
    assert base != config_digest(
        repo, {"tag": "components/mark/code/mark.py"}, schema, {"contract": "x"}
    )
    script = repo.path("components", "mark", "code", "mark.py")
    script.write_text(script.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert base != config_digest(repo, {"tag": "components/mark/code/mark.py"}, schema, {})
    original = schema.read_text(encoding="utf-8")
    schema.write_text(original.replace('"fixture"', '"fixture2"'), encoding="utf-8")
    assert base != config_digest(repo, {"tag": "components/mark/code/mark.py"}, schema, {})


def test_input_digest_and_version():
    assert input_digest([("sentences", "a"), ("upstream:ner", None)]) == input_digest(
        [("sentences", "a"), ("upstream:ner", None)]
    )
    assert input_digest([("sentences", "a"), ("upstream:ner", None)]) != input_digest(
        [("sentences", "a"), ("upstream:ner", "b")]
    )
    assert input_digest([("sentences", "a")]) != input_digest(
        [("sentences", "a"), ("upstream:ner", None)]
    )
    assert version_of("sha256:" + "a" * 64, "b" * 64) == "a" * 12 + "-" + "b" * 12
    assert version_of(None, "b" * 64) == "noimage-" + "b" * 12


def test_every_file_walks_the_whole_corpus(repo):
    papers = repo.corpus_path("standin") / "papers"
    papers.mkdir()
    (papers / "a.pdf").write_bytes(b"pdf")
    (papers / ".hidden").write_text("x", encoding="utf-8")
    (papers / "sub").mkdir()
    (papers / "sub" / "b.txt").write_text("x", encoding="utf-8")
    found = every_file(repo.corpus_path("standin"))
    names = [repo.rel(path) for path in found]
    assert names == sorted(names)
    assert "corpus/standin/papers/a.pdf" in names
    assert "corpus/standin/papers/sub/b.txt" in names
    assert not any(".hidden" in name for name in names)


def test_trial_digest_moves_with_each_input():
    base = dict(
        resolved={"name": "t1"},
        stage_versions=[("tie", "aaaaaaaaaaaa-bb"), ("mark", "aaaaaaaaaaaa-cc")],
        corpus_hashes=[("corpus/standin/sentences/d.json", "c" * 64)],
        schema_hash="d" * 64,
        contract_version="2.0.0",
    )
    assert trial_digest(**base) == trial_digest(**base)
    changed = dict(base, corpus_hashes=[("corpus/standin/sentences/d.json", "f" * 64)])
    assert trial_digest(**base) != trial_digest(**changed)
    assert trial_digest(**base) != trial_digest(**dict(base, contract_version="2.1.0"))
    assert trial_digest(**base) != trial_digest(
        **dict(base, stage_versions=[("tie", "aaaaaaaaaaaa-bb"), ("mark", "aaaaaaaaaaaa-dd")])
    )


# -- through the runner -------------------------------------------------------


def run(repo, docker, log, name="t1", **options):
    return run_trial(repo, name, None, StageOptions(**options), docker, log.append)


def statuses(repo, name="t1") -> list[tuple[str, str, bool]]:
    report = json.loads((repo.out_dir(name) / "run_report.json").read_text(encoding="utf-8"))
    return [(record["stage"], record["status"], record["cached"]) for record in report["records"]]


def cache_dirs(repo) -> list[Path]:
    return sorted(repo.cache_root().glob("*/*/*/*/assertions.jsonl"))


def test_the_same_input_hits_the_cache(fake_docker, docker, repo, lines):
    assert run(repo, docker, lines) == 0
    assert statuses(repo) == [(name, "ok", False) for name in ("tie", "mark", "bind")]
    assert len(fake_docker.run_calls()) == 3
    assert run(repo, docker, lines) == 0
    assert statuses(repo) == [(name, "cached", True) for name in ("tie", "mark", "bind")]
    assert len(fake_docker.run_calls()) == 3  # nothing ran again
    report = json.loads((repo.out_dir("t1") / "run_report.json").read_text(encoding="utf-8"))
    assert all(record["seconds"] == 0 and record["exit_code"] == 0 for record in report["records"])


def test_a_changed_parameter_misses_for_that_stage_only(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    path = repo.trial_path("t1")
    path.write_text(
        path.read_text(encoding="utf-8").replace("threshold: 0.5", "threshold: 0.4"),
        encoding="utf-8",
    )
    run(repo, docker, lines)
    assert statuses(repo) == [
        ("tie", "cached", True),
        ("mark", "ok", False),
        ("bind", "cached", True),  # the entity file it reads came out the same
    ]
    assert len(fake_docker.run_calls()) == 4


def test_a_changed_schema_misses_everywhere(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    schema = repo.path("schema", "scierc.json")
    schema.write_text(schema.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    run(repo, docker, lines)
    assert [status for _, status, _ in statuses(repo)] == ["ok", "ok", "ok"]
    assert len(fake_docker.run_calls()) == 6


def test_a_changed_code_file_misses_the_stage_that_mounts_it(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    (repo.path("components", "tie", "code", "tie.py")).write_text("# a comment\n", encoding="utf-8")
    run(repo, docker, lines)
    # tie runs again; its output is unchanged, so bind still hits its cache
    assert [cached for _, _, cached in statuses(repo)] == [False, True, True]
    assert len(fake_docker.run_calls()) == 4
    (repo.path("components", "combo", "code", "combo.py")).write_text(
        "# a comment\n", encoding="utf-8"
    )
    run(repo, docker, lines)
    assert [cached for _, _, cached in statuses(repo)] == [True, True, True]


def test_a_changed_upstream_file_misses_the_stage_that_reads_it(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    mark = next(path for path in repo.cache_root().glob("mark/*/*/*/assertions.jsonl"))
    rows = [
        json.loads(line) for line in mark.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    rows.append(dict(rows[0], subject="tau", subject_start=84, subject_end=87))
    write_rows(mark, rows)
    run(repo, docker, lines)
    assert statuses(repo) == [
        ("tie", "cached", True),
        ("mark", "cached", True),
        ("bind", "ok", False),
    ]
    assert len(fake_docker.run_calls()) == 4


def test_a_new_image_id_misses_every_stage_of_that_image(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    fake_docker.images["kgp/gliner:0.1.0"] = "sha256:" + "f" * 64
    run(repo, docker, lines)
    assert [cached for _, _, cached in statuses(repo)] == [False, False, False]


def test_no_cache_runs_everything_again_and_replaces_it(fake_docker, docker, lines, repo):
    run(repo, docker, lines)
    before = {path: sha256_file(path) for path in cache_dirs(repo)}
    assert run(repo, docker, lines, no_cache=True) == 0
    assert [cached for _, _, cached in statuses(repo)] == [False, False, False]
    assert len(fake_docker.run_calls()) == 6
    assert {
        path: sha256_file(path) for path in cache_dirs(repo)
    } == before  # same key, same content
    assert not list(repo.cache_root().glob("*/.staging-*"))


def test_meta_json_sits_next_to_the_rows(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    meta_path = next(repo.cache_root().glob("mark/*/*/*/meta.json"))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert (
        meta["component"] == "mark"
        and meta["exit_code"] == 0
        and meta["doc_id"] == "standin_00"
        and meta["trial"] == "t1"
        and len(meta["trial_hash"]) == 64
    )
    assert meta["command"][0] == "docker" and meta["image"] == "kgp/gliner:0.1.0"
    assert meta["params"] == {"model": "gliner-community/gliner_medium-v2.5", "threshold": 0.5}
    assert meta["gpu_mib"]["delta_mib"] is None or isinstance(meta["gpu_mib"]["delta_mib"], int)
    rows = kc.read_assertions(str(meta_path.with_name("assertions.jsonl")))
    assert kc.summarize(rows) == {"entity": 3, "relation": 0, "coref": 0}
    assert all(row["stack"] == "" for row in rows)  # the runner stamps the stack later


def test_a_failure_is_never_cached(fake_docker, docker, repo, lines):
    fake_docker.behaviour["/work/mark.py"] = crash(1)
    assert run(repo, docker, lines) == 1
    assert not list(repo.cache_root().glob("mark/*"))
    del fake_docker.behaviour["/work/mark.py"]
    assert run(repo, docker, lines) == 0
    assert [cached for _, _, cached in statuses(repo)] == [True, False, False]


def test_a_cached_file_that_no_longer_validates_runs_again(fake_docker, docker, repo, lines):
    run(repo, docker, lines)
    mark = next(repo.cache_root().glob("mark/*/*/*/assertions.jsonl"))
    rows = [
        json.loads(line) for line in mark.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    rows[0]["subject_type"] = "Gadget"
    write_rows(mark, rows)
    run(repo, docker, lines)
    # the rows that came back are the old ones, so the stage that reads them hits
    assert statuses(repo) == [
        ("tie", "cached", True),
        ("mark", "ok", False),
        ("bind", "cached", True),
    ]
    assert any("unreadable" in line for line in lines)
    fixed = kc.read_assertions(str(mark))
    assert all(row["subject_type"] != "Gadget" for row in fixed)


def test_the_trial_hash_moves_with_inputs_but_not_with_reruns(fake_docker, docker, repo, lines):
    from forge.run import SUMMARY_KEYS, build_index

    assert run(repo, docker, lines) == 0
    summary = json.loads(repo.results_path("t1").read_text(encoding="utf-8"))
    first_hash = summary["trial_hash"]
    assert list(summary) == list(SUMMARY_KEYS)
    assert len(first_hash) == 64
    run(repo, docker, lines)
    rerun = json.loads(repo.results_path("t1").read_text(encoding="utf-8"))
    assert rerun["trial_hash"] == first_hash
    path = repo.trial_path("t1")
    path.write_text(
        path.read_text(encoding="utf-8").replace("threshold: 0.5", "threshold: 0.4"),
        encoding="utf-8",
    )
    run(repo, docker, lines)
    moved = json.loads(repo.results_path("t1").read_text(encoding="utf-8"))["trial_hash"]
    assert moved != first_hash
    # a corpus change moves it too
    sentences = repo.sentences_path("standin", "standin_00")
    doc = json.loads(sentences.read_text(encoding="utf-8"))
    doc["meta"] = {"note": "changed"}
    sentences.write_text(json.dumps(doc), encoding="utf-8")
    run(repo, docker, lines)
    assert json.loads(repo.results_path("t1").read_text(encoding="utf-8"))["trial_hash"] != moved
    index = build_index(repo)
    assert [row["trial"] for row in index] == ["t1"]  # only t1 has run
    assert index[0]["trial_hash"] == json.loads(repo.results_path("t1").read_text())["trial_hash"]
