"""Service templates (``services/<name>.yaml``) and the lifecycle around
them (ADR-0001).

The operator starts a service (``forge services up <name>``) from its
template: image, ports, environment, ulimits, restart policy. The runner
never starts or stops containers — it only health-checks the services a
trial names and fails with a precise message when one is down.

A template's ``healthcheck.url`` is the readiness probe and the source of
the endpoint its clients get (``http://localhost:9000/ready`` means the
endpoint is ``http://localhost:9000``). A trial's ``settings.endpoints``
overrides the endpoint, so a service on another host works; the path of the
probe stays from the template.

Health probes ignore the proxy settings of the environment: a proxy must not
stand between the forge and its services.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib import request as urlrequest

import yaml

from forge.docker import DOCKER, Docker, execute
from forge.errors import HarnessError
from forge.paths import NAME_RE, Repo

#: Key names of the template. ``description``, ``origin`` and ``status`` are
#: human notes the runner ignores; anything else unknown is an error.
KNOWN_KEYS = frozenset(
    {
        "service",
        "description",
        "image",
        "container_name",
        "restart",
        "ports",
        "environment",
        "ulimits",
        "healthcheck",
        "build",
        "origin",
        "status",
        "notes",
    }
)
HEALTHCHECK_KEYS = frozenset({"url", "interval", "timeout", "retries", "start_period"})
PROBE_TIMEOUT = 30.0
#: The wait for ``forge services up``: the template's start period plus its
#: retries at its interval, and some slack for image pulls.
WAIT_SLACK_SECONDS = 60.0
DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(h|m|s|ms)?\s*$")
DURATION_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001, None: 1.0}


def duration_seconds(value: Any, source: Path, where: str) -> float:
    """A Go-style duration as seconds: ``120s``, ``10s``, ``90m``, plain
    numbers too."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        found = DURATION_RE.match(value)
        if found:
            return float(found.group(1)) * DURATION_UNITS[found.group(2)]
    raise HarnessError(f"{source}: {where} must be a duration like '10s' or a number")


def _opener() -> urlrequest.OpenerDirector:
    """An opener that ignores the environment's proxies, netrc and CA
    overrides: the forge is the only client, on this host or its own wire."""
    return urlrequest.build_opener(urlrequest.ProxyHandler({}))


