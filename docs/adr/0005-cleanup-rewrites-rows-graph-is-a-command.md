# Cleanup rewrites rows; the graph is a corpus-level command

kg-pilot cleaned its rows up (alias canonicalization) and built its graph in harness code over the run's aggregate. The forge's stages execute per document, and the contract constrains stage output to assertion rows — so canonical entities and triples, which are corpus-level aggregates (cross-document majority votes, distinct triples sorted by support), can never be stage output. Alias canonicalization, though, is per-mention and fits a stage. We decided: cleanup is an ordinary catalog component of kind `host` that re-emits the rows of the stages it reads with the alias table's canonical form in `subject_resolved`/`object_resolved` ("" when the mention is unlisted; surfaces untouched, so the substring rule holds). A generic stage key `replaces: [stage, ...]` makes a later stage supersede the earlier stages it names, so the aggregate holds no duplicates and the runner never special-cases cleanup. The graph is not a stage at all: `forge graph <trial>` is the runner's corpus-level command, reading `out/<trial>/assertions.jsonl` plus the corpus's sentences files. It never sees the alias table — identity is `normalize(graph_subject(row))`, the contract's own normalize over resolved-else-surface; display is the most frequent form; entity types are majority votes; generic mentions (pronouns, single characters, bare numbers) never become entities; triples are distinct (subject, edge, object) with full provenance (raw predicates, doc and sentence ids, components, first sentence text, mean score). It writes `entities.jsonl`, `triples.jsonl`, `graph.graphml` and `graph.ttl` into `out/<trial>/`; the JSONL tables are the forge's own artifacts, GraphML and Turtle port kg-pilot's shapes (reified per-sentence statements), and the Turtle base is the trial's `rdf_namespace` setting, defaulting to `https://kgforge.local/<trial>/`.

## Considered Options

- Cleanup emitting a new `record_type`: rejected — canonicalization is not a new record kind, and changing the contract for what is a config concern inverts the layering.
- The graph command loading the alias table itself (kg-pilot's way): rejected — alias policy would live in the harness again; every cleanup variant would be a harness edit.
- A per-document graph stage emitting row-shaped aggregates: rejected — cross-document aggregates cannot form per document without a merge, which is the corpus command by another name.
- Cleanup emitting only changed rows without `replaces`: rejected — originals and re-emissions would both reach the aggregate and normalize to different entities ("PermEn" beside "permutation entropy").
- The graph as a stage and a command ("both"): rejected — two paths to the same artifacts invites drift; the command alone is one path.
- Parquet for the tables now: rejected — the forge's stack is git plus jq; parquet joins with the evaluation port that needs it.
- `rdf_namespace` required for Turtle: rejected — a default keeps zero-config trials working; kg-pilot hardcoded a base, the forge makes it configurable.

## Consequences

- `merged_rows` drops the outputs of stages named by a later stage's `replaces`; `summary.json`'s `rows_by_stage` counts only rows surviving into the aggregate, while the run report keeps each stage's true emitted count.
- Files named by stage params (the alias CSV) hash into the stage cache key, so editing the CSV invalidates cached rows without touching `trial.yaml`.
- A trial without `replaces` runs byte-identically to today; the key is opt-in per stage.
- The reference trial gains the canonicalize stage (last, `replaces: [resolve, ner, rel]`) and re-runs; its trial hash changes.
- `contract/README.md` section 9 stops calling graph and RDF export shapes open and documents the four files.
- The evaluation port's inputs are the trial's `entities.jsonl` and `triples.jsonl`.
