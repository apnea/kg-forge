"""``forge graph``: the corpus-level graph files of a finished trial
(ADR-0005).

The command reads ``out/<trial>/assertions.jsonl`` — the run's aggregate,
its rows already alias-resolved by the trial's cleanup stage — plus the
corpus's sentences files, and writes four files into ``out/<trial>/``:

- ``entities.jsonl``: the canonical entities;
- ``triples.jsonl``: the distinct canonical triples, with their provenance;
- ``graph.graphml``: entities and triples as a GraphML multigraph;
- ``graph.ttl``: the same graph in RDF under the trial's ``rdf_namespace``.

The command never loads the alias table: an entity's identity is the
contract's ``normalize`` over ``graph_subject``/``graph_object``, the
resolved-else-surface mention. A canonical entity's type is the majority
vote among its typed mentions and its display the most frequent
resolved-or-surface form. Generic mentions — pronouns, single characters,
bare numbers — never become entities. A triple is one row per distinct
(subject key, edge label, object key); the edge label is the row's schema
label, or ``raw/`` plus a slug of the raw predicate when the row has none.
``coref`` rows are links, not mentions, and add no entity.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import forge_contract as kc
import networkx as nx
from rdflib import RDF, XSD, Graph, Literal, Namespace, URIRef

from forge.cache import ASSERTIONS_FILE
from forge.errors import HarnessError
from forge.paths import Repo
from forge.trial import Trial, load_trial

#: The prefixes of the Turtle file, one per path under the namespace, so the
#: file reads ``e:permutation%20entropy r:evaluated-on e:logistic%20maps``.
RDF_PREFIXES = (
    ("forge", ""),
    ("e", "e/"),
    ("r", "r/"),
    ("paper", "paper/"),
    ("s", "s/"),
    ("st", "st/"),
    ("class", "class/"),
    ("attr", "attr/"),
    ("source", "source/"),
)
RAW_PREFIX = "raw/"
MAX_RAW_PREDICATES = 20
MAX_SLUG = 72
MAX_SURFACES = 10

Row = dict[str, Any]
TripleKey = tuple[str, str, str]
ENTITIES_FILE = "entities.jsonl"
TRIPLES_FILE = "triples.jsonl"
GRAPHML_FILE = "graph.graphml"
TURTLE_FILE = "graph.ttl"


def raw_slug(phrase: str) -> str:
    """A slug of a raw predicate, safe as an edge label. A phrase with
    nothing to slug gets a digest instead; a very long one is cut and gets a
    digest appended, so two long phrases that share their start stay apart."""
    slug = kc.slugify(phrase)
    if not slug:
        return "x" + _digest(kc.normalize(phrase))[:8]
    if len(slug) > MAX_SLUG:
        return f"{slug[:MAX_SLUG]}-{_digest(slug)[:6]}"
    return slug


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def edge_label(row: Row) -> str:
    """The label of a ``relation`` row's edge: its schema label, or
    ``raw/<slug>`` of its raw predicate."""
    return row["predicate"] or RAW_PREFIX + raw_slug(row["raw_predicate"] or "")


@dataclass
class _Entity:
    rows: int = 0
    types: Counter[str] = field(default_factory=Counter)
    surfaces: Counter[str] = field(default_factory=Counter)
    doc_ids: list[str] = field(default_factory=list)
    components: list[str] = field(default_factory=list)

    def add(self, mention: str, label: str, doc_id: str, component: str) -> None:
        self.rows += 1
        self.surfaces[mention] += 1
        if label:
            self.types[label] += 1
        if doc_id not in self.doc_ids:
            self.doc_ids.append(doc_id)
        if component not in self.components:
            self.components.append(component)

    def row(self, key: str) -> dict[str, Any]:
        # Counter.most_common keeps the first-seen order among equals.
        type_ = self.types.most_common(1)[0][0] if self.types else ""
        return {
            "key": key,
            "type": type_,
            "display": self.surfaces.most_common(1)[0][0],
            "n_rows": self.rows,
            "doc_ids": sorted(self.doc_ids),
            "components": sorted(self.components),
            "surfaces": [mention for mention, _ in self.surfaces.most_common(MAX_SURFACES)],
        }


#: Mentions that must never become entities: pronouns and the bare function
#: words that survive as OpenIE or RelEx arguments. Applied to the normalized
#: key, so casing and punctuation never smuggle them through.
GENERIC_MENTIONS = frozenset(
    {
        "it",
        "its",
        "they",
        "them",
        "their",
        "we",
        "us",
        "our",
        "you",
        "your",
        "he",
        "she",
        "his",
        "her",
        "this",
        "that",
        "these",
        "those",
        "there",
        "which",
        "who",
        "whose",
        "whom",
        "what",
        "when",
        "where",
        "how",
        "one",
        "ones",
        "both",
        "each",
        "such",
    }
)


def is_generic(mention: str) -> bool:
    """True when a mention must not become an entity: a pronoun or bare
    function word, a single character (formula debris such as ``n``, ``x``),
    or a bare number (``3``, ``1.4``, ``1.2.3`` — the contract's normalize
    turns every non-alphanumeric into a space, so a key of digits and
    spaces alone is a bare number)."""
    key = kc.normalize(mention)
    if not key or key in GENERIC_MENTIONS:
        return True
    if len(key.replace(" ", "")) <= 1:
        return True
    return key.replace(" ", "").isdigit()


def entity_key(row: Row, side: str) -> str:
    """The identity of one side of a row: the contract's normalize over the
    resolved-else-surface mention."""
    return kc.normalize(kc.graph_subject(row) if side == "subject" else kc.graph_object(row))


def build_entities(
    rows: Sequence[Row],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], int]:
    """The canonical entities of a run's rows: as a list sorted by support,
    as a dictionary by key, and the number of mentions dropped as empty or
    generic."""
    entities: dict[str, _Entity] = defaultdict(_Entity)
    dropped = 0
    for row in rows:
        kind = row.get("record_type")
        if kind == "entity":
            sides = ((kc.graph_subject(row), row["subject_type"]),)
        elif kind == "relation":
            sides = (
                (kc.graph_subject(row), row["subject_type"]),
                (kc.graph_object(row), row["object_type"]),
            )
        else:
            continue
        for mention, label in sides:
            if not mention or is_generic(mention):
                dropped += 1
                continue
            entities[kc.normalize(mention)].add(
                mention, label or "", row["doc_id"], row["component"]
            )
    table = [entity.row(key) for key, entity in entities.items()]
    table.sort(key=lambda item: (-item["n_rows"], item["key"]))
    by_key = {item["key"]: item for item in table}
    return table, by_key, dropped


def group_relations(rows: Sequence[Row]) -> tuple[dict[TripleKey, list[Row]], int]:
    """The ``relation`` rows grouped by (subject key, edge label, object
    key), in order of first appearance, and the number of rows whose subject
    or object has no key."""
    groups: dict[TripleKey, list[Row]] = {}
    keyless = 0
    for row in rows:
        if row.get("record_type") != "relation":
            continue
        subject = entity_key(row, "subject")
        obj = entity_key(row, "object")
        if not subject or not obj:
            keyless += 1
            continue
        groups.setdefault((subject, edge_label(row), obj), []).append(row)
    return groups, keyless


def build_triples(
    groups: Mapping[TripleKey, Sequence[Row]],
    entities: Mapping[str, Mapping[str, Any]],
    sentence_text: Mapping[str, str],
) -> list[dict[str, Any]]:
    """One row per canonical triple, sorted by support, then by key."""
    triples: list[dict[str, Any]] = []
    for (subject, label, obj), support in groups.items():
        predicates = Counter(row["raw_predicate"] for row in support)
        doc_ids: list[str] = []
        sent_ids: list[str] = []
        components: list[str] = []
        scores = [float(row["score"]) for row in support if isinstance(row["score"], (int, float))]
        for row in support:
            if row["doc_id"] not in doc_ids:
                doc_ids.append(row["doc_id"])
            if row["sent_id"] not in sent_ids:
                sent_ids.append(row["sent_id"])
            if row["component"] not in components:
                components.append(row["component"])
        first = support[0]["sent_id"]
        triples.append(
            {
                "subject_key": subject,
                "subject_type": entities.get(subject, {}).get("type", ""),
                "subject_display": entities.get(subject, {}).get("display", subject),
                "predicate": label,
                "object_key": obj,
                "object_type": entities.get(obj, {}).get("type", ""),
                "object_display": entities.get(obj, {}).get("display", obj),
                "raw_predicates": [
                    phrase for phrase, _ in predicates.most_common(MAX_RAW_PREDICATES)
                ],
                "n_rows": len(support),
                "doc_ids": sorted(doc_ids),
                "sent_ids": sent_ids,
                "components": sorted(components),
                "first_sent_id": first,
                "sentence_text": sentence_text.get(first, ""),
                "mean_score": sum(scores) / len(scores) if scores else None,
            }
        )
    triples.sort(
        key=lambda item: (
            -item["n_rows"],
            item["subject_key"],
            item["predicate"],
            item["object_key"],
        )
    )
    return triples


def sentence_texts(docs: Mapping[str, dict[str, Any]]) -> dict[str, str]:
    """``sent_id -> text`` over several parsed documents."""
    texts: dict[str, str] = {}
    for doc in docs.values():
        texts.update(kc.sentence_index(doc))
    return texts


def rdf_namespace(trial: Trial) -> Namespace:
    """The RDF base: the trial's ``rdf_namespace`` setting, defaulting to
    ``https://kgforge.local/<trial>/``."""
    return Namespace(trial.setting("rdf_namespace", "") or f"https://kgforge.local/{trial.name}/")


