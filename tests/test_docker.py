"""The Docker command lines: every bind mount carries ``z``, jobs run with
``--rm``, ``--network none`` and the harness user, and ``--gpus all`` comes
only when asked (contract/README.md, section 6)."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from conftest import FakeDocker, image_of, script_of

from forge import docker as docker_module
from forge.docker import Docker, Mount, container_command, host_user, job_command, param_flags, tail
from forge.errors import HarnessError

MOUNTS = [
    Mount("/r/corpus/standin/sentences/d.sentences.json", "/input/sentences.json"),
    Mount("/r/schema/scierc.json", "/input/schema.json"),
    Mount("/tmp/forge-job-1/upstream", "/input/upstream"),
    Mount("/tmp/forge-job-1/out", "/output", "rw"),
    Mount("/r/components/mark/code", "/work"),
]


def job_argv(gpus: bool = False, **kwargs) -> list[str]:
    return job_command(
        "kgp/gliner:0.1.0",
        container_command("mark.py", {"model": "a/b", "threshold": 0.5}),
        MOUNTS,
        volumes=("kgp_hf_cache:/hf_cache",),
        name="forge-mark-d-abc123",
        gpus=gpus,
        user="1000:1000",
        **kwargs,
    )


def volumes(argv: list[str]) -> list[str]:
    return [argv[index + 1] for index, token in enumerate(argv) if token == "-v"]


def bind_volumes(argv: list[str]) -> list[str]:
    return [value for value in volumes(argv) if value.startswith("/")]


def after(argv: list[str], token: str) -> list[str]:
    return argv[argv.index(token) + 1 :]


def test_job_command_line():
    argv = job_argv()
    assert argv[:7] == [
        "docker",
        "run",
        "--rm",
        "--name",
        "forge-mark-d-abc123",
        "--user",
        "1000:1000",
    ]
    assert "--gpus" not in argv
    assert after(argv, "--network")[:1] == ["none"]
    assert image_of(argv) == "kgp/gliner:0.1.0"
    assert script_of(argv) == "/work/mark.py"
    assert after(argv, "python") == [
        "/work/mark.py",
        "--input",
        "/input/sentences.json",
        "--schema",
        "/input/schema.json",
        "--upstream",
        "/input/upstream",
        "--output",
        "/output/assertions.jsonl",
        "--model",
        "a/b",
        "--threshold",
        "0.5",
    ]


def test_every_bind_mount_carries_z_and_is_read_only_but_output():
    argv = job_argv(gpus=True)
    assert "kgp_hf_cache:/hf_cache" in volumes(argv)  # a named volume: nothing to relabel
    binds = bind_volumes(argv)
    assert len(binds) == 5
    for value in binds:
        host, container, options = value.rsplit(":", 2)
        flags = options.split(",")
        assert host.startswith("/") and container.startswith("/")
        assert "z" in flags, value
        assert ("ro" in flags) == (container != "/output"), value
    assert binds[0] == "/r/corpus/standin/sentences/d.sentences.json:/input/sentences.json:ro,z"
    assert "/tmp/forge-job-1/out:/output:rw,z" in binds
    assert "/r/components/mark/code:/work:ro,z" in binds


def test_gpus_only_when_asked():
    assert "--gpus" not in job_argv()
    argv = job_argv(gpus=True)
    assert after(argv, "--gpus")[:1] == ["all"]
    assert argv.count("--gpus") == 1


def test_jobs_get_no_network_and_warmup_does():
    assert "--network" in job_argv()
    warm = job_command(
        "kgp/gliner:0.1.0",
        ["python", "/work/warmup.py", "--extra-model", "x/y"],
        [Mount("/r/components/mark/code", "/work")],
        volumes=("kgp_hf_cache:/hf_cache",),
        name="forge-warmup-kgp-gliner-0.1.0",
        network=True,
    )
    assert warm[:5] == ["docker", "run", "--rm", "--name", "forge-warmup-kgp-gliner-0.1.0"]
    assert "--network" not in warm
    assert "--user" not in warm  # a fresh cache volume lets only root write
    assert bind_volumes(warm) == ["/r/components/mark/code:/work:ro,z"]
    assert after(warm, "python") == ["/work/warmup.py", "--extra-model", "x/y"]


def test_a_nameless_run_has_no_name_flag():
    argv = job_command("img", ["true"], [], network=True)
    assert argv == ["docker", "run", "--rm", "img", "true"]


class Recording:
    """Stands in for the process starter and remembers what it was asked."""

    def __init__(self, answer=None, error: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self.answer = answer or subprocess.CompletedProcess([], 0, stdout="", stderr="")
        self.error = error

    def __call__(self, argv, timeout=None):
        self.calls.append(argv)
        if self.error is not None:
            raise self.error
        return self.answer


def test_docker_image_id():
    done = subprocess.CompletedProcess([], 0, stdout="sha256:abc\n", stderr="")
    assert Docker(Recording(done)).image_id("img") == "sha256:abc"
    failing = subprocess.CompletedProcess([], 1, stdout="", stderr="Error: No such image")
    assert Docker(Recording(failing)).image_id("img") is None
    assert Docker(Recording(error=FileNotFoundError("docker"))).image_id("img") is None


def test_docker_run_and_timeout():
    done = subprocess.CompletedProcess([], 3, stdout="out", stderr="err")
    recording = Recording(done)
    assert Docker(recording).run(["docker", "run", "x"], 12.0) == (done, False)
    assert recording.calls == [["docker", "run", "x"]]
    recording = Recording(error=subprocess.TimeoutExpired(["docker", "run", "x"], 12.0))
    assert Docker(recording).run(["docker", "run", "x"], 12.0) == (None, True)


def test_docker_remove_is_best_effort():
    recording = Recording(error=OSError("daemon gone"))
    Docker(recording).remove("forge-x")
    assert recording.calls == [["docker", "rm", "--force", "forge-x"]]


def test_container_status_answers_the_ps_line():
    done = subprocess.CompletedProcess([], 0, stdout="abc123 Up 2 minutes\n", stderr="")
    assert Docker(Recording(done)).container_status("forge-probe") == "abc123 Up 2 minutes"
    empty = subprocess.CompletedProcess([], 0, stdout="\n", stderr="")
    assert Docker(Recording(empty)).container_status("forge-probe") is None


def test_execute_reports_a_missing_binary(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("No such file or directory: 'docker'")

    monkeypatch.setattr(docker_module.subprocess, "run", missing)
    with pytest.raises(HarnessError, match="docker: command not found"):
        docker_module.execute(["docker", "ps"])


def test_host_user_is_this_user():
    assert host_user() == f"{os.getuid()}:{os.getgid()}"


def test_tail_keeps_the_last_lines():
    assert tail("") == ""
    text = "\n".join(f"line {index}" for index in range(100))
    assert tail(text, lines=3) == "line 97\nline 98\nline 99"
    assert len(tail("x" * 10_000, chars=50)) == 50


def test_the_fake_docker_answers_like_docker(tmp_path):
    fake = FakeDocker()
    docker = Docker(fake)
    assert docker.image_id("kgp/gliner:0.1.0") == "sha256:" + "a" * 64
    assert docker.image_id("kgp/nope:1") is None
    out = tmp_path / "out"
    out.mkdir()
    sentences = tmp_path / "d.sentences.json"
    sentences.write_text(json.dumps({"doc_id": "standin_00"}), encoding="utf-8")
    argv = job_command(
        "kgp/gliner:0.1.0",
        ["python", "/work/mark.py", "--input", "/input/sentences.json", "--output", "/o"],
        [Mount(str(sentences), "/input/sentences.json"), Mount(str(out), "/output", "rw")],
    )
    done = docker.run(argv)[0]
    assert done is not None and done.returncode == 0
    assert (out / "assertions.jsonl").is_file()
    fake.images.pop("kgp/gliner:0.1.0")
    done = docker.run(argv)[0]
    assert done is not None and done.returncode == 125


def test_param_flags_follow_the_contract():
    assert param_flags({"model": "a/b", "threshold": 0.5, "batch_size": 8}) == [
        "--model",
        "a/b",
        "--threshold",
        "0.5",
        "--batch_size",
        "8",
    ]
    assert param_flags({"download": True, "skip": False, "nothing": None}) == ["--download"]
    assert param_flags({"label": ["a", "b"], "ratio": 0.25}) == [
        "--label",
        "a",
        "--label",
        "b",
        "--ratio",
        "0.25",
    ]
