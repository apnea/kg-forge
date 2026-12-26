"""``forge warmup``: each job image once, with a network, weights into its
volume; the models the trial files name ride along."""

from __future__ import annotations

import subprocess

import forge_contract as kc
import pytest
from conftest import FIXTURES, image_of

from forge.errors import HarnessError
from forge.stage import StageOptions
from forge.warmup import warm_up


def test_warmup_runs_the_warmer_then_every_component(fake_docker, docker, repo, lines):
    assert warm_up(repo, None, StageOptions(), docker, lines.append) == 0
    calls = fake_docker.run_calls()
    # handover, warm-up script, then one fixture run per job component
    assert len(fake_docker.handovers) == 1
    assert any("/work/warmup.py" in argv for argv in calls)
    scripts = [
        argv[argv.index("python") + 1]
        for argv in calls
        if any(token.startswith("/work/") for token in argv)
    ]
    assert scripts.count("/work/tie.py") == 1
    assert scripts.count("/work/mark.py") == 1
    assert scripts.count("/work/bind.py") == 1
    assert scripts.count("/work/combo.py") == 1
    assert any("warmup: 0 failure(s)" in line for line in lines)
    # the warm-up script gets every model id the trial files name
    warmer = next(argv for argv in calls if "/work/warmup.py" in argv)
    assert "--extra-model" in warmer
    assert "gliner-community/gliner_medium-v2.5" in warmer
    # every job runs with a network, as the harness user; the root handover
    # is the exception (no network, no --user)
    for argv in calls:
        if "--entrypoint" in argv:
            continue
        assert "--network" not in argv
        assert "--user" in argv


def test_warmup_only_the_named_image(fake_docker, docker, repo, lines):
    assert warm_up(repo, ["kgp/combo:0.1.0"], StageOptions(), docker, lines.append) == 0
    images = {image_of(argv) for argv in fake_docker.run_calls()}
    assert images == {"kgp/combo:0.1.0"}


def test_a_missing_image_is_a_recorded_failure(fake_docker, docker, repo, lines):
    fake_docker.images.pop("kgp/combo:0.1.0")
    assert warm_up(repo, ["kgp/combo:0.1.0"], StageOptions(), docker, lines.append) == 1
    assert any("not installed" in line for line in lines)


def test_an_unknown_image_is_refused(fake_docker, docker, repo, lines):
    with pytest.raises(HarnessError, match="not a job image"):
        warm_up(repo, ["kgp/nope:1"], StageOptions(), docker, lines.append)


def test_a_failing_fixture_run_is_recorded(fake_docker, docker, repo, lines):
    fake_docker.behaviour["/work/combo.py"] = lambda mounts, out: subprocess.CompletedProcess(
        ["docker"], 1, stdout="", stderr="torch exploded\n"
    )
    assert warm_up(repo, ["kgp/combo:0.1.0"], StageOptions(), docker, lines.append) == 1
    assert any("FAIL combo on the fixture" in line for line in lines)


def test_warmup_needs_the_contract_fixture(fake_docker, docker, repo, lines):
    (repo.path("contract") / "tests" / "fixtures" / "standin_00.sentences.json").unlink()
    with pytest.raises(HarnessError, match="fixture is missing"):
        warm_up(repo, None, StageOptions(), docker, lines.append)


def test_the_fixture_is_a_usable_document():
    doc = kc.load_sentences(str(FIXTURES / "standin_00.sentences.json"))
    assert doc["doc_id"] == "standin_00"


def test_the_ownership_snippet_runs(tmp_path, capsys):
    """The handover runs inside the image as ``python -c``, where a typo'd
    ``os`` call is a warm-up crash the test-suite would never see (the docker
    fake only records argv). Exec the real snippet against a temp directory:
    it walks, checks and prints a count, and leaves an owned file alone."""
    import os
    import sys

    from forge.warmup import OWNERSHIP

    file = tmp_path / "weights.bin"
    file.write_bytes(b"w")
    argv = sys.argv
    sys.argv = ["ownership", str(os.getuid()), str(os.getgid()), str(tmp_path)]
    try:
        exec(compile(OWNERSHIP, "<ownership>", "exec"), {})
    finally:
        sys.argv = argv
    assert capsys.readouterr().out.strip() == "0"
    assert file.read_bytes() == b"w"
