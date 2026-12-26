"""The components a trial can name, discovered from ``components/<name>/
component.yaml`` (ADR-0001: the harness hardcodes no components).

One directory per component. ``component.yaml`` declares how it executes:
its kinds (``job`` in a container, ``service`` through a long-lived service
template, ``host`` in the forge's own environment), the image a job runs in,
the script that runs, the record types it consumes and emits, and default
parameters. The component's code lives in ``components/<name>/code/`` — the
directory mounted at ``/work`` for a job, the script's home for ``service``
and ``host`` kinds — and is hashed into the cache key, so changing code never
rebuilds an image.

``description``, ``origin`` and ``status`` are notes for humans; the runner
ignores them. Anything else unknown is an error, so a typo cannot silently
disable a declaration field.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import forge_contract as kc
import yaml

from forge.errors import HarnessError
from forge.paths import NAME_RE, Repo

KINDS = ("job", "service", "host")

#: Fields the runner reads, plus the human-notes fields it ignores.
KNOWN_KEYS = frozenset(
    {
        "component",
        "description",
        "kind",
        "kinds",
        "image",
        "build",
        "script",
        "code",
        "warmup",
        "volumes",
        "service",
        "consumes",
        "emits",
        "params",
        "origin",
        "status",
        "notes",
    }
)


def check_param_value(source: Path, where: str, value: Any) -> None:
    """A parameter value must survive a command line: a scalar, or a list of
    scalars."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return
    if isinstance(value, list) and all(
        item is None or isinstance(item, (str, int, float, bool)) for item in value
    ):
        return
    raise HarnessError(f"{source}: {where} must be a string, number, boolean or null")


def _record_types(source: Path, where: str, value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise HarnessError(f"{source}: {where} must be a list of record types")
    unknown = [item for item in value if item not in kc.RECORD_TYPES]
    if unknown:
        raise HarnessError(
            f"{source}: {where} names {', '.join(unknown)}; the record types are "
            f"{', '.join(kc.RECORD_TYPES)}"
        )
    return tuple(value)


def _volumes(source: Path, value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise HarnessError(f"{source}: 'volumes' must be a list of 'name:/path' strings")
    for item in value:
        name, _, path = item.partition(":")
        if not name or name.startswith("/") or not path.startswith("/"):
            raise HarnessError(f"{source}: {item!r} is not a named volume spelled name:/path")
    return tuple(value)


@dataclass(frozen=True)
class Component:
    """One named component, as its declaration spells it."""

    name: str
    kind: str
    kinds: tuple[str, ...]
    image: str | None
    build: str | None
    script: str | None
    code: str
    warmup: str | None
    volumes: tuple[str, ...]
    service: str | None
    consumes: tuple[str, ...]
    emits: tuple[str, ...]
    params: dict[str, Any] = field(default_factory=dict)
    source: Path = Path("-")

    def supports(self, kind: str) -> bool:
        return kind in self.kinds

    @property
    def code_dir(self) -> Path:
        return self.source.parent / "code"


def load_component(source: Path) -> Component:
    """Read one ``component.yaml``. Raises ``HarnessError`` when it breaks
    the rules."""
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise HarnessError(f"{source} is not valid YAML: {error}") from error
    if not isinstance(document, dict):
        raise HarnessError(f"{source} must be a mapping of keys to values")
    unknown = sorted(set(document) - KNOWN_KEYS)
    if unknown:
        raise HarnessError(f"{source} has unknown keys {', '.join(unknown)}")

    name = document.get("component")
    directory = source.parent.name
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise HarnessError(f"{source}: 'component' must be a lower-case name")
    if name != directory:
        raise HarnessError(
            f"{source}: 'component: {name}' does not match its directory {directory}"
        )

    kind = document.get("kind")
    if kind is None:
        raise HarnessError(f"{source}: needs 'kind:' (job, service or host)")
    if kind not in KINDS:
        raise HarnessError(f"{source}: 'kind: {kind}' is not one of {', '.join(KINDS)}")
    declared_kinds = document.get("kinds")
    if declared_kinds is None:
        kinds = (kind,)
    else:
        kinds = _string_list(source, "'kinds'", declared_kinds)
        for item in kinds:
            if item not in KINDS:
                raise HarnessError(f"{source}: 'kinds' names '{item}', which is not a kind")
        if kind not in kinds:
            raise HarnessError(f"{source}: 'kinds' omits the component's own kind '{kind}'")

    image = document.get("image")
    if kind == "job" and (not isinstance(image, str) or not image):
        raise HarnessError(f"{source}: a job component needs 'image:'")
    if image is not None and not isinstance(image, str):
        raise HarnessError(f"{source}: 'image' must be a tag")

    script = document.get("script")
    if not isinstance(script, str) or not script:
        raise HarnessError(f"{source}: needs 'script:' (the file the kind runs)")

    code = document.get("code")
    if code is not None and not isinstance(code, str):
        raise HarnessError(f"{source}: 'code' must be a directory path")

    service = document.get("service")
    if kind == "service" and (not isinstance(service, str) or not service):
        raise HarnessError(f"{source}: a service component needs 'service:' (a template name)")
    if service is not None and not isinstance(service, str):
        raise HarnessError(f"{source}: 'service' must be a template name")

    params = document.get("params") or {}
    if not isinstance(params, dict):
        raise HarnessError(f"{source}: 'params' must be a mapping of parameter to value")
    for key, item in params.items():
        if not isinstance(key, str) or not key:
            raise HarnessError(f"{source}: 'params' keys must be strings")
        check_param_value(source, f"params.{key}", item)

    warmup = document.get("warmup")
    if warmup is not None and not isinstance(warmup, str):
        raise HarnessError(f"{source}: 'warmup' must be a script name")

    return Component(
        name=name,
        kind=kind,
        kinds=kinds,
        image=image,
        build=document.get("build"),
        script=script,
        code=code or str(source.parent / "code"),
        warmup=warmup,
        volumes=_volumes(source, document.get("volumes")),
        service=service,
        consumes=_record_types(source, "'consumes'", document.get("consumes")),
        emits=_record_types(source, "'emits'", document.get("emits")),
        params=dict(params),
        source=source,
    )


def _string_list(source: Path, where: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise HarnessError(f"{source}: {where} must be a list of names")
    return tuple(value)


def load_components(repo: Repo) -> dict[str, Component]:
    """Discover every component under ``components/``. Raises
    ``HarnessError`` when one declaration breaks the rules."""
    found: dict[str, Component] = {}
    for directory in repo.component_dirs():
        component = load_component(directory / "component.yaml")
        if component.name in found:  # pragma: no cover - one yaml per directory
            raise HarnessError(f"{component.source}: duplicate component '{component.name}'")
        found[component.name] = component
    return found