def iri(namespace: Namespace, prefix: str, name: str) -> URIRef:
    """An IRI under ``prefix``; the name is percent-encoded where needed."""
    return URIRef(str(namespace) + prefix + quote(name, safe=""))


def build_multigraph(name: str, entities: Sequence[Row], triples: Sequence[Row]) -> nx.MultiDiGraph:
    """Entities as nodes, canonical triples as edges keyed by their distinct
    subject, label and object. GraphML holds only strings and numbers, so lists
    are joined with ``|``. The key must be unique per edge: networkx writes it as
    the GraphML edge id, and viewers such as Gephi drop duplicate ids."""
    graph = nx.MultiDiGraph(name=name)
    ids = {entity["key"]: f"n{index}" for index, entity in enumerate(entities)}
    for entity in entities:
        graph.add_node(
            ids[entity["key"]],
            key=entity["key"],
            display=entity["display"],
            type=entity["type"],
            n_rows=int(entity["n_rows"]),
            doc_ids="|".join(entity["doc_ids"]),
        )
    for triple in triples:
        subject, obj = ids.get(triple["subject_key"]), ids.get(triple["object_key"])
        if subject is None or obj is None:
            continue
        graph.add_edge(
            subject,
            obj,
            key=f"{triple['subject_key']}|{triple['predicate']}|{triple['object_key']}",
            label=triple["predicate"],
            n_rows=int(triple["n_rows"]),
            raw_predicates="|".join(triple["raw_predicates"]),
            doc_ids="|".join(triple["doc_ids"]),
            components="|".join(triple["components"]),
            first_sent_id=triple["first_sent_id"],
        )
    return graph


