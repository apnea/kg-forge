# Glossary

**Forge** — The kg-forge harness: where a component or service of a knowledge-graph construction flow is trialed, alone or composed with others.

**Trial** — One config-driven run of components (and services) against a corpus. The forge's unit of work; succeeds kg-pilot's "experiment" and "stack". A trial is expressed as configuration plus contract-conformant component code, never as edits to the harness.

**Component** — A piece of a knowledge-graph construction flow (parsing, coreference, entity extraction, relation extraction, cleanup, graph building) that reads contract-shaped input and writes contract-shaped output.

**Service** — A long-lived component reached over a network for the duration of trials, as opposed to a job that starts, processes, and exits.

**Job** — A component executed start-to-finish per invocation (in kg-pilot, one paper per invocation), as opposed to a long-lived service.

**Contract** — The file shapes every component reads and writes, plus the rules the forge enforces on them. Nothing downstream is edited to match a component: a component that cannot meet the contract is fixed or dropped.
