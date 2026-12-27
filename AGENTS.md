# kg-forge

## Checks

`make check` runs everything that must pass: `uv run pytest` (contract and runner tests) and ruff. Run it after code changes. A pre-commit hook (`.pre-commit-config.yaml`, install with `pre-commit install`) runs the same check on every commit.

## Reference: kg-pilot

`~/src/kg-pilot` is the read-only reference this repo was extracted from; never write into it. Harness modules live in `src/kgp/`, component code in `stacks/<name>/`, experiment configs in `experiments/*.yaml`.

## Agent skills

### Issue tracker

Issues live in GitHub Issues on `apnea/kg-forge` (public), via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary; label strings equal their role names. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
