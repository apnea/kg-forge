"""``forge graph`` and the cleanup component: canonical entities, triples
and the four graph files of a finished trial (ADR-0005)."""

from __future__ import annotations

import json
import shutil

import forge_contract as kc
import networkx as nx
import pytest
from conftest import REPO_ROOT, fixture_rows_for

from forge.cli import main
from forge.errors import HarnessError
from forge.graph import build_graph, is_generic
from forge.paths import Repo
from forge.run import run_trial
from forge.stage import StageOptions

CLEAN_TRIAL = (
    "trial: t_clean\n"
    "corpus: standin\n"
    "schema: schema/scierc.json\n"
    "stages:\n"
    "  - stage: mark\n"
    "    component: mark\n"
    "  - stage: clean\n"
    "    component: resolve-aliases\n"
    "    reads: [mark]\n"
    "    replaces: [mark]\n"
    '    params: {aliases: "ALIASES_CSV"}\n'
)


def run(repo: Repo, name: str, docker, lines: list[str]) -> int:
    return run_trial(repo, name, None, StageOptions(), docker, lines.append)


def merged_lines(repo: Repo, name: str) -> list[dict]:
    return [
        json.loads(line)
        for line in (repo.out_dir(name) / "assertions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]


def test_generic_mentions_never_become_entities():
    assert is_generic("it") and is_generic("Its")  # pronouns, case-proof
    assert is_generic("n") and is_generic("x")  # formula debris
    assert is_generic("3") and is_generic("1.4") and is_generic("1.2.3")  # bare numbers
    assert is_generic("")  # nothing there at all
    assert not is_generic("permutation entropy")


def copy_resolve_aliases(repo: Repo) -> None:
    shutil.copytree(
        REPO_ROOT / "components" / "resolve-aliases",
        repo.path("components", "resolve-aliases"),
        ignore=shutil.ignore_patterns("__pycache__"),
    )


def test_the_cleanup_component_resolves_and_supersedes(fake_docker, docker, repo, lines):
    copy_resolve_aliases(repo)
    path = repo.trial_path("t_clean")
    path.parent.mkdir(parents=True, exist_ok=True)
    assets = path.parent / "assets"
    assets.mkdir()
    aliases = assets / "aliases.csv"
    aliases.write_text(
        "alias,canonical\ndelay,time delay\npe,permutation entropy\n", encoding="utf-8"
    )
    # the component resolves the path as a command line: absolute in tests,
    # where the fixture root is not the working directory
    path.write_text(CLEAN_TRIAL.replace("ALIASES_CSV", str(aliases)), encoding="utf-8")

    assert run(repo, "t_clean", docker, lines) == 0
    rows = merged_lines(repo, "t_clean")
    assert len(rows) == 3  # mark's entities, re-emitted; nothing duplicated
    assert {row["component"] for row in rows} == {"mark"}  # surfaces untouched
    resolved = {row["subject"]: row["subject_resolved"] for row in rows}
    assert resolved == {
        "permutation entropy": "permutation entropy",  # a listed canonical keeps its spelling
        "embedding dimension": "",  # unlisted: resolved stays empty, the surface speaks
        "delay": "time delay",  # an alias resolves to its canonical form
    }
    summary = json.loads(repo.results_path("t_clean").read_text(encoding="utf-8"))
    assert summary["rows_by_stage"] == {"mark": 0, "clean": 3}
    assert json.loads((repo.out_dir("t_clean") / "run_report.json").read_text(encoding="utf-8"))[
        "rows_by_stage"
    ] == {"mark": 3, "clean": 3}


def test_graph_needs_a_finished_run(repo):
    with pytest.raises(HarnessError, match=r"no out/t1/assertions\.jsonl"):
        build_graph(repo, "t1", lambda message: None)


def test_the_graph_command_writes_the_four_files(fake_docker, docker, repo, lines):
    assert run(repo, "t1", docker, lines) == 0
    assert main(["graph", "--trial", "t1", "--root", str(repo.root)]) == 0
    out = repo.out_dir("t1")
    assert sorted(path.name for path in out.iterdir()) == [
        "assertions.jsonl",
        "entities.jsonl",
        "graph.graphml",
        "graph.ttl",
        "run_report.json",
        "triples.jsonl",
    ]

    entities = [json.loads(line) for line in (out / "entities.jsonl").read_text().splitlines()]
    mentions = set()
    for row in fixture_rows_for("standin_00", ("entity", "relation"), "mark"):
        for side in ("subject", "object"):
            mention = kc.graph_subject(row) if side == "subject" else kc.graph_object(row)
            if mention and not is_generic(mention):
                mentions.add(mention)
    wanted = {kc.normalize(mention) for mention in mentions}
    assert {entity["key"] for entity in entities} == wanted
    by_key = {entity["key"]: entity for entity in entities}
    entropy = by_key[kc.normalize("permutation entropy")]
    assert entropy["display"] == "permutation entropy"
    assert entropy["type"] == "OtherScientificTerm"
    assert entropy["doc_ids"] == ["standin_00"]

    relations = fixture_rows_for("standin_00", ("relation",), "bind")
    distinct = {(row["subject"], row["predicate"], row["object"]) for row in relations}
    triples = [json.loads(line) for line in (out / "triples.jsonl").read_text().splitlines()]
    assert len(triples) == len(distinct)
    feature = next(t for t in triples if t["predicate"] == "feature-of")
    assert feature["subject_key"] == kc.normalize("embedding dimension")
    assert feature["object_display"] == "permutation entropy"
    assert feature["first_sent_id"].startswith("standin_00-") and feature["sentence_text"]
    assert feature["mean_score"] is not None

    graph = nx.read_graphml(out / "graph.graphml")
    assert len(graph.nodes) == len(entities)
    keys = {entity["key"] for entity in entities}
    connected = [t for t in triples if t["subject_key"] in keys and t["object_key"] in keys]
    assert len(graph.edges) == len(connected)  # a generic endpoint has no node to connect

    turtle = (out / "graph.ttl").read_text(encoding="utf-8")
    assert "https://kgforge.local/t1/" in turtle  # the default namespace


def test_an_rdf_namespace_setting_reaches_the_turtle(fake_docker, docker, repo, lines):
    text = (
        (repo.trial_path("t1"))
        .read_text(encoding="utf-8")
        .replace(
            "schema: schema/scierc.json",
            "schema: schema/scierc.json\nsettings:\n  rdf_namespace: https://example.test/t1/",
        )
    )
    repo.trial_path("t1").write_text(text, encoding="utf-8")
    assert run(repo, "t1", docker, lines) == 0
    assert main(["graph", "--trial", "t1", "--root", str(repo.root)]) == 0
    assert "https://example.test/t1/" in (repo.out_dir("t1") / "graph.ttl").read_text(
        encoding="utf-8"
    )
