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

## Trial assets (ticket "Bring over trial assets"; paths finalized by the runner ticket per ADR-0003)

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `corpus/standin/papers/2312.00964v3.pdf` | `standin/2312.00964v3.pdf` | none — gitignored, local only |
| `corpus/standin/papers/2612.14744v1.pdf` | `standin/2612.14744v1.pdf` | none — gitignored, local only |
| `corpus/standin/papers/MANIFEST.md` | `standin/MANIFEST.md` | none |
| `corpus/standin/sentences/2312.00964v3.sentences.json` | `text/2312.00964v3.sentences.json` | `paper_id`→`doc_id`; validates under forge_contract 2.0.0 (269 sentences) |
| `corpus/standin/sentences/2612.14744v1.sentences.json` | `text/2612.14744v1.sentences.json` | `paper_id`→`doc_id`; validates under forge_contract 2.0.0 (397 sentences) |
| `schema/scierc.json` | `schema/scierc.json` | none — this is the schema kg-pilot's PLAN called `schema_v1.json`; no separate v1 file exists there, the experiments all reference `scierc.json` |
| `trials/gliner-ref/assets/aliases.csv` | `schema/aliases.csv` | none — moved into the reference trial's assets per ADR-0003 |

Not brought: `schema/guidelines.md` (the marking guide — evaluation side, map
fog) and `text/*.tei.xml` (raw GROBID output, re-derivable from the PDFs;
only the contract's `sentences.json` stored form matters here).

## Container catalog (ticket "Container catalog: services and job images as revivable templates")

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `services/grobid.yaml` | `docker-compose.yml` (grobid service) | re-expressed as a service template per ADR-0001; container renamed `forge-grobid`; the `.env` port indirection collapsed to fixed loopback ports (a trial overrides host/port); operational comments (heap sizing, core dumps, `segmentSentences=1`) carried forward |
| `services/corenlp.yaml` | `docker-compose.yml` (corenlp service) | same; adds a `build:` pointer to the preserved recipe |
| `components/coreferee/component.yaml` | `src/kgp/registry.py` (coreferee) | re-expressed as a component template; role vocabulary (`fills`/`reads`) translated to record types (`emits`/`consumes`); `status: preserved` — code still lives in kg-pilot `stacks/gliner` |
| `components/gliner-ner/component.yaml` | `src/kgp/registry.py` (gliner-ner) | same |
| `components/gliner-relex/component.yaml` | `src/kgp/registry.py` (gliner-relex) | same |
| `components/dygiepp/component.yaml` | `src/kgp/registry.py` (dygiepp) | same; its stack defaults (model, dataset, label map) surfaced as params; preserved, never rebuilt |
| `components/openie/component.yaml` | `src/kgp/registry.py` (openie) + `src/kgp/services.py` | same; kind `service`, bound to the corenlp template instead of a hardcoded localhost URL |
| `images/corenlp/4.6.0/` (Dockerfile, checksums.txt) | `images/corenlp/` | moved into its version directory (ADR-0003); the build-command comment now names the versioned path — otherwise unchanged |
| `images/gliner/0.1.0/` (Dockerfile, dockerignore, requirements) | `images/gliner/` | moved into its version directory; the `COPY images/gliner/requirements.txt` line and the dockerignore allow-list now name the versioned path — otherwise unchanged |
| `images/dygiepp/0.1.0/` (Dockerfile, ATTEMPT.md) | `images/dygiepp/` | moved into its version directory; two path comments updated — otherwise unchanged, the failure record kept with the recipe |

Note: image tags stay `kgp/...` because those tags name images that exist on
this host; retagging to `forge/...` is a one-line change per template if
wanted. The five components are declarations only — porting GLiNER-stack code
is the reference trial's job; dygiepp/openie stay preserved indefinitely.
