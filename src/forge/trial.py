"""Trial files: ``trials/<name>/trial.yaml`` (contract/README.md, section 5,
ADR-0001).

A trial names its corpus and schema, and lists its stages in execution
order. One stage names a component, the parameters passed to it (on top of
the component's defaults), optionally another execution kind, and — for a
service stage — the service template it talks to. ``reads:`` names the
earlier stages whose outputs this stage consumes; omitted means "the
previous stage only". ``replaces:`` names earlier stages whose outputs this
stage supersedes in the aggregate (ADR-0005). The harness hardcodes no
roles, components, services or wiring: it executes whatever the trial names.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from forge.component import Component, check_param_value, load_components
from forge.errors import HarnessError
from forge.paths import NAME_RE, Repo
from forge.service import ServiceTemplate, load_services

STAGE_KEYS = frozenset({"stage", "component", "params", "kind", "reads", "service", "replaces"})
SETTINGS_KEYS = frozenset(
    {"gpus", "job_timeout", "request_timeout", "endpoints", "rdf_namespace", "output"}
)
TRIAL_KEYS = frozenset({"trial", "title", "corpus", "schema", "settings", "stages"})
DEFAULT_JOB_TIMEOUT = 3600.0
DEFAULT_REQUEST_TIMEOUT = 300.0


@dataclass(frozen=True)
class StageSpec:
    """One stage of a trial, resolved against its component."""

    name: str
    component: str
    kind: str
    params: dict[str, Any]
    reads: tuple[str, ...]
    service: str | None
    replaces: tuple[str, ...]


@dataclass(frozen=True)
class Trial:
    """One trial file, resolved and checked."""

    name: str
    title: str
    corpus: str
    schema: Path
    stages: tuple[StageSpec, ...]
    settings: dict[str, Any]
    source: Path

    def stage(self, name: str) -> StageSpec | None:
        return next((spec for spec in self.stages if spec.name == name), None)

    def setting(self, key: str, default: Any) -> Any:
        return self.settings.get(key, default)


def _resolved_stages(
    source: Path, entries: Any, components: dict[str, Component]
) -> tuple[StageSpec, ...]:
    if not isinstance(entries, list) or not entries:
        raise HarnessError(f"{source}: needs at least one entry under 'stages:'")
    resolved: list[StageSpec] = []
    names: set[str] = set()
    replaced_by: dict[str, str] = {}
    emits_so_far: dict[str, set[str]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise HarnessError(f"{source}: every entry of 'stages:' must be a mapping")
        unknown = sorted(set(entry) - STAGE_KEYS)
        if unknown:
            raise HarnessError(f"{source}: a stage has unknown keys {', '.join(unknown)}")
        name = entry.get("stage")
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise HarnessError(f"{source}: a stage needs 'stage:', a lower-case name")
        if name in names:
            raise HarnessError(f"{source}: stage '{name}' appears twice")
        component_name = entry.get("component")
        if not isinstance(component_name, str) or not component_name:
            raise HarnessError(f"{source}: stage '{name}' needs 'component:'")
        component = components.get(component_name)
        if component is None:
            raise HarnessError(
                f"{source}: stage '{name}' names '{component_name}', which is not a component; "
                f"the components are {', '.join(sorted(components)) or 'none'}"
            )
        kind = entry.get("kind") or component.kind
        if kind != component.kind and not component.supports(kind):
            raise HarnessError(
                f"{source}: stage '{name}' asks for kind '{kind}', but '{component.name}' "
                f"supports {', '.join(component.kinds)}"
            )
        params = dict(component.params)
        overrides = entry.get("params") or {}
        if not isinstance(overrides, dict):
            raise HarnessError(f"{source}: stage '{name}' params must be a mapping")
        for key, item in overrides.items():
            if not isinstance(key, str) or not key:
                raise HarnessError(f"{source}: stage '{name}' params keys must be strings")
            check_param_value(source, f"stage '{name}' params.{key}", item)
        params.update(overrides)

        reads = entry.get("reads")
        if reads is None:
            read_names: tuple[str, ...] = () if not resolved else (resolved[-1].name,)
        else:
            if not isinstance(reads, list) or not all(isinstance(item, str) for item in reads):
                raise HarnessError(f"{source}: stage '{name}' reads must be a list of stage names")
            for earlier in reads:
                if earlier not in names:
                    raise HarnessError(
                        f"{source}: stage '{name}' reads '{earlier}', which is not an "
                        "earlier stage of this trial"
                    )
            seen: list[str] = []
            for earlier in reads:
                if earlier not in seen:
                    seen.append(earlier)
            read_names = tuple(seen)

        replaces = entry.get("replaces")
        if replaces is None:
            replaced_names: tuple[str, ...] = ()
        else:
            if not isinstance(replaces, list) or not all(
                isinstance(item, str) for item in replaces
            ):
                raise HarnessError(
                    f"{source}: stage '{name}' replaces must be a list of stage names"
                )
            for earlier in replaces:
                if earlier not in names:
                    raise HarnessError(
                        f"{source}: stage '{name}' replaces '{earlier}', which is not an "
                        "earlier stage of this trial"
                    )
                if earlier in replaced_by:
                    raise HarnessError(
                        f"{source}: stage '{earlier}' is already replaced by "
                        f"'{replaced_by[earlier]}'; a stage is replaced by one later stage only"
                    )
            seen_replaced: list[str] = []
            for earlier in replaces:
                if earlier not in seen_replaced:
                    replaced_by[earlier] = name
                    seen_replaced.append(earlier)
            replaced_names = tuple(seen_replaced)

        service = entry.get("service") or component.service
        if kind == "service" and not service:
            raise HarnessError(
                f"{source}: stage '{name}' runs kind 'service' but no service template "
                "is named; give the component or the stage a 'service:'"
            )
        if service is not None and kind != "service":
            raise HarnessError(
                f"{source}: stage '{name}' names a service but runs kind '{kind}'; "
                "only a service stage talks to one"
            )

        spec = StageSpec(
            name=name,
            component=component_name,
            kind=kind,
            params=params,
            reads=read_names,
            service=service,
            replaces=replaced_names,
        )
        resolved.append(spec)
        names.add(name)
        emits_so_far[name] = set(component.emits)
    return tuple(resolved)


def load_trial(
    repo: Repo,
    name: str,
    components: dict[str, Component] | None = None,
    services: dict[str, ServiceTemplate] | None = None,
) -> Trial:
    """Read ``trials/<name>/trial.yaml``. Raises ``HarnessError`` when the
    file breaks the rules."""
    if not NAME_RE.match(name or ""):
        raise HarnessError(f"{name!r} is not a trial name: use lower-case words like 'gliner-ref'")
    source = repo.trial_path(name)
    if not source.is_file():
        known = ", ".join(repo.trial_names()) or "none"
        raise HarnessError(f"no trial file {repo.rel(source)}; trials are: {known}")
    try:
        document = yaml.safe_load(source.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise HarnessError(f"{repo.rel(source)} is not valid YAML: {error}") from error
    if not isinstance(document, dict):
        raise HarnessError(f"{repo.rel(source)} must be a mapping of keys to values")
    unknown = sorted(set(document) - TRIAL_KEYS)
    if unknown:
        raise HarnessError(f"{repo.rel(source)} has unknown keys {', '.join(unknown)}")

    declared = document.get("trial")
    if declared is not None and declared != name:
        raise HarnessError(
            f"{repo.rel(source)} says 'trial: {declared}', but it is loaded as '{name}'"
        )
    title = document.get("title")
    if title is None:
        title = name
    if not isinstance(title, str):
        raise HarnessError(f"{repo.rel(source)}: 'title' must be a string")
    corpus = document.get("corpus")
    if not isinstance(corpus, str) or not corpus:
        raise HarnessError(f"{repo.rel(source)}: needs 'corpus: <name>' (corpus/<name>/)")
    if not repo.corpus_path(corpus).is_dir():
        raise HarnessError(
            f"{repo.rel(source)}: no corpus directory {repo.rel(repo.corpus_path(corpus))}"
        )
    schema_value = document.get("schema")
    if not isinstance(schema_value, str) or not schema_value:
        raise HarnessError(f"{repo.rel(source)}: needs the schema file, as 'schema: schema/...'")
    schema = repo.resolve(schema_value)
    if not schema.is_file():
        raise HarnessError(f"{repo.rel(source)}: no schema file at {repo.rel(schema)}")

    settings = document.get("settings") or {}
    if not isinstance(settings, dict):
        raise HarnessError(f"{repo.rel(source)}: 'settings' must be a mapping")
    unknown_settings = sorted(set(settings) - SETTINGS_KEYS)
    if unknown_settings:
        raise HarnessError(
            f"{repo.rel(source)}: 'settings' has unknown keys {', '.join(unknown_settings)}; "
            f"the settings are {', '.join(sorted(SETTINGS_KEYS))}"
        )
    if not isinstance(settings.get("gpus", False), bool):
        raise HarnessError(f"{repo.rel(source)}: settings.gpus must be a boolean")
    for key in ("job_timeout", "request_timeout"):
        value = settings.get(key)
        if value is not None and (not isinstance(value, (int, float)) or value < 0):
            raise HarnessError(f"{repo.rel(source)}: settings.{key} must be a number of seconds")
    endpoints = settings.get("endpoints") or {}
    if not isinstance(endpoints, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in endpoints.items()
    ):
        raise HarnessError(f"{repo.rel(source)}: settings.endpoints must map a service to a URL")
    for key in ("rdf_namespace", "output"):
        value = settings.get(key)
        if value is not None and not isinstance(value, str):
            raise HarnessError(f"{repo.rel(source)}: settings.{key} must be a string")

    components = components if components is not None else load_components(repo)
    stages = _resolved_stages(source, document.get("stages"), components)

    services = services if services is not None else load_services(repo)
    for spec in stages:
        if spec.service is not None and spec.service not in services:
            raise HarnessError(
                f"{repo.rel(source)}: stage '{spec.name}' names service '{spec.service}', "
                f"which is not a template; the templates are {', '.join(services) or 'none'}"
            )

    trial = Trial(
        name=name,
        title=title,
        corpus=corpus,
        schema=schema,
        stages=stages,
        settings=dict(settings),
        source=source,
    )
    return trial


def coverage_warnings(trial: Trial, components: dict[str, Component]) -> list[str]:
    """Stages that consume a record type none of the stages they read emits."""
    notes: list[str] = []
    emits: dict[str, set[str]] = {}
    for spec in trial.stages:
        component = components[spec.component]
        provided: set[str] = set()
        for name in spec.reads:
            earlier = trial.stage(name)
            if earlier is not None:
                provided |= emits.get(name, set())
        missing = sorted(set(component.consumes) - provided)
        if missing:
            notes.append(
                f"stage '{spec.name}' consumes {', '.join(missing)} but no stage it reads "
                "emits them; it will see empty upstream files"
            )
        emits[spec.name] = set(component.emits)
    return notes