def build_rdf(
    trial: Trial,
    entities: Sequence[Row],
    groups: Mapping[TripleKey, Sequence[Row]],
    docs: Mapping[str, dict[str, Any]],
) -> Graph:
    """The RDF graph: typed entities, direct edges, one reified statement per
    supporting sentence and component, and the documents with their
    sentences."""
    namespace = rdf_namespace(trial)
    graph = Graph()
    for prefix, path in RDF_PREFIXES:
        graph.bind(prefix, Namespace(str(namespace) + path))

    for entity in entities:
        node = iri(namespace, "e/", entity["key"])
        if entity["type"]:
            graph.add((node, RDF.type, iri(namespace, "class/", entity["type"])))
        graph.add((node, namespace["attr/display"], Literal(entity["display"])))
        graph.add((node, namespace["attr/rows"], Literal(int(entity["n_rows"]))))

    for (subject, label, obj), support in groups.items():
        source, predicate, target = (
            iri(namespace, "e/", subject),
            iri(namespace, "r/", label),
            iri(namespace, "e/", obj),
        )
        graph.add((source, predicate, target))
        statements: dict[tuple[str, str, str], list[Row]] = defaultdict(list)
        for row in support:
            statements[(row["doc_id"], row["sent_id"], row["component"])].append(row)
        for (doc_id, sent_id, component), rows in statements.items():
            digest = hashlib.sha1(
                "|".join((subject, label, obj, sent_id, component)).encode("utf-8"),
                usedforsecurity=False,
            ).hexdigest()[:16]
            statement = namespace[f"st/{digest}"]
            graph.add((statement, RDF.type, RDF.Statement))
            graph.add((statement, RDF.subject, source))
            graph.add((statement, RDF.predicate, predicate))
            graph.add((statement, RDF.object, target))
            graph.add((statement, namespace["source/paper"], iri(namespace, "paper/", doc_id)))
            graph.add((statement, namespace["source/sentence"], iri(namespace, "s/", sent_id)))
            graph.add((statement, namespace["source/component"], Literal(component)))
            scores = [float(row["score"]) for row in rows if isinstance(row["score"], (int, float))]
            if scores:
                graph.add(
                    (
                        statement,
                        namespace["source/score"],
                        Literal(max(scores), datatype=XSD.double),
                    )
                )

    for doc_id, doc in docs.items():
        paper = iri(namespace, "paper/", doc_id)
        graph.add((paper, RDF.type, namespace["class/Paper"]))
        graph.add((paper, namespace["attr/title"], Literal(doc["title"])))
        sections = {section["section_id"]: section.get("name") for section in doc["sections"]}
        for sentence in doc["sentences"]:
            node = iri(namespace, "s/", sentence["sent_id"])
            graph.add((node, RDF.type, namespace["class/Sentence"]))
            graph.add((node, namespace["source/paper"], paper))
            graph.add((node, namespace["attr/text"], Literal(sentence["text"])))
            name = sections.get(sentence["section_id"])
            if name:
                graph.add((node, namespace["attr/section"], Literal(name)))
    return graph


