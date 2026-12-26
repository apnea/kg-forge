# Where kg-pilot hardcodes: runner and stack inventory

Ticket: "Where kg-pilot hardcodes: runner and stack inventory" (apnea/kg-forge, wayfinder:research). Date: 2026-12-26. Source tree read read-only at `~/src/kg-pilot` (nothing modified). All `file:line` references are relative to the kg-pilot root.

The intended design, per `docs/PLAN.md` (Part B rules) and `contract/README.md` §5: "An experiment is a YAML file naming the image for each stage. A new stack is a new YAML file, not a rebuild", and "another field is the same images plus a new config; a new schema is a config edit". The experiment YAML genuinely carries: the schema path, the role→component mapping, per-role `params` (model id, thresholds, rules CSV), and `cleanup.aliases` (`src/kgp/experiments.py:98-126`). Params flow to job containers as `--key value` flags (`src/kgp/docker.py:73-87`) and into cache keys (`contract/README.md` §8). The wall is everything the YAML cannot reach: the component registry, the role vocabulary, the service wiring, the execution kind, and a long tail of duplicated literals.

## 1. The component registry is Python, not config

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| The full component table: name, kind, image, code dir, script, reads, fills, warmup, volumes for `coreferee`, `gliner-ner`, `gliner-relex`, `dygiepp`, `openie` | `src/kgp/registry.py:58-108` (`COMPONENTS`) | A new stack with a new component (say a second OpenIE service or a trained model) is a Python edit to the harness, not a new YAML file. The experiment file can only name components that already exist here (`src/kgp/experiments.py:114-118` rejects anything else) | A component/stack config file (e.g. `components.yaml` or per-stack `stacks/<name>/component.yaml`) declaring name, kind, image, code, script, reads, fills, warmup, volumes; registry loads it instead of hardcoding |
| Image tags `kgp/gliner:0.1.0`, `kgp/dygiepp:0.1.0`, `kgp/corenlp:4.6.0` | `src/kgp/registry.py:25-27` | Tag bumps touch harness code; the same tags are duplicated in `Makefile:16-18` and `docker-compose.yml:35` — three places must agree | One image/version table read by harness, Makefile and compose (or tags resolved from a single `images.env`/config) |
| Execution kind (job vs service) fixed per component | `src/kgp/registry.py:62-107` (`kind=JOB`/`kind=SERVICE` literals) | The same code cannot be tried as a job vs a service without a registry edit; the experiment file cannot override it | Part of the component config entry, overridable per experiment (`kind:` key) |
| Which roles a component may fill (`fills`) and which upstream roles it reads (`reads`) | `src/kgp/registry.py:39-46, 61-107` | Re-plumbing a pipeline (e.g. rel reading coref) is a registry edit; `s1`-style variants are limited to what `reads` already anticipates | Component config; `reads` may stay contract-level but `fills` belongs to the experiment |

## 2. Pipeline roles and stage order are harness constants

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| Role vocabulary `ROLE_ORDER = ("coref", "ner", "rel")` | `src/kgp/experiments.py:25` (used at `62-85`, `161-168`) | A trial with a fourth stage (linking, canonicalisation-as-stage, a second extraction pass) cannot be expressed in YAML; the run loop (`src/kgp/run.py:227-237`) iterates exactly these stages in exactly this order | Experiment YAML declares its own stage list/order (e.g. `stages: [...]`), harness runs whatever it names |
| Required roles `REQUIRED_ROLES = ("ner", "rel")` | `src/kgp/experiments.py:26, 164-166` | A trial without a rel stage (pure NER, or coref-only) fails validation | Derived from the experiment's own stage list |
| Fixed top-level keys `TOP_LEVEL_KEYS = ("experiment", "title", "schema", "coref", "ner", "rel", "cleanup")` | `src/kgp/experiments.py:27, 179-187` | New trial-level knobs (GPU, timeouts, corpus dirs, RDF base) are rejected as "keys the harness ignores" | Schema of the experiment file extended; unknown keys become config, not warnings |
| One-component-two-roles merge logic assumes the coref/ner/rel shape | `src/kgp/experiments.py:62-85` (`Experiment.stages`) | Multi-role components beyond this shape need code changes | Generic over the declared stage list |

## 3. Service wiring is hardcoded in the stage runner

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| `SERVICE_RUNNERS = {"openie": run_openie}` — the host-code entry point per service component | `src/kgp/stage.py:89` (dispatch at `422-426`) | Every service component needs a hand-written Python runner and a dict entry; a new service stack is a harness rewrite, while jobs are fully data-driven | Component config names its runner (module/function or command), loaded like job `script:` |
| `run_openie` instantiates `CoreNlpClient` directly | `src/kgp/stage.py:71-85` | The openie service is welded to CoreNLP; no alternate triple extractor can take the role | Runner resolved from config; client endpoint from config |
| Service command logged as `[spec.name, "POST", corenlp_base_url()]` for **every** service | `src/kgp/stage.py:438` | Reports misdescribe any non-CoreNLP service | Per-component command template in config |
| Service endpoints hardcoded to `http://localhost:<port>` | `src/kgp/services.py:33, 37` | A trial cannot point the harness at a remote/CoreNLP-cluster deployment | Endpoint (host:port) from config/env beyond the two fixed port vars |
| Mount layout `/input/sentences.json`, `/input/schema.json`, `/input/upstream`, `/output`, `/work`; container name `kgp-<component>-<paper>-<uuid>` | `src/kgp/stage.py:328-334, 314` | Contract-bound (contract §6), so acceptable — but noted so the composition model does not re-litigate it | Keep as contract constants |

