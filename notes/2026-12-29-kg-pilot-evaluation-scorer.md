# kg-pilot's scorer: what evaluation needs

Ticket: "Inventory kg-pilot's scorer: what evaluation needs" (apnea/kg-forge, wayfinder:research). Date: 2026-12-29. Source tree read read-only at `~/src/kg-pilot` (nothing modified). All `file:line` references are relative to the kg-pilot root unless prefixed. Package under inventory: `src/kgp/evaluation/` (13 modules), entered through `kgp-eval` (`eval_cli.py:1-27`, dispatcher `evaluation/cli.py:7-15`), with the harness-side table definitions in `src/kgp/tables.py`.

The package was written before any result existed, so the yardstick could not be tuned to a result afterwards (`evaluation/__init__.py:1-3`; the plan's step A7, `docs/PLAN.md:85-89`). Commands: `scope`, `gold-import`, `score`, `stats`, `sanity`, `grading`, `decide` (`evaluation/cli.py:7-15`). The plan's own intent: "Gold matcher (strict and lenient, entity and relation), Wilson intervals, per-type breakdown; graph statistics; the three sanity queries; the grading-sheet builder; the pre-registered decision rule as code" (`docs/PLAN.md:85-89`), and "How a winner is picked (fixed in advance)" (`docs/PLAN.md:201-211`).

## 1. Inputs

Prediction files the scorer reads:

- `out/<exp>/assertions.parquet` — the scorer's primary input for matching: every row of one experiment (`evaluation/paths.py:32-37`; required at `evaluation/score.py:300`, read at `evaluation/score.py:177`). Columns are the contract's row keys by exact name: `record_type, paper_id, sent_id, subject, subject_type, subject_resolved, predicate, object, object_type, object_resolved` (`evaluation/tables.py:13-21`). Only `entity` and `relation` rows are scored; `coref` rows are ignored (`evaluation/score.py:63, 181-183`).
- `out/<exp>/triples.parquet` — distinct canonical relations: read by `stats` (`evaluation/graph_stats.py:4-5`), by `grading` to build the sheet (`evaluation/grading.py:20-22` and the `frames_from_triples` fallback, `evaluation/score.py:242-257`), and by `sanity`'s pandas side (`evaluation/sanity.py:3-6`).
- `out/<exp>/entities.parquet` — distinct canonical entities: read by `stats` only (`evaluation/graph_stats.py:4-5`). `score` does not read it.
- `out/<exp>/graph.ttl` — the RDF export, read by `sanity` (`evaluation/sanity.py:3-6`).
- `out/<exp>/run_report.json` — read by `decide` for the gate and cost (`evaluation/decision.py:55-60, 257+`).
- The parquet schemas and column names have one home in `src/kgp/tables.py` (`ASSERTIONS/SENTENCE/ENTITY/TRIPLE_SCHEMA`, `tables.py:45-93`; file-name constants `tables.py:31-37`). The evaluation-side reader resolves columns through lists of candidate names because the graph harness was built in parallel (`evaluation/tables.py:1-45`).

Gold files expected (`evaluation/paths.py:20-23, 96-110`):

- `gold/<paper_id>.scope.txt` — one `sent_id` per line: the sentences the human was asked to mark. Without it, the scope falls back to `kgp_contract.scope_ids(doc)` (`evaluation/paths.py:260-268`).
- `gold/<paper_id>.gold.csv` — the hand marking, without sentence text. Columns: `paper_id, sent_id, subject, subject_type, relation, object, object_type, note` (`evaluation/gold.py:79-88`). One row is one relation; an entity with no relation gets its own row with `relation` and `object` empty. Papers to score are discovered by globbing `gold/*.gold.csv` (`evaluation/paths.py:106-110`); with none, `score` refuses (`evaluation/score.py:301-307`).
- `gold/sheets/<paper_id>.xlsx` (+ `.csv` twin) — the working marking sheet, gitignored (`gold/sheets/` in `.gitignore`; `evaluation/paths.py:23`). Produced by `kgp-eval scope`, checked and converted to gold by `kgp-eval gold-import` (`evaluation/gold.py:3-47`). Import validates every row: subject must be an exact substring of its sentence, types and relations must be schema labels, `phrase=referent` cells must be well-formed references (`evaluation/gold.py:21-46, 242-271`).
- The experiment file `experiments/<exp>.yaml` names the schema and, through `cleanup.aliases`, the alias table the scorer reduces both sides with (`evaluation/paths.py:134-152`; loaded at `evaluation/score.py:298-299`).
- Sentence text comes from `text/<paper_id>.sentences.json` — the scorer locates gold texts in their sentences and needs the parsed paper (`evaluation/paths.py:93-95, 225-243`).

Where kg-pilot's gold lives: `~/src/kg-pilot/gold/`, in git (verified on disk, 2026-12-29). Three hand-marked papers, none of them the stand-ins:

| Paper | gold.csv rows (incl. header) | scope.txt sentences |
|---|---|---|
| `bandt2019-order-patterns-change-points` | 334 | 495 |
| `ozturk2025-esg-direction-entropy-features` | 536 | 451 |
| `yan2026-entropy-etf-volatility` | 729 | 448 |

The plan's design: 10 papers, 2 hand-marked gold, 1 dev for tuning, 7 test-only (`docs/PLAN.md:43`); revised so the sheets are LLM-drafted and author-corrected, with that provenance recorded in the write-up (`docs/PLAN.md:25, 111-115`). Which papers became gold was settled by most in-scope prose unless named otherwise (`docs/PLAN.md:123-124`).

Gold for the two stand-in papers: none, anywhere. `2312.00964v3` and `2612.14744v1` exist in kg-pilot only as `standin/<id>.pdf` and `text/<id>.{sentences.json,tei.xml}` (verified with `find`, 2026-12-29; the plan says the stand-ins are for smoke tests, "No scoring at this point", `docs/PLAN.md:91-96`). In kg-forge the same two papers are in `corpus/standin/{papers,sentences}/`, and there is no `gold/` directory in the forge at all. The forge contract already documents the gold shapes as §10 of `contract/README.md:303-319` (`gold/<doc_id>.scope.txt`, `gold/<doc_id>.gold.csv`, `gold/sheets/<doc_id>.xlsx`, columns with `paper_id` renamed to `doc_id`) — the format arrived with the contract; the files did not.

## 2. Gold matching

Fixed before any result existed (`evaluation/matching.py:1-18`), inside one sentence at a time:

- Both sides are reduced the same way: a mention's identity is `AliasTable.key(text)`, the contract's normalize-plus-alias reduction (`evaluation/matching.py:5-6, 109-129`); the experiment's alias table is loaded from the experiment file (`evaluation/score.py:298`).
- Entity strict: same key and same type (`evaluation/matching.py:7, 166-171`).
- Entity lenient: same key, or token Jaccard of at least 0.5 between the two mention texts (`kgp_contract.token_jaccard`); the type is ignored (`evaluation/matching.py:8-9, 42-43, 172`).
- Relation strict: strict subject, strict object, equal predicate (`evaluation/matching.py:10, 175-186`).
- Relation lenient: lenient subject and object, any predicate (`evaluation/matching.py:11`). A system relation with no mapped predicate (`predicate == ""`) can match leniently, never strictly (`evaluation/score.py:24, 205-206, 375-379`).
- One-to-one matching within the sentence: candidate pairs sorted by token overlap, highest first; a pair is skipped when either side is taken; ties go to the earlier gold mention, then the earlier system mention. A relation pair's overlap is the mean of its endpoints' overlaps (`evaluation/matching.py:14-18, 189-218`).
- Duplicates of the same strict identity within a sentence collapse to one, both sides (`evaluation/matching.py:12-13, 146-163`); the gold marks an entity once, a tagger may emit it twice.
- Gold references: a cell `phrase=referent` (rule 3 of the marking guide — "it", "this method") matches on its referent and is never located in the sentence (`evaluation/matching.py:22-31, 95-106, 132-143`).
- Gold texts are located in their sentence: a unique occurrence is used; several take the first and are listed in `out/<exp>/gold_ambiguities.txt`; a text in no occurrence still counts as gold, so recall is not flattered (`evaluation/score.py:11-15, 155-168, 475-491`).
- System mentions are the graph mention — `kgp_contract.graph_subject`/`graph_object`, the coreference-resolved text when present, else the surface (`evaluation/score.py:19-24, 191-204`).
- Scope discipline: only scope sentences of papers with a gold file are scored; a system row outside the scope counts for nothing in either direction — neither match nor false positive (`evaluation/score.py:5-9, 186-188`).

## 3. Metrics and outputs

Computed (`evaluation/metrics.py`, `evaluation/score.py`):

- Precision `TP/(TP+FP)`, recall `TP/(TP+FN)`, F1 their harmonic mean; an undefined ratio is `None`, never 0 (`evaluation/metrics.py:5-7, 61-66`).
- Every ratio carries a 95% Wilson score interval, z = 1.959963984540054 (`evaluation/metrics.py:7-9, 21-35`). The interval is exact for precision and recall; for F1 it applies Wilson to TP out of `TP + (FP+FN)/2` — an approximation chosen because the decision rule compares stacks on these intervals (`evaluation/metrics.py:10-13`).
- Overall: entity and relation, strict and lenient — four P/R/F1 blocks with counts (`evaluation/score.py:402-405`).
- Per label: per gold entity type and per gold relation, gold count, matched strict/lenient, recall strict/lenient with intervals; unmatched system mentions counted by their own label so per-label precision is readable without guessing (`evaluation/score.py:31-34, 451-472`).
- Label accuracy: among lenient relation matches, the share whose system predicate equals the gold relation, overall and per relation label (`evaluation/score.py:28-29, 341-349, 406-410`).
- Graded precision (human verdicts, shown but never ranked on): accepted over accepted plus rejected over the graded mapped rows attributed to the experiment, with sample and frame sizes; raw edges graded too but kept apart as raw-edge precision; unsure and unreadable counted and left out; fewer than 30 graded mapped rows is "too small to compare" (`evaluation/score.py:36-43, 214-239, 260-290`; `evaluation/decision.py:15-18, 474-486`).
- Also computed by sibling commands, not by `score`: graph statistics (counts, type histograms, components, top degrees, duplicate rate before/after aliasing, unconnected entities, schema-break share — `evaluation/graph_stats.py:3-29`) and the three sanity questions answered twice, SPARQL on `graph.ttl` and pandas on `triples.parquet`, which must agree (`evaluation/sanity.py:1-17`).

Outputs of `score`: `out/<exp>/scores.json`, `out/<exp>/scores.md`, `out/<exp>/gold_ambiguities.txt` (`evaluation/score.py:643-651`).

Grading sheet (`evaluation/grading.py`): the plan promised one sheet of every distinct fact; the real run made that impossible (3,957 distinct facts on two papers), so a seeded sample is taken, with its rule fixed in the package (`evaluation/grading.py:16-27`): per experiment, up to 80 mapped facts (distinct triples whose edge label is a schema label) and up to 30 raw edges (defaults `DEFAULT_MAPPED_PER_STACK = 80`, `DEFAULT_RAW_PER_STACK = 30`, `DEFAULT_SEED = 20261224`, `evaluation/grading.py:56-58`); the draws are united, a fact two stacks both drew is one row attributed to both; the draw is seeded with seed + stack + kind over the frame in sorted order, so the same seed reproduces the sheet and one stack's sample does not depend on the others (`evaluation/grading.py:27-45`). Files under `out/grading/`: `grading_sheet.xlsx` (columns `id, subject, predicate, object, sentence, paper_id, stacks, kind, verdict, note`; verdict drop-down accept/reject/unsure; everything but verdict and note locked), `.csv` twin, `grading_sheet.sample.json` (seed and per-stack sizes), `grading_sheet.md` (`evaluation/grading.py:33-43, 60-71`). A fact's `id` is a hash of its three parts, so it survives a rebuilt sheet; an unmapped row (no edge label at all) is left out and counted (`evaluation/grading.py:43-47`).

Pre-registered decision rule (`evaluation/decision.py:1-33`; plan source `docs/PLAN.md:201-211`):

1. Gate: the experiment ran end to end — no failed stage in its run report for any paper. The report's shape is read, not assumed (a record is the innermost dictionary with a `seconds` or failure key; keys matched ignoring case, underscores and hyphens; a top-level `paper_ids` bounds the check so warm-up records on fixtures neither fail the gate nor add seconds) (`evaluation/decision.py:5-6, 35-60, 257+`).
2. Primary metric: strict relation F1 on the gold papers with its 95% interval from `scores.json` (`evaluation/decision.py:7-8`).
3. Two experiments are separable when one interval's lower bound is strictly above the other's upper bound; touching is not separable. If the best gated experiment is separable from every other it wins; otherwise "no detectable difference" and the pick falls to cost — setup minutes from `experiments/stack_health.yaml` plus run minutes from the run report's leaf records — then to health rank (worst component's rank). Known setup beats unknown; a tie on cost goes to lower health rank, then higher F1, then alphabetical (`evaluation/decision.py:10-21, 24-32, 399-462`).
4. The runner-up and its tradeoff are always recorded (`evaluation/decision.py:33, 488-521`). Graded precision takes no part in the pick (`evaluation/decision.py:15-18`). Output: `out/decision.md` (`evaluation/decision.py:669-672`).

