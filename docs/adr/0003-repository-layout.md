# Repository layout: three catalogs, corpora, trials

The forge will hold many components, services, images, corpora and their trials, so the tree separates what exists from what ran. Three parallel catalogs: `components/<name>/` (declaration + code), `services/<name>.yaml` (named long-lived instances), `images/<name>/<version>/` (build recipes versioned by directory — never edited in place, because recipes are shared across templates and used trials must keep pointing at the recipe that built their image). Two data homes: `schema/` and `corpus/<name>/{papers,sentences}/` (one directory per corpus, replacing kg-pilot's `standin/` + `text/` split). The workbench: `trials/<name>/` holding `trial.yaml`, `assets/`, and committed `results/` with a fixed-schema `summary.json`; raw outputs stay in gitignored `out/` and `cache/`, regenerable. Templates pin image versions via `image:` plus a `build:` pointer, so two components can run different versions of one image side by side.

Every trial is content-identified: the runner hashes the resolved inputs (trial config, component code, image digests, corpus files, schema) into a trial hash stamped on everything the trial produces — the content-addressing idea behind Git, Nix and Bazel, lifted to the trial level (kg-pilot already hashed stage inputs for its cache but never signed a whole run). A generated `trials/index.json` carries the hash as join key, so "which trial had the best X" is a one-line query over flat files.

This is deliberately not an experiment-tracking system: no server, no database, no client library — git plus jq are the stack. The escalation path is the summary schema itself: it is exactly the shape one would export into MLflow-style tooling if scale (many machines, thousands of runs, rich UI needs) ever demands it.

## Considered Options

- Nesting image recipes inside the template that uses them: rejected — recipes are shared (one gliner recipe backs three components; one corenlp recipe backs a service and a component).
- An experiment tracker (MLflow/W&B): rejected at this scale; exit documented above.
- kg-pilot's flat layout (`standin/` + `text/` cross-referenced by file stem, experiments as single YAML files, all results gitignored): rejected — corpus split across two directories, trial not self-contained, no home for preserved results.

## Consequences

- The runner ticket builds this skeleton and moves the provisional directories: `standin/` + `text/` fold into `corpus/standin/{papers,sentences}/`; `schema/aliases.csv` moves into the reference trial's `assets/`.
- Image recipes are immutable once used: a new version is a new directory.
- The `summary.json` key schema is defined with the runner; `trials/index.json` is generated, never hand-edited.