## 4. Runner defaults and entry points outside config

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| `job_timeout=3600`, `request_timeout=300`, GPU/user defaults in `StageOptions` | `src/kgp/stage.py:59-68`; CLI flags `src/kgp/cli.py:111-133`; Makefile passes neither | Per-trial timeout budgets (big models, slow services) need flag plumbing on every command; experiment YAML cannot set them | `timeouts:` block in the experiment (or trial) YAML |
| Parse stage fixed to GROBID: `DEFAULT_CORPORA = ("corpus", "standin")`, `GrobidClient` wired in code | `src/kgp/parse.py:24, 50-80`; `src/kgp/cli.py:88-105, 157-158` | Parse is a pipeline stage that is *not* in the component system: it cannot be swapped (another parser) or re-corpora'd from the experiment file; `make parse` never passes `--corpus` | `parse:` as a component role in the experiment (`corpora:` list, component name) |
| Warm-up collects model ids only under the literal param key `"model"` | `src/kgp/warmup.py:134-154` (`spec.params.get("model")` at 147) | A component whose model parameter is named anything else warms nothing; offline runs then crash | Component config declares which params are model refs to warm |
| Warm-up fixture paths `contract/tests/fixtures/standin_00.sentences.json` / `schema_min.json` | `src/kgp/warmup.py:40-41` | Contract fixtures; fine, but any trial-specific warmup probe has no config hook | Acceptable as contract fixtures; per-trial warmup params via experiment file |
| Rule-table fallback `DEFAULT_RULES = "stacks/openie/relation_rules.csv"` | `src/kgp/rules.py:31`; consumed with `params.get("rules") or DEFAULT_RULES` at `src/kgp/openie.py:229` | Partially config-driven (the experiment can pass `rules:`); the fallback silently picks the s2 table for any stack that forgets it | Keep param, drop or error on the silent fallback |
| Graph namespace `RDF_BASE = "https://kgp.local/"` | `src/kgp/graph.py:59, 77` | Every trial publishes under one namespace; merging graphs from two trials collides | `rdf_base:` key in the experiment YAML |
| Sanity-question defaults: `ROLES` label map (schema-v1 names) and `PLAN_SUBJECT = "permutation entropy"` | `src/kgp/evaluation/sanity.py:92-101` (use at `499, 607`) | Labels are overridable (schema `sanity:` block, `--label`), but the plan subject is a bare constant tied to the pilot corpus; a new corpus's sanity report is keyed to the wrong subject | Subject and role defaults from the experiment/config, not module constants |

## 5. Evaluation side

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| `STACK_HEALTH_FILE = "experiments/stack_health.yaml"` (fixed path, special-cased out of experiment listing) | `src/kgp/evaluation/paths.py:39, 75`; required at `src/kgp/evaluation/cli.py:266-273`; missing-entry error at `src/kgp/evaluation/decision.py:346-356` | Every new experiment must gain a matching entry in that one file or `decide` refuses; the filename is not discoverable config | Stack-health path in a config header (or per-trial `health:` key); entry requirement derived, not name-matched |
| Default schema fallback `schema/scierc.json` when no experiment names one | `src/kgp/evaluation/paths.py:65-90` | A schema-free trial silently scores against SciERC | `--schema` required, or fallback declared in config |
| Gold layout `gold/<paper_id>.scope.txt`, `gold/<paper_id>.gold.csv`, `gold/sheets/`, `GRADING_SHEET = "out/grading/grading_sheet.xlsx"` | `src/kgp/evaluation/paths.py:40, 99-117` | Contract §10 layout; fine, but sheet path is a constant, not config | Acceptable; surface as config only if trials need parallel gold sets |
| Experiment-name regex hardcodes the `s1`-style shape in messages and validation | `src/kgp/paths.py:16`; `src/kgp/evaluation/paths.py:37` | Cosmetic, but the name shape is duplicated in two modules | One shared constant |

## 6. Duplicated literals across entry points (drift risk)

