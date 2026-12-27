# Forge

The kg-forge harness: where a **component** or **service** of a knowledge-graph construction flow is trialed, alone or composed with others.

## Language

**Trial**:
One config-driven run of **components** and **services** against a corpus. The forge's unit of work.
_Avoid_: experiment, stack (kg-pilot terms)

**Stage**:
One named step in a **trial**'s stage list: a single run of one **component** over the corpus.
_Avoid_: role

**Cleanup**:
A **stage** that re-emits the rows of earlier **stages** with corrections, such as alias-resolved mention forms, superseding the originals.
_Avoid_: post-processing

**Canonical entity**:
The alias-resolved identity behind every surface form a mention takes in a **trial**'s rows.
_Avoid_: node, mention

**Canonical triple**:
One claim reduced to its canonical endpoints and edge label, carrying the provenance of every row that supports it.
_Avoid_: edge (alone)

**Component**:
A piece of a knowledge-graph construction flow (parsing, coreference, entity extraction, relation extraction, cleanup) that reads **contract**-shaped input and writes contract-shaped output.
_Avoid_: module, stack

**Kind**:
The way a **component** executes: as a one-shot **job**, a long-lived **service**, or directly in the forge's own environment.
_Avoid_: execution mode

**Job**:
A **component** executed start-to-finish per invocation (in kg-pilot, one paper per invocation), as opposed to a long-lived **service**.

**Service**:
A long-lived **component** reached over a network for the duration of **trials**, as opposed to a **job**.

**Contract**:
The file shapes every **component** reads and writes, plus the rules the forge enforces on them. Nothing downstream is edited to match a component: a component that cannot meet the contract is fixed or dropped.

**Document**:
One unit of a **trial**'s corpus. The contract's fields say `doc_id`; the current corpora are papers.
_Avoid_: paper (when speaking generically)

**Aggregate**:
All rows of one **trial** run, written once at the end; the input every corpus-level step (graph export, scoring) reads.
_Avoid_: stack rows (kg-pilot term)

**Trial hash**:
The content hash of a **trial**'s resolved inputs — config, component code, image digests, corpus files, schema, contract version. Stamped on the run report, the cache metadata and the **summary**; the join key of `trials/index.json`.
_Avoid_: version (alone), commit hash

**Summary**:
`trials/<name>/results/summary.json`: the committed fixed-key result of a **trial**'s latest run; `trials/index.json` collects one row per trial. Metrics join later as new keys of the same schema.
_Avoid_: experiment record