## 4. Mapping onto the forge's stored forms

Forge shapes read for this: `contract/README.md` §9 (`contract/README.md:256-301`) and the real files `out/gliner-ref/{assertions,entities,triples}.jsonl` (1130 entities, 1021 triples, inspected 2026-12-29).

| kg-pilot piece | Reads/writes | Forge counterpart | Verdict |
|---|---|---|---|
| Assertion row reader (`evaluation/tables.py:13-21`, parquet) | `out/<exp>/assertions.parquet`, exact contract row keys | `out/<trial>/assertions.jsonl` — same row keys, `paper_id` renamed `doc_id`, plus `stack` (§9, verified in `out/gliner-ref/assertions.jsonl`) | Ports with a format change (parquet → jsonl) and the doc_id rename; the forge has one fixed shape, so the candidate-column-name fuzzing of `evaluation/tables.py:22-45` can shrink to the fixed columns |
| Per-sentence matching inputs | `record_type`, `sent_id`, per-row `subject_type`, resolved-else-surface mention (`evaluation/score.py:181-204`) | Same fields exist per row in `assertions.jsonl` | Ports — but only if the forge scorer scores from `assertions.jsonl` (see decision 1 below) |
| Graph tables for grading frames and stats | `triples.parquet`, `entities.parquet` (`evaluation/score.py:248-257`, `evaluation/graph_stats.py:4-5`) | `out/<trial>/triples.jsonl` — same content: subject key/type/display, predicate (schema label or `raw/<slug>`), object, `raw_predicates`, sent_ids, components, first sentence text, mean score (§9) | Ports cleanly; `entities.jsonl` adds `display`/`surfaces` but has no sentence provenance |
| Graph mention reduction | `graph_subject`/`graph_object` + alias table loaded by the scorer (`evaluation/score.py:191-204, 298`) | Cleanup stage already resolves aliases into the rows `forge graph` reads; `forge graph` never loads the alias table (§9: "The command never loads the alias table") | Needs a forge decision (decision 2) |
| `raw/` predicate convention | harness writes unmapped relations as `raw/<phrase>` (`evaluation/grading.py:36-39`) | Same convention in `triples.jsonl` edge labels (§9) | Ports |
| Gold file formats | `gold/<paper_id>.{scope.txt,gold.csv}`, sheets (`evaluation/gold.py:79-88`) | Already the forge contract §10 with `doc_id` (`contract/README.md:303-319`) | Format ports; files and marking workflow do not exist yet |
| Matching rules, Wilson, P/R/F1 | pure functions over `kgp_contract` (`evaluation/matching.py`, `evaluation/metrics.py`) | `forge_contract` 2.0.0 carries the same functions under the renames (ADR-0002) | Ports cleanly |
| Grading sheet + seeded sampling | `out/grading/` (`evaluation/grading.py`) | No counterpart yet; facts would come from `triples.jsonl`, sentences from `corpus/<name>/sentences/` | Ports with path changes |
| Decision rule | `run_report.json` + `scores.json` + `experiments/stack_health.yaml` (`evaluation/decision.py`) | `out/<trial>/run_report.json` (same flat records shape `decide` already anticipates, `evaluation/decision.py:53-60`) and `trials/index.json` keyed by `trial_hash` (§9) | Rule ports; the health/cost input has no forge counterpart — no `stack_health.yaml` analogue exists in the forge (checked `components/`, `trials/`, 2026-12-29) |
| Where metrics land | `out/<exp>/scores.json` | §9: "Metrics a scorer computes join later as new keys" of the committed `summary.json` schema | Needs a forge decision (decision 5) |

