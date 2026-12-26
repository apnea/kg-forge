# One invocation convention: every stage runs the same command line

kg-pilot ran its stages three ways: jobs as containers, its one service
component through an in-process host function wired by name
(`SERVICE_RUNNERS` in the harness, with a localhost CoreNLP URL baked in),
and parsing outside the component system entirely. Three of the four
hardcoded structures in the inventory die if the runner knows exactly one
invocation shape and the kind decides only where it runs.

## Decision

- Every stage — job, service or host — runs the contract section 6 command
  line: a script with `--input`, `--schema`, `--upstream`, `--output`, plus
  the trial's params as `--key value`. Exit 0 is success, 2 is a contract
  error, anything else is a crash.
- The runner stages, per record type the component `consumes`, one
  `<record_type>.assertions.jsonl` under the upstream directory, built from
  the outputs of the stages the trial says it reads, in reads order. A
  consumed type that nothing upstream produced arrives as an empty file:
  component code never sees stage names and never special-cases absence.
- A job runs in its image with its code mounted at `/work`. A service or
  host stage runs the component's own script as a **subprocess** of the
  runner, in the forge's environment. A service stage first health-checks
  the service template its component names and passes the endpoint as
  `--endpoint`; a trial's `settings.endpoints` overrides it. Per-request
  limits are component params, not harness flags.
- Timing and GPU sampling wrap every invocation, whatever the kind; the
  cache key, the run report and the trial hash treat all kinds alike.

## Considered Options

- Keeping kg-pilot's in-process service runners keyed by component name:
  rejected — it is hardcode 3 of the inventory; adding a service component
  would again be a harness edit.
- Naming upstream files by stage (`<stage>.assertions.jsonl`): rejected —
  component code would have to know the trial's stage names, tying catalog
  code to trial config.
- Passing harness settings (`request_timeout`) as implicit flags: rejected —
  a component's argparse would choke on flags it never declared; a component
  declares the params it takes.
- In-process import of service/host code: rejected — component dependencies
  would leak into the harness process, and exit-code semantics (2 = contract
  error) would have no carrier.

## Consequences

- A component is portable across the kinds it declares: a trial may promote
  a job component to `host` for cheap experiments, per ADR-0001.
- Host and service components' third-party imports must exist in the forge's
  own environment; their code directories carry that burden, not the runner.
- The reference trial's GLiNER port reads `entity.assertions.jsonl` and
  `coref.assertions.jsonl` where kg-pilot's scripts read `ner.assertions.jsonl`
  and `coref.assertions.jsonl` — a rename, not a redesign.
- The aggregate of a run is contract-shaped JSONL (`out/<trial>/
  assertions.jsonl`), not parquet: zero heavy dependencies in the runner;
  parquet returns only if the evaluation port wants it.