| Literal | Places it must agree |
|---|---|
| Image tags `kgp/corenlp:4.6.0`, `kgp/gliner:0.1.0`, `kgp/dygiepp:0.1.0` | `src/kgp/registry.py:25-27`, `Makefile:16-18`, `docker-compose.yml:35` |
| Service ports 8070/9000 | `src/kgp/services.py:24-25`, `services/check_services.py:215, 223`, `docker-compose.yml:17, 39`, `.env.example` |
| OpenIE annotator string `tokenize,ssplit,pos,lemma,depparse,natlog,openie` | `src/kgp/services.py:27`, `services/check_services.py:31` |
| Experiment set `s1,s2,s3` | `Makefile:5` (`EXPS ?=`), `scripts/smoke.sh:14` (`EXPS="${EXPS:-s1 s2 s3}"`) |
| Output file names `assertions.parquet` etc. | `src/kgp/tables.py:25-30` and hardcoded again in `scripts/smoke.sh:67` |

## 7. Makefile and shell harness

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| One make target per pipeline stage (`parse`, `run`, `graph`, `stats`, `score`, `grading`, `sanity`, `decide`, `warmup`, `smoke`) with fixed argument shapes | `Makefile:44-95` | A trial adding a stage or reordering them needs new targets; `make run EXP=...` hides all flags (no timeout/GPU/corpus passthrough) | Thin generic targets (`make exp EXP=... CFG=...`) driven by the experiment file |
| Smoke test gates the whole run on `s1` specifically | `scripts/smoke.sh:58` | Add s4 and the exit-code semantics silently ignore it as the "must-pass" stack | Gate stack named in config/env with a default |
| Smoke hardcodes `out/smoke` logs, parquet names, `out/<exp>/<file>` checks | `scripts/smoke.sh:15-16, 67-74` | New stored forms are invisible to the smoke report | Read the file list from the experiment/config |
| `services/check_services.py` probes with a specific standin PDF (`standin/2312.00964v3.pdf`), fixed CoreNLP test sentences, expected triple contents | `services/check_services.py:29, 32-36, 165-175` | A new corpus without that standin fails the service check before any trial runs | Probe inputs from a fixtures config; keep defaults |

## 8. Stack-internal defaults (job code; params do override)

| Hardcoded thing | Where | Why it blocks a new trial | Config it should read |
|---|---|---|---|
| GLiNER default models `gliner-community/gliner_medium-v2.5`, `knowledgator/gliner-relex-large-v1.0`, batch size 8, pinned HF cache hashes | `stacks/gliner/common.py:22-31`; wired as argparse defaults in `stacks/gliner/ner.py:50-61`, `stacks/gliner/rel.py:243-260` | Overridable via experiment `params:` (s1/s2 do exactly that), so this is the *correct* pattern; only the pinned hash table needs a bump per model | Fine as defaults; document that experiments override via params |
| DyGIE++ `DEFAULT_DATASET = "scierc"`, `DEFAULT_MODEL` (`/opt/models/scierc.tar.gz`, env `DYGIEPP_MODEL`), SciBERT dir, `MIN_TOKENS`, `DEFAULT_MAX_TOKENS = 500` | `stacks/dygiepp/extract.py:41-53`; CLI flags exist (`--model`, `--scibert`, `--label-map`, `--dataset`, `--max-tokens`, `387-410`) | A different DyGIE++ checkpoint *is* reachable from the experiment file via params — good — but nothing in `experiments/s3.yaml` does so, and the label map is scierc-specific | Pass `model`/`dataset`/`label_map` explicitly in s3 params; treat label map as stack config data |
| SciERC label map `stacks/dygiepp/label_map.json` (model label → schema label, near-identity) | `stacks/dygiepp/label_map.json` (default at `extract.py:42`) | A new schema means authoring a new map file and pointing `--label-map` at it via params; the schema file itself is already config (`experiments/s3.yaml:4`) | Stack data file + explicit param (as designed); note it in trial docs |
| GROBID deployment: image `grobid/grobid:0.9.1-crf`, container names `kgpilot-grobid`/`kgpilot-corenlp`, `JAVA_OPTS: -Xmx8g`, healthchecks | `docker-compose.yml:13-14, 21, 27-31, 35-36` | Version bumps of GROBID or heap changes are compose-file edits invisible to the harness; the harness cannot verify it is talking to the version the trial planned | Service versions/heap in the same config the harness reads; harness records the version it saw (parse does, `src/kgp/parse.py:78-79`) |

## Verdict

The experiment YAML already carries schema, role→component choice, params and aliases — the PLAN's promise holds *within* the five registered components and the three-role pipeline. It breaks at four walls, in order of severity:

1. `src/kgp/registry.py:58-108` — the component table (incl. kind and images) is Python; a new component cannot be trialed without a harness edit. This is the single biggest "wholesale rewrite" driver.
2. `src/kgp/experiments.py:25-27` — role vocabulary and stage order are constants; no stage list in YAML (`run.py` runs exactly `coref, ner, rel`).
3. `src/kgp/stage.py:89` + `src/kgp/services.py` — service components are wired to hand-written Python runners and localhost CoreNLP; jobs are data-driven, services are not.
4. The duplicate-literal set in section 6 (image tags, ports, annotators, experiment lists, filenames) — no single rewrite, but every trial re-syncs several files by hand.
