"""Service templates: the endpoint comes from the template, a trial may
override it, ``up`` waits for readiness and never leaves the runner starting
containers (ADR-0001)."""

from __future__ import annotations

import pytest
from conftest import FakeDocker

from forge.docker import Docker
from forge.errors import HarnessError
from forge.paths import Repo
from forge.service import (
    duration_seconds,
    load_service,
    load_services,
    probe,
    service_status,
    start_service,
    stop_service,
)


def test_a_template_loads_and_derives_the_endpoint(repo):
    template = load_service(repo.service_path("probe"))
    assert template.image == "kgp/corenlp:4.6.0"
    assert template.container_name == "forge-probe"
    assert template.base_url() == "http://localhost:9000"
    assert template.health_url() == "http://localhost:9000/ready"
    assert template.health_url("http://elsewhere:9999") == "http://elsewhere:9999/ready"
    assert template.wait_limit() > 180  # start_period 120 s plus retries at their interval


def test_durations_parse():
    source = Repo("-").path("x")
    assert duration_seconds("120s", source, "x") == 120.0
    assert duration_seconds("5m", source, "x") == 300.0
    assert duration_seconds(10, source, "x") == 10.0
    assert duration_seconds("1.5s", source, "x") == 1.5
    with pytest.raises(HarnessError, match="must be a duration"):
        duration_seconds("soon", source, "x")


def test_broken_templates_are_refused(tmp_path):
    path = tmp_path / "services" / "bad.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("service: bad\nimage: 3\n", encoding="utf-8")
    with pytest.raises(HarnessError, match="needs 'image:'"):
        load_service(path)
    path.write_text("service: bad\nimage: img:1\nsurprise: 1\n", encoding="utf-8")
    with pytest.raises(HarnessError, match="unknown keys surprise"):
        load_service(path)
    path.write_text("service: wrong\nimage: img:1\n", encoding="utf-8")
    with pytest.raises(HarnessError, match="does not match its file name"):
        load_service(path)


def test_all_templates_load(repo):
    assert set(load_services(repo)) == {"probe"}


def test_start_service_runs_the_template_and_waits(repo, monkeypatch, capsys):
    fake = FakeDocker()
    docker = Docker(fake)
    import forge.service as service_module

    probes: list[str] = []
    monkeypatch.setattr(
        service_module, "probe", lambda url, timeout=30.0: probes.append(url) or True
    )
    template = load_service(repo.service_path("probe"))
    start_service(repo, template, docker, lambda message: None)
    run_argv = fake.run_calls()[0]
    assert run_argv[:2] == ["docker", "run"] and "-d" in run_argv
    assert "--name" in run_argv and "forge-probe" in run_argv
    assert "--restart" in run_argv and "unless-stopped" in run_argv
    assert "--publish" in run_argv and "127.0.0.1:9000:9000" in run_argv
    assert "kgp/corenlp:4.6.0" in run_argv
    assert probes == ["http://localhost:9000/ready"]


def test_an_already_running_service_is_refused(repo, monkeypatch):
    fake = FakeDocker()
    docker = Docker(fake)
    monkeypatch.setattr(docker, "container_status", lambda name: "abc123 Up 2 minutes")
    template = load_service(repo.service_path("probe"))
    with pytest.raises(HarnessError, match="already running"):
        start_service(repo, template, docker)


def test_a_service_that_never_becomes_ready_is_an_error(repo, monkeypatch):
    fake = FakeDocker()
    docker = Docker(fake)
    import forge.service as service_module

    monkeypatch.setattr(service_module, "probe", lambda url, timeout=30.0: False)
    monkeypatch.setattr(service_module.time, "sleep", lambda seconds: None)
    template = load_service(repo.service_path("probe"))
    with pytest.raises(HarnessError, match="did not become ready"):
        start_service(repo, template, docker)


def test_stop_and_status_are_best_effort(repo):
    fake = FakeDocker()
    docker = Docker(fake)
    template = load_service(repo.service_path("probe"))
    stop_service(template, docker)
    assert fake.removed == ["forge-probe"]
    rows = service_status(repo, docker)
    assert rows == [("probe", "not running")]


def test_probe_answers_true_only_on_200():
    assert probe("http://localhost:1/nothing-here", timeout=0.2) is False


def test_the_runner_never_starts_services(fake_docker, docker, repo, lines, monkeypatch):
    import forge.stage

    monkeypatch.setattr(forge.stage, "probe", lambda url, timeout=30.0: True)
    assert run_t2(repo, docker, lines) == 0
    assert all(argv[1] != "-d" for argv in fake_docker.run_calls())


def run_t2(repo, docker, lines):
    from forge.run import run_trial
    from forge.stage import StageOptions

    return run_trial(repo, "t2", None, StageOptions(), docker, lines.append)