def probe(url: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """One readiness probe: ``True`` when the URL answers HTTP 200."""
    try:
        with _opener().open(url, timeout=timeout) as response:
            return response.status == 200
    except OSError:  # urllib raises URLError (an OSError) and TimeoutError
        return False


@dataclass(frozen=True)
class ServiceTemplate:
    """One named long-lived service, as its template spells it."""

    name: str
    image: str
    container_name: str
    restart: str | None
    ports: tuple[str, ...]
    environment: dict[str, str]
    ulimits: dict[str, str]
    healthcheck: dict[str, Any]
    build: str | None
    source: Path = field(default=Path("-"))

    def base_url(self) -> str:
        """The endpoint its clients call: the healthcheck URL without its
        path, else the first published port."""
        url = self.healthcheck.get("url")
        if isinstance(url, str) and "://" in url:
            parsed = url.split("/", 3)
            return "/".join(parsed[:3])
        for port in self.ports:
            published = port.split(":")[-2] if ":" in port else port
            return f"http://{published}"
        raise HarnessError(
            f"{self.source}: no 'healthcheck.url' and no ports; the endpoint is unknown"
        )

    def health_url(self, base_url: str | None = None) -> str:
        """The readiness probe, on the template's endpoint or an override."""
        url = self.healthcheck.get("url")
        base = base_url or self.base_url()
        if isinstance(url, str) and "://" in url:
            path = "/" + url.split("/", 3)[-1] if url.count("/") > 2 else ""
            return base + path
        return base

    def wait_limit(self) -> float:
        """How long ``up`` waits for readiness: start period plus the
        retries at their interval, plus slack."""
        health = self.healthcheck
        start = duration_seconds(health.get("start_period", 0), self.source, "'start_period'")
        interval = duration_seconds(health.get("interval", 10), self.source, "'interval'")
        retries = health.get("retries", 6)
        if not isinstance(retries, int) or retries < 1:
            raise HarnessError(f"{self.source}: 'retries' must be a positive integer")
        return start + retries * interval + WAIT_SLACK_SECONDS


def load_service(source: Path) -> ServiceTemplate:
    """Read one service template. Raises ``HarnessError`` when it breaks the
    rules."""
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise HarnessError(f"{source} is not valid YAML: {error}") from error
    if not isinstance(document, dict):
        raise HarnessError(f"{source} must be a mapping of keys to values")
    unknown = sorted(set(document) - KNOWN_KEYS)
    if unknown:
        raise HarnessError(f"{source} has unknown keys {', '.join(unknown)}")

    name = document.get("service")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise HarnessError(f"{source}: 'service' must be a lower-case name")
    if name != source.stem:
        raise HarnessError(f"{source}: 'service: {name}' does not match its file name")
    image = document.get("image")
    if not isinstance(image, str) or not image:
        raise HarnessError(f"{source}: needs 'image:'")
    ports = document.get("ports") or ()
    if not isinstance(ports, list) or not all(isinstance(item, str) for item in ports):
        raise HarnessError(f"{source}: 'ports' must be a list of 'ip:host:container' strings")
    environment = document.get("environment") or {}
    if not isinstance(environment, dict):
        raise HarnessError(f"{source}: 'environment' must be a mapping")
    ulimits = document.get("ulimits") or {}
    if not isinstance(ulimits, dict):
        raise HarnessError(f"{source}: 'ulimits' must be a mapping")
    healthcheck = document.get("healthcheck") or {}
    if not isinstance(healthcheck, dict):
        raise HarnessError(f"{source}: 'healthcheck' must be a mapping")
    unknown_health = sorted(set(healthcheck) - HEALTHCHECK_KEYS)
    if unknown_health:
        raise HarnessError(f"{source}: 'healthcheck' has unknown keys {', '.join(unknown_health)}")

    return ServiceTemplate(
        name=name,
        image=image,
        container_name=document.get("container_name") or f"forge-{name}",
        restart=document.get("restart"),
        ports=tuple(ports),
        environment={str(key): str(value) for key, value in environment.items()},
        ulimits={str(key): str(value) for key, value in ulimits.items()},
        healthcheck=dict(healthcheck),
        build=document.get("build"),
        source=source,
    )


def load_services(repo: Repo) -> dict[str, ServiceTemplate]:
    """Every template under ``services/``."""
    found: dict[str, ServiceTemplate] = {}
    for name in repo.service_names():
        template = load_service(repo.service_path(name))
        found[template.name] = template
    return found


# -- the operator's lifecycle -------------------------------------------------


def _ps_line(docker: Docker, container: str) -> str | None:
    """``docker ps`` status of one container name, or ``None``."""
    return docker.container_status(container)


def start_service(
    repo: Repo, template: ServiceTemplate, docker: Docker, log: Any = None
) -> None:
    """``forge services up <name>``: run the template's container detached,
    then wait until its probe answers. Raises ``HarnessError`` when the
    container exists or never becomes ready."""
    running = _ps_line(docker, template.container_name)
    if running is not None:
        raise HarnessError(
            f"{template.container_name} is already running ({running}); "
            f"stop it first with: forge services stop {template.name}"
        )
    argv = [DOCKER, "run", "-d", "--name", template.container_name]
    if template.restart:
        argv += ["--restart", template.restart]
    for key, value in template.ulimits.items():
        argv += ["--ulimit", f"{key}={value}"]
    for key, value in template.environment.items():
        argv += ["--env", f"{key}={value}"]
    for port in template.ports:
        argv += ["--publish", port]
    argv.append(template.image)
    done = execute(argv)
    if done.returncode != 0:
        raise HarnessError(
            f"cannot start {template.container_name}: {done.stderr.strip()[:300]}"
        )
    url = template.health_url()
    limit = template.wait_limit()
    if log is not None:
        log(f"{template.name}: {template.container_name} started; waiting for {url}")
    deadline = limit
    while deadline > 0.0:
        if probe(url, timeout=5.0):
            if log is not None:
                log(f"{template.name}: ready at {url}")
            return
        time.sleep(2.0)
        deadline -= 2.0
    raise HarnessError(
        f"{template.name} did not become ready within {limit:.0f} s; "
        f"its logs: docker logs {template.container_name}"
    )


def stop_service(template: ServiceTemplate, docker: Docker) -> None:
    """``forge services stop <name>``: remove the container. Best effort."""
    docker.remove(template.container_name)


def service_status(repo: Repo, docker: Docker) -> list[tuple[str, str]]:
    """``(name, status)`` for every template: its container state, or
    ``not running``."""
    rows: list[tuple[str, str]] = []
    for name in repo.service_names():
        template = load_service(repo.service_path(name))
        line = _ps_line(docker, template.container_name)
        rows.append((template.name, line or "not running"))
    return rows