def write_turtle(graph: Graph, path: Path) -> None:
    """Write RDF as Turtle. rdflib returns text or bytes by version; both go."""
    data = graph.serialize(format="turtle")
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def write_jsonl(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """One JSON object per line, in the rows' own key order."""
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")


def load_docs(
    repo: Repo, corpus: str, doc_ids: Sequence[str], log: Callable[[str], None]
) -> dict[str, dict[str, Any]]:
    """The parsed documents behind the rows, for sentence text and titles. A
    document whose file is gone is skipped with a message."""
    docs: dict[str, dict[str, Any]] = {}
    for doc_id in doc_ids:
        path = repo.sentences_path(corpus, doc_id)
        if not path.is_file():
            log(f"warning: no parsed document for '{doc_id}': its sentences carry no text")
            continue
        docs[doc_id] = kc.load_sentences(str(path))
    return docs


def build_graph(repo: Repo, name: str, log: Callable[[str], None]) -> int:
    """``forge graph``: the canonical entities and triples of one finished
    trial, and its two graph files."""
    repo.require()
    trial = load_trial(repo, name)
    out = repo.out_dir(name)
    assertions = out / ASSERTIONS_FILE
    if not assertions.is_file():
        raise HarnessError(f"no {repo.rel(assertions)}; it is written by: forge run --trial {name}")
    rows = kc.read_assertions(str(assertions), schema=kc.load_schema(str(trial.schema)))

    entities, by_key, dropped_mentions = build_entities(rows)
    groups, keyless_rows = group_relations(rows)
    docs = load_docs(repo, trial.corpus, sorted({row["doc_id"] for row in rows}), log)
    triples = build_triples(groups, by_key, sentence_texts(docs))

    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(out / ENTITIES_FILE, entities)
    write_jsonl(out / TRIPLES_FILE, triples)
    multigraph = build_multigraph(name, entities, triples)
    nx.write_graphml(multigraph, out / GRAPHML_FILE, prettyprint=True)
    write_turtle(build_rdf(trial, entities, groups, docs), out / TURTLE_FILE)

    raw = sum(1 for triple in triples if triple["predicate"].startswith(RAW_PREFIX))
    log(
        f"{name}: {len(rows)} rows, {len(entities)} entities, {len(triples)} triples "
        f"({raw} raw) from {len(docs)} document(s)"
    )
    log(
        f"  wrote {repo.rel(out / ENTITIES_FILE)}, {repo.rel(out / TRIPLES_FILE)}, "
        f"{repo.rel(out / GRAPHML_FILE)}, {repo.rel(out / TURTLE_FILE)}"
    )
    if dropped_mentions or keyless_rows:
        log(
            f"  left out {dropped_mentions} mention(s) and {keyless_rows} relation row(s) "
            "that are generic or have no text"
        )
    return 0
