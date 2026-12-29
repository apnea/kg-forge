# The contract

Everything in this forge passes through two file shapes. Every component
reads the first (`sentences.json`) and writes the second (`assertions.jsonl`).
`forge_contract` in this directory is the reference implementation: stdlib only,
Python 3.8+. Use it. Do not re-implement it.

Extracted from kg-pilot's contract (v1.2.0) per its extraction ticket, with
`paper_id` renamed to `doc_id` and the package renamed to `forge-contract`;
the file format takes 2.0.0 (ADR-0002 in the forge repo). Sections 5, 6, 8
and 9 describe the forge's runner: ported from kg-pilot's harness, meeting
the composition model of ADR-0001 (stages in trials, no roles, one
invocation convention — see ADR-0004).

Version is in `VERSION`. Adding an optional field or a record type is a minor
bump. Changing or removing a field is a major bump. Nothing downstream is
edited to match a component: a component that cannot meet the contract is
fixed or dropped.

## 1. `sentences.json`: one parsed document

```json
{
 "doc_id": "2312.00964v3",
 "title": "Permutation Entropy for Signal Analysis",
 "source_file": "2312.00964v3.pdf",
 "parser": {"name": "grobid", "version": "0.9.1+sentences"},
 "meta": {},
 "sections": [{"section_id": "ABS", "name": "Abstract", "number": null}],
 "sentences": [
  {"sent_id": "2312.00964v3-S0001", "section_id": "ABS", "kind": "title",
   "text": "Permutation Entropy for Signal Analysis"}
 ]
}
```

| Field | Rule |
|---|---|
| `doc_id` | `slugify()` of the PDF file stem. `[a-z0-9_.-]`, at most 64 characters |
| `title`, `source_file` | Strings. `source_file` is the file name, not a path |
| `parser` | `name` and `version` of what made this file |
| `meta` | Free object: doi, arXiv id, year, authors |
| `sections` | `section_id` unique in the document; `name`; `number` or `null` |
| `sentences` | In reading order |

Each sentence has four fields:

| Field | Rule |
|---|---|
| `sent_id` | `<doc_id>-S<at least four digits>`, numbers increase down the file. Assigned by the parser, one per sentence, counting from 1 |
| `section_id` | A section of this document, or `null` |
| `kind` | One of the kinds below |
| `text` | The sentence on one line. Line breaks are folded to spaces. No other change |

| `kind` | Used for |
|---|---|
| `title` | The document's title. One sentence per document |
| `abstract` | Sentences of the abstract |
| `prose` | Body paragraphs |
| `heading` | Section headings |
| `caption` | Table and figure captions |
| `reference` | Bibliography entries |
| `other` | Anything else with text |

**In scope** means the sentences extraction and annotation work on: `kind` is
`abstract` or `prose`, and the section name does not match the excluded
sections below (case-insensitive). `forge_contract.scope_ids(doc)` computes
this, so the runner, the sheet builder and the scorer share one rule. A parser
may also reject a sentence as unusable by leaving it out, for example a line
that is only a number.

Excluded sections: related work, prior work, literature review, conclusion,
acknowledgements, appendix, supplementary material, data availability,
author contributions, conflicts of interest, funding, references. A section
named "background" is **not** excluded: in this field it holds definitions.

### Parse rules (GROBID TEI to this file)

- `<titleStmt><title>` gives the `title` sentence.
- `<abstract>` gives `abstract` sentences. Body `<p>` gives `prose`.
  `<head>` gives `heading`. Captions of `<figure>` and `<table>` give
  `caption`. `<listBibl>` entries give `reference`. Anything else with text
  gives `other`.
- Citation calls (`<ref type="bibr">`, like `[12]`) are removed.
- `<formula>` content is removed. A sentence left with fewer than four words
  is dropped. `<footnote>` is dropped.
- Sentence boundaries come from GROBID's own segmentation when the service
  returns them. Otherwise the adapter splits, and says so in `parser.version`.

## 2. `assertions.jsonl`: what a component writes

One JSON object per line. Every row has exactly these keys, in this order.

| Key | Type | Meaning |
|---|---|---|
| `record_type` | string | `entity`, `relation` or `coref` |
| `stack` | string | Trial name. The runner fills it. A component writes `""` |
| `component` | string | Name of the component that made the row |
| `doc_id`, `sent_id` | string | Where the row comes from |
| `subject` | string | Surface text of the subject mention |
| `subject_type` | string | Schema entity label, or `""` when untyped |
| `subject_start`, `subject_end` | int or null | Character offsets of `subject` in its sentence, end exclusive |
| `subject_resolved` | string | What a coreference step resolved the subject to, or `""` |
| `predicate` | string | Schema relation label, or `""` when the component could not map its own label |
| `raw_predicate` | string | The component's own relation output, never empty on a `relation` row |
| `object` | string | Surface text of the object mention |
| `object_type` | string | Schema entity label, or `""` |
| `object_start`, `object_end` | int or null | Character offsets of `object` |
| `object_resolved` | string | Resolved object, or `""` |
| `object_sent_id` | string | The sentence `object` sits in. Equals `sent_id` except on `coref` rows |
| `score` | number or null | Confidence from 0 to 1 |

