# Extraction provenance

Everything extracted from kg-pilot lands here as a fresh copy (map decision:
no git-history grafts; kg-pilot is read-only reference and never modified).
This note records where each file came from and what changed.

Source: `~/src/kg-pilot` at commit `2bdf7ec` (2026-12-26).

## The contract library (ticket "Extract forge_contract")

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `contract/README.md` | `contract/README.md` | `paper_id`→`doc_id`; experiment/stack vocabulary→trial; forge header with extraction + version note; sections 5 and 9 marked inherited (composition model supersedes their shape, ADR-0001) |
| `contract/VERSION` | `contract/VERSION` | 1.2.0 → 2.0.0 (breaking field rename, ADR-0002) |
| `contract/pyproject.toml` | `contract/pyproject.toml` | package name `kgp-contract`→`forge-contract`; wheel package `forge_contract`; description |
| `contract/forge_contract/__init__.py` | `contract/kgp_contract/__init__.py` | package rename |
| `contract/forge_contract/assertions.py` | `contract/kgp_contract/assertions.py` | `paper_id`→`doc_id` (row keys, helpers, docs) |
| `contract/forge_contract/canon.py` | `contract/kgp_contract/canon.py` | package rename only |
| `contract/forge_contract/cli.py` | `contract/kgp_contract/cli.py` | package rename; help text |
| `contract/forge_contract/schema.py` | `contract/kgp_contract/schema.py` | package rename only |
| `contract/forge_contract/sentences.py` | `contract/kgp_contract/sentences.py` | `paper_id`→`doc_id`; `PAPER_ID_RE`→`DOC_ID_RE`; sent-id regex group `paper`→`doc`; document wording in docstrings |
| `contract/forge_contract/scope.py` | `contract/kgp_contract/scope.py` | package rename only — this is the paper-scope rule; its domain language stays |
| `contract/tests/test_contract.py` | `contract/tests/test_contract.py` | package rename |
| `contract/tests/fixtures/aliases.csv` | `contract/tests/fixtures/aliases.csv` | unchanged |
| `contract/tests/fixtures/schema_min.json` | `contract/tests/fixtures/schema_min.json` | unchanged |
| `contract/tests/fixtures/standin_00.assertions.jsonl` | `contract/tests/fixtures/standin_00.assertions.jsonl` | `paper_id`→`doc_id` |
| `contract/tests/fixtures/standin_00.sentences.json` | `contract/tests/fixtures/standin_00.sentences.json` | `paper_id`→`doc_id` |

Verification at extraction: 34/34 tests pass (`PYTHONPATH=contract uv run
--with pytest --python 3.12 pytest contract/tests`), ruff clean.

## Trial assets (ticket "Bring over trial assets: stand-in corpus, schema, aliases")

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `standin/2312.00964v3.pdf` | `standin/2312.00964v3.pdf` | none — gitignored, local only |
| `standin/2612.14744v1.pdf` | `standin/2612.14744v1.pdf` | none — gitignored, local only |
| `standin/MANIFEST.md` | `standin/MANIFEST.md` | none |
| `text/2312.00964v3.sentences.json` | `text/2312.00964v3.sentences.json` | `paper_id`→`doc_id`; validates under forge_contract 2.0.0 (269 sentences) |
| `text/2612.14744v1.sentences.json` | `text/2612.14744v1.sentences.json` | `paper_id`→`doc_id`; validates under forge_contract 2.0.0 (397 sentences) |
| `schema/scierc.json` | `schema/scierc.json` | none — this is the schema kg-pilot's PLAN called `schema_v1.json`; no separate v1 file exists there, the experiments all reference `scierc.json` |
| `schema/aliases.csv` | `schema/aliases.csv` | none |

Not brought: `schema/guidelines.md` (the marking guide — evaluation side, map
fog) and `text/*.tei.xml` (raw GROBID output, re-derivable from the PDFs;
only the contract's `sentences.json` stored form matters here).