### What ports cleanly

- The matching rules, the Wilson interval machinery and the P/R/F1 definitions: pure, contract-backed, no harness coupling.
- The gold file formats: already §10 of the forge contract, rename applied.
- The grading sheet design: seeded per-stack sampling, verdict vocabulary, sample provenance file.
- The decision rule's structure, including the shape-agnostic run-report reader.
- The scope rule (scope sentences only; out-of-scope rows count for nothing).

### What needs a forge decision

1. **What side is scored.** kg-pilot matches per sentence, from assertion rows (`evaluation/score.py:317-324`). The forge's headline artifacts `entities.jsonl`/`triples.jsonl` are corpus-level: entities carry no sentence ids, so the per-sentence one-to-one match cannot be run from them; triples carry `sent_ids` but their types are majority votes, not per-mention types. Either the forge scorer reads `assertions.jsonl` (kg-pilot's way, per-sentence, per-row types) or the forge registers a corpus-level matching rule (distinct triple against distinct triple) — a different, looser metric that kg-pilot never computed.
2. **Alias handling.** kg-pilot's scorer loads the experiment's alias table and reduces both gold and system sides with it (`evaluation/score.py:298`; `evaluation/matching.py:5-6`). In the forge, alias resolution happens in the cleanup stage before rows are stored, and the graph command deliberately never loads the alias table (§9). Scoring alias-resolved rows means the scorer needs no alias input but inherits whatever the trial's cleanup did — per-trial scoring semantics to accept or reject.
3. **Which commands are in scope.** `score` needs gold that does not exist; `grading` and `decide` compare trials; `stats` and `sanity` are graph diagnostics. The reference trial is one trial, so `decide` (and its missing `stack_health.yaml` counterpart) may be out of scope for now — but the ticket blocking on this one ("the forge's evaluation shape") must say which commands a trial gets.
4. **Output home.** `scores.json` per trial in `out/`, new keys in the committed `summary.json` (§9's stated path), or both; the map's decision on the graph command records "parquet waits for the evaluation port" — i.e. whether the scorer reintroduces parquet at all is deliberately open until this port.
5. **Constants.** Jaccard 0.5, sample sizes 80/30, seed 20261224, MIN_GRADED_ROWS 30 were fixed pre-result in kg-pilot; the forge should adopt them unchanged with a provenance note or re-register its own before any result exists.

### What is missing

- **Any gold for the stand-in papers.** No scope file, no sheet, no gold.csv exists for `2312.00964v3` or `2612.14744v1` in kg-pilot or the forge (verified 2026-12-29). Scoring the reference trial requires the whole marking workflow first: build scope + sheets from the two papers' sentences files, human marking, import with validation. The forge has no `scope`/`gold-import` equivalent.
- **The marking guide.** The gold conventions the scorer depends on (exact-substring subjects, `phrase=referent` references, schema-typed cells, entity rows for relation-less entities) live in a marking guide that the forge deliberately left behind (map, decision on "Bring over trial assets: stand-in corpus, schema, aliases"). Rebuilding gold for the stand-ins needs those rules written down again.
- **Gold data itself** — no `gold/` directory exists in kg-forge; §10 of the contract describes the shapes only.
- **A health/cost catalog** for the forge (the `experiments/stack_health.yaml` input of `decide`), if the decision rule is ported.
- **A dev/test paper split** for the stand-ins: kg-pilot tuned on one dev paper (`docs/PLAN.md:131-133`); with only two stand-in papers, any tuning-then-scoring split is impossible — both would be gold, or the forge accepts tuning on its own scoring set and says so.