Three kinds of row:

- `entity`: one entity mention. `subject` and `subject_type` carry it.
- `relation`: one claim. The graph uses `graph_subject(row)` and
  `graph_object(row)`: the resolved mention when present, else the surface.
- `coref`: one link. `subject` is the mention, `object` the antecedent, which
  may sit in another sentence. Predicate fields and `score` are empty.

Rules the validator enforces:

- Surface text is an exact substring of its sentence. A component that
  tokenises must map back to character offsets; it may not emit its own
  token strings as mentions.
- Offsets are optional. When present they are checked against the sentence.
- Labels come from the schema file. A label that is not in the schema is an
  error. `""` is always allowed.
- `stack` must be filled on rows the runner stores.

`contract/tests/fixtures/standin_00.assertions.jsonl` is a valid example of
all three kinds.

## 3. `schema.json`: the labels

```json
{
 "schema_id": "v1",
 "entities": {"Method": "A named technique, algorithm or model."},
 "relations": {
  "used-for": {"description": "A method is applied to a task.",
               "subject": ["Method"], "object": ["Task"]}
 }
}
```

Entity labels are PascalCase. Relation labels are lower-case with hyphens.
`subject` and `object` lists say which entity types a relation expects. The
harness reports rows that break them. It does not drop them. An empty list
means any type.

## 4. `aliases.csv`: spelling variants

Two columns with the header `alias,canonical`. Matching uses `normalize()`:
NFKC, case fold, non-alphanumerics to one space. `AliasTable.key(mention)`
gives the identity of a mention and follows chains. Cleanup and scoring both
use it, so a gold entity and a system entity are reduced the same way.

## 5. Trial file: `trials/<name>/trial.yaml`

A trial names its corpus and schema, and lists its **stages** in execution
order (ADR-0001). One stage names a **component** (discovered from
`components/<name>/`), the parameters passed to it — on top of the
component's own defaults — and, when it differs from the component's
default, another execution kind or the service template it talks to.

```yaml
trial: gliner-ref
title: "GLiNER stack: coreferee + GLiNER NER + gliner-relex"
corpus: standin
schema: schema/scierc.json
settings:
  gpus: true
stages:
  - stage: resolve
    component: coreferee
  - stage: ner
    component: gliner-ner
    params: {model: "gliner-community/gliner_medium-v2.5", threshold: 0.5}
  - stage: rel
    component: gliner-relex
    reads: [resolve]   # omitted would mean: the previous stage only
```

- `corpus` names `corpus/<name>/`; a new corpus is a new directory, config
  only.
- `reads:` names **earlier stages** of the same trial. Omitted means "the
  previous stage only". A stage's component receives, per record type it
  `consumes`, one `<record_type>.assertions.jsonl` built from the outputs of
  the stages it reads — empty when none produced the type.
- `kind:` overrides the component's default (`job`, `service` or `host`)
  when the component's declaration supports it. `service:` names a template
  from `services/`.
- `settings:` (all optional): `gpus`, `job_timeout`, `request_timeout`,
  `endpoints` (service name → base URL, so a remote service works),
  `rdf_namespace`, `output`.

Paths are relative to the repository root. A new trial is a new directory.

## 6. Job containers

A job container handles one document per invocation. The runner mounts this
layout and the component reads nothing outside it:

| Path in container | Content | Mode |
|---|---|---|
| `/input/sentences.json` | One document | read-only |
| `/input/schema.json` | The labels | read-only |
| `/input/upstream/` | `<record_type>.assertions.jsonl` for each type the component `consumes` | read-only |
| `/output/` | Empty directory for the component's `assertions.jsonl` | write |
| `/work/` | The component's code from `components/<name>/code/` | read-only |

Command: `python /work/<script>.py --input /input/sentences.json --schema
/input/schema.json --upstream /input/upstream --output
/output/assertions.jsonl`, plus the trial's `params` as `--key value`.

A **service** or **host** stage runs the component's own script with the
same arguments in the forge's environment instead of a container. A service
stage first health-checks the service template it names and passes the
endpoint as `--endpoint <base url>`; a trial's `settings.endpoints`
overrides it. Exit code 0 means success. Exit code 2 means the rows broke
the contract (`forge_contract.cli.finish` does this). Any other code is a
crash. The runner records all three.

Images contain dependencies only. Code is mounted from
`components/<name>/code/`. Changing code never rebuilds an image. Changing
a dependency does.

