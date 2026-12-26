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
| `contract/forge_contract/__init__.py` | `contract/kgp_contract/__init__.py` | package rename; `__version__` now reads 2.0.0 (the extraction had left the 1.2.0 constant; fixed with the runner port, which hashes it into cache keys) |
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
is the reference trial's job; dygiepp stays preserved indefinitely. Image ids
on this host at the reference trial (2026-12-26): `kgp/gliner:0.1.0`
`sha256:3a14f4f2aa28ff6b135e2bcc0691fb10a88ff1dc68ec8ca236f05c3ff1b4b87d`,
`kgp/corenlp:4.6.0`
`sha256:dccd332712e4e3e92029cf4aa756f63332ffd0951c6856864d2376bdf1b6b466`,
`kgp/dygiepp:0.1.0`
`sha256:52f5379b67214290ba11b5c084434d3410c067e2516c71f28d2b6c7c6cacaaff`.

## The runner (ticket "Runner core: config-driven trial execution with cache")

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `src/forge/errors.py` | `src/kgp/errors.py` | package rename only |
| `src/forge/paths.py` | `src/kgp/paths.py` | rewritten for the ADR-0003 layout: root markers components/services/trials, `corpus/<name>/`, `trials/<name>/`, results and index paths |
| `src/forge/cache.py` | `src/kgp/cache.py` | + `every_file` (the corpus walk), `trial_digest` (the trial hash, ADR-0003); the harness hash covers `src/forge/*.py` |
| `src/forge/docker.py` | `src/kgp/docker.py` | container names `forge-…`; + `container_status` and `detach` for the service lifecycle |
| `src/forge/gpu.py` | `src/kgp/gpu.py` | thread renamed only |
| `src/forge/report.py` | `src/kgp/report.py` | `paper_id`→`doc_id`; document-word reserved keys for the future evaluation reader |
| `src/forge/component.py` | `src/kgp/registry.py` | the Python registry replaced by `component.yaml` discovery (inventory hardcode 1); params defaults, kinds, consumes/emits validated against the contract's record types |
| `src/forge/service.py` | `src/kgp/services.py` + `docker-compose.yml` | no client classes (component code owns clients); template loading, endpoint/health derivation, and the operator's `forge services up/stop/status` |
| `src/forge/trial.py` | `src/kgp/experiments.py` | the fixed role vocabulary replaced by stage lists with stage-name reads (inventory hardcode 2); settings from a closed set |
| `src/forge/stage.py` | `src/kgp/stage.py` | `SERVICE_RUNNERS` and the localhost CoreNLP replaced by one invocation convention for all three kinds (ADR-0004, inventory hardcode 3); upstream staged per consumed record type |
| `src/forge/run.py` | `src/kgp/run.py` | trial orchestration; + the trial hash stamped on report and cache metadata, `results/summary.json`, generated `trials/index.json`; JSONL aggregates replace parquet |
| `src/forge/warmup.py` | `src/kgp/warmup.py` | discovery-based (no registry); models read from trial files; `paper_id`→`doc_id` |
| `src/forge/cli.py` | `src/kgp/cli.py` | subcommands `run`, `warmup`, `services`, `images`, `index`; no parse/graph commands |
| `pyproject.toml` | `pyproject.toml` | package `kg-forge`, script `forge`; dependencies trimmed to forge-contract + pyyaml (pandas, pyarrow, networkx, kglab, openpyxl, requests not ported) |
| `tests/` | `tests/test_harness_*.py`, `tests/conftest.py` | adapted to the forge fixture: job stages via a fake Docker client, service/host stages running their real scripts |

Not brought from the runner: `parse.py` and `tei.py` (parse is a component
and arrives when a trial needs raw PDFs — the stand-in corpus is already
parsed), `graph.py`/`canonical.py` (KG export shapes, map fog), `tables.py`
(parquet aggregation, with the evaluation), `evaluation/` (map fog),
`openie.py`/`rules.py` (the openie component's own code; ported with the
reference trial, see below).

## The GLiNER components (ticket "Reference trial: GLiNER stack end-to-end as pure config")

The GLiNER-stack component code moved from kg-pilot's `stacks/gliner` into the
catalog's code directories, so `components/<name>/code/` is mounted at `/work`
unchanged. Shared helpers were copied per component (each code directory is
self-contained: it is the whole mount). `forge_contract` 2.0.0 is vendored into
each `code/forge_contract/` because the built image carries only `kgp_contract`
1.2.0, which predates the `doc_id` rename; the vendored copy is stdlib-only, so
the same code runs in the container and as a host subprocess, and its hash is
part of the stage's cache version. Declarations flipped from
`status: preserved` to `status: ported`; `warmup: warmup.py` stays on
gliner-ner alone (one warmer per image: it fetches both GLiNER models into the
`kgp_hf_cache` volume and probes spaCy + coreferee).

| Forge path | Origin (kg-pilot) | Changes |
|---|---|---|
| `components/coreferee/code/{coref,common}.py` | `stacks/gliner/{coref,common}.py` | `kgp_contract`→`forge_contract`; `paper_id`→`doc_id` (variable and helper names only); paper→document wording |
| `components/gliner-ner/code/{ner,common,gliner_io,warmup}.py` | `stacks/gliner/` same names | as coreferee; warmup.py's mount example now names `components/gliner-ner/code` |
| `components/gliner-relex/code/{rel,common,gliner_io}.py` | `stacks/gliner/` same names | as coreferee; upstream key `ner`→`entity` (`entity.assertions.jsonl`, ADR-0004); `--entities ner` choice renamed to `entity` |
| `components/*/code/forge_contract/` | `contract/forge_contract/` (this repo, 2.0.0) | verbatim copy per code directory, see above |

Verification: `python <script> --help` runs on the host for all three (no
torch/spaCy at import time); the container runs are the reference trial's own.
