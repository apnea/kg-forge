# Trials declare stages; the harness knows no pipeline

A trial must be expressible purely as configuration — kg-pilot's flaw was a Python component registry and a hardcoded role vocabulary (`coref`, `ner`, `rel`, fixed order) that forced a harness edit for every new component or pipeline shape. We decided: a **trial** lists its **stages** in execution order, each stage naming a **component** (auto-discovered from a directory per component), what earlier stages it reads (default: the previous stage), its execution **kind** (job, service, or host; defaulting from the component, overridable per stage), and, when it is a service, a service template by name from a `services/` catalog. The trial also names its corpus and its settings (timeouts, GPU, output directory, RDF namespace). The runner executes whatever the trial names; it hardcodes no roles, components, or service wiring. One stage is one component invocation whose single output file may mix record types, so a multi-output component needs no merge logic.

## Considered Options

- Fixed known roles (kg-pilot's model): rejected — adding a stage kind would again be a harness edit, the flaw this forge exists to remove.
- Full stage graph (any topology, cycle detection): rejected — trial pipelines are small and ordered lists with explicit `reads` cover fan-in without a graph engine.
- Central `components.yaml` catalog: rejected — every new component would edit one shared file, the same drift failure mode as the Python registry.
- docker-compose as the service template format: rejected — compose is a deployment format; trials would still need endpoints and health checks in a second place.
- Cleanup/graph staying harness-internal: rejected — cleanup variants would need harness edits; they are ordinary stages of kind `host`.

## Consequences

- The runner is generic: it stages whatever the trial names and cannot special-case any component.
- Services are started by the operator (`forge services up <name>`); the runner only health-checks the services a trial names and fails with a precise message when one is down — no hidden container lifecycle.
- Unused service templates (GROBID, CoreNLP, DyGIE++) persist in the catalog and stay revivable by config.
- Job containers keep kg-pilot's contract mount layout unchanged; only the wiring around it changed.
- "Stage" replaces kg-pilot's "role" as the canonical term.