This host runs SELinux enforcing. Every bind mount carries the `z` flag, or
the container sees an empty directory:
`-v "$PWD/components/gliner-ner/code:/work:ro,z"`.

## 7. Services

Long-lived containers a trial reaches over HTTP, started by the operator
(`forge services up <name>` from its template in `services/`), never by the
runner. The runner health-checks the services a trial names and fails with
a precise message when one is down. A template's `healthcheck.url` is the
probe and the source of the endpoint its clients get.

## 8. Cache rule

A stage's output is stored under `cache/<component>/<version>/<config-hash>/<input-hash>/`.
`version` is the image id plus a hash of the component's code; a service or
host stage also covers the forge's own modules, since it runs them.
`config-hash` covers the stage's parameters and the schema file, with the
files that parameters name. `input-hash` covers the input sentence file and
every upstream stage file the stage reads. Changing one stage recomputes
that stage and the stages after it whose inputs came out different.

The **trial hash** (ADR-0003) covers the resolved trial config, every
stage's version, every corpus file, the schema and the contract version —
one digest stamped on the run report, the cache metadata and the summary,
so a run is identified by its inputs.

## 9. Stored forms

| File | Content | In git |
|---|---|---|
| `corpus/<name>/sentences/<doc_id>.sentences.json` | Parsed document. Shared by every trial | no |
| `cache/<component>/<version>/<config-hash>/<input-hash>/assertions.jsonl` | One component's rows for one document, with `meta.json` beside it | no |
| `out/<trial>/assertions.jsonl` | All rows of one run, `stack` filled on every row | no |
| `out/<trial>/run_report.json` | Per stage and document: seconds, peak GPU memory, failures, the trial hash | no |
| `out/<trial>/entities.jsonl`, `out/<trial>/triples.jsonl`, `out/<trial>/graph.graphml`, `out/<trial>/graph.ttl` | The corpus-level graph files of a finished trial, written by `forge graph` | no |
| `trials/<name>/results/summary.json` | The committed fixed-key summary of the trial's latest run | yes |
| `trials/index.json` | Generated: one row per trial, join key `trial_hash` (`forge index`) | yes |

`summary.json` has exactly these keys, in this order: `trial`, `trial_hash`,
`title`, `corpus`, `schema`, `stages`, `doc_ids`, `gpus`, `cache`,
`started`, `finished`, `duration_s`, `stage_runs`, `cached`, `failed`,
`rows`, `rows_by_stage`, `rows_by_type`, `stage_seconds_s`,
`stage_gpu_delta_mib`, `type_mismatches`, `contract`, `runner`. A value the
run cannot measure is null. Metrics a scorer computes join later as new
keys of this same schema — that is the escalation path if scale ever
demands a real experiment tracker (ADR-0003).

`forge graph --trial <name>` reads `out/<trial>/assertions.jsonl` — the
run's aggregate, its rows already alias-resolved by the trial's cleanup
stage — plus the corpus's sentences files, and writes four corpus-level
files into `out/<trial>/` (ADR-0005):

- `entities.jsonl`: the canonical entities. Identity is
  `normalize(graph_subject(row))`, the contract's normalize over the
  resolved-else-surface mention; the type is the majority vote among the
  typed mentions, the display the most frequent resolved-or-surface form,
  with support counts, doc ids, components and the top surfaces.
- `triples.jsonl`: one row per distinct (subject key, edge label, object
  key). The edge label is the row's schema label, or `raw/` plus a slug of
  the raw predicate. Each triple carries its provenance: raw predicates,
  doc and sentence ids, components, the first supporting sentence's text
  and the mean score.
- `graph.graphml`: entities as nodes (`n0`, `n1`, … — the key is a node
  attribute), triples as edges keyed by their distinct subject, label and
  object.
- `graph.ttl`: the same graph in RDF, reified per supporting sentence and
  component. The base is the trial's `rdf_namespace` setting, defaulting
  to `https://kgforge.local/<trial>/`.

The command never loads the alias table. Generic mentions — pronouns,
single characters, bare numbers — never become entities; `coref` rows are
links and add none.

## 10. Gold files

| File | Content | In git |
|---|---|---|
| `gold/<doc_id>.scope.txt` | One `sent_id` per line: the sentences the human was asked to mark | yes |
| `gold/<doc_id>.gold.csv` | The marking, without sentence text | yes |
| `gold/sheets/<doc_id>.xlsx` | The working sheet the human fills: scope sentences with their text | no |

The gold CSV has the columns `doc_id, sent_id, subject, subject_type,
relation, object, object_type, note`. One row is one relation. An entity with
no relation gets its own row with `relation` and `object` empty. Every entity
appears at least once. The human types the entity as the sentence spells it.

Precision and recall are computed over the scope sentences only. A scope
sentence with no row means "marked, nothing found".
