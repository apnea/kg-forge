"""Trial files and their rules: stages in order, reads naming earlier
stages, kinds a component supports, settings from a closed set (ADR-0001,
contract/README.md, section 5)."""

from __future__ import annotations

import pytest

from forge.component import load_component, load_components
from forge.docker import param_flags
from forge.errors import HarnessError
from forge.paths import Repo
from forge.trial import coverage_warnings, load_trial
from forge.warmup import job_images, referenced_models

BASE = (
    "trial: t\n"
    "corpus: standin\n"
    "schema: schema/scierc.json\n"
    "stages:\n"
    "  - stage: mark\n"
    "    component: mark\n"
)


def write_trial(repo: Repo, name: str, text: str) -> Repo:
    path = repo.trial_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return repo


def test_t1_resolves_stages_reads_and_params(repo):
    trial = load_trial(repo, "t1")
    assert trial.title.startswith("Three job stages")
    assert trial.schema == repo.path("schema", "scierc.json")
    assert trial.corpus == "standin"
    assert [(spec.name, spec.component, spec.kind) for spec in trial.stages] == [
        ("tie", "tie", "job"),
        ("mark", "mark", "job"),
        ("bind", "bind", "job"),
    ]
    assert trial.stages[0].reads == ()  # the first stage has no previous stage
    assert trial.stages[1].reads == ("tie",)  # omitted: the previous stage
    assert trial.stages[2].reads == ("tie", "mark")  # explicit
    assert trial.stages[1].params == {
        "model": "gliner-community/gliner_medium-v2.5",
        "threshold": 0.5,
    }
    assert trial.stages[2].params == {}
    assert trial.stage("mark") is trial.stages[1]
    assert trial.stage("nope") is None


def test_stage_params_override_component_defaults(repo):
    (repo.path("components") / "sized" / "code").mkdir(parents=True)
    (repo.path("components", "sized", "component.yaml")).write_text(
        "component: sized\nkind: host\nscript: s.py\nparams: {tag: from-component, keep: yes}\n",
        encoding="utf-8",
    )
    text = BASE.replace(
        "    component: mark\n", "    component: sized\n    params: {tag: from-trial}\n"
    )
    trial = load_trial(write_trial(repo, "t", text), "t")
    assert trial.stages[0].params == {"tag": "from-trial", "keep": True}


def test_reads_must_name_earlier_stages(repo):
    text = BASE + "  - stage: late\n    component: mark\n    reads: [early]\n"
    with pytest.raises(HarnessError, match="is not an"):
        load_trial(write_trial(repo, "t", text), "t")
    text = BASE + "  - stage: late\n    component: mark\n    reads: [late]\n"
    with pytest.raises(HarnessError, match="is not an"):
        load_trial(write_trial(repo, "t", text), "t")


def test_replaces_must_name_earlier_stages(repo):
    text = BASE + "  - stage: late\n    component: mark\n    replaces: [early]\n"
    with pytest.raises(HarnessError, match="is not an"):
        load_trial(write_trial(repo, "t", text), "t")
    text = BASE + "  - stage: late\n    component: mark\n    replaces: [late]\n"
    with pytest.raises(HarnessError, match="is not an"):
        load_trial(write_trial(repo, "t", text), "t")
    text = BASE + "  - stage: late\n    component: mark\n    replaces: mark\n"
    with pytest.raises(HarnessError, match="replaces must be a list"):
        load_trial(write_trial(repo, "t", text), "t")


def test_replaces_resolves_dedupes_and_defaults_to_empty(repo):
    text = (
        BASE
        + "  - stage: late\n    component: mark\n    replaces: [mark, mark]\n"
        + "  - stage: last\n    component: mark\n    replaces: [late]\n"
    )
    trial = load_trial(write_trial(repo, "t", text), "t")
    assert trial.stages[0].replaces == ()
    assert trial.stages[1].replaces == ("mark",)  # duplicates collapse
    assert trial.stages[2].replaces == ("late",)


def test_a_stage_is_replaced_by_one_later_stage_only(repo):
    text = (
        BASE
        + "  - stage: first\n    component: mark\n    replaces: [mark]\n"
        + "  - stage: second\n    component: mark\n    replaces: [mark]\n"
    )
    with pytest.raises(HarnessError, match="already replaced by 'first'"):
        load_trial(write_trial(repo, "t", text), "t")


def test_a_kind_override_must_be_supported(repo):
    (repo.path("components") / "flexible" / "code").mkdir(parents=True)
    (repo.path("components", "flexible", "component.yaml")).write_text(
        "component: flexible\nkind: job\nkinds: [job, host]\nimage: kgp/gliner:0.1.0\n"
        "script: f.py\n",
        encoding="utf-8",
    )
    text = BASE.replace("    component: mark\n", "    component: flexible\n    kind: host\n")
    trial = load_trial(write_trial(repo, "t", text), "t")
    assert trial.stages[0].kind == "host"
    bad = text.replace("kind: host", "kind: service")
    with pytest.raises(HarnessError, match="supports job, host"):
        load_trial(write_trial(repo, "t", bad), "t")


def test_a_service_stage_needs_a_template(repo):
    text = BASE.replace("    component: mark\n", "    component: glue\n    kind: service\n")
    trial = load_trial(write_trial(repo, "t", text), "t")
    assert trial.stages[0].service == "probe"  # from the component declaration
    with pytest.raises(HarnessError, match="is not a template"):
        load_trial(write_trial(repo, "t", text + "    service: nope\n"), "t")
    job_with_service = BASE + "  - stage: late\n    component: mark\n    service: probe\n"
    with pytest.raises(HarnessError, match="only a service stage"):
        load_trial(write_trial(repo, "t", job_with_service), "t")


def test_settings_are_a_closed_set(repo):
    text = BASE.replace(
        "schema: schema/scierc.json",
        "schema: schema/scierc.json\nsettings: {gpus: true, job_timeout: 60}",
    )
    trial = load_trial(write_trial(repo, "t", text), "t")
    assert trial.setting("gpus", False) is True
    assert trial.setting("job_timeout", 3600) == 60
    with pytest.raises(HarnessError, match="unknown keys tuning"):
        load_trial(write_trial(repo, "t", text.replace("gpus: true", "gpus: true, tuning: 1")), "t")
    with pytest.raises(HarnessError, match="gpus must be a boolean"):
        load_trial(write_trial(repo, "t", text.replace("gpus: true", 'gpus: "true"')), "t")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (BASE.replace("schema: schema/scierc.json", "schema: ''"), "needs the schema file"),
        (BASE.replace("component: mark", "component: nope"), "not a component"),
        (
            BASE.replace("    component: mark\n", "    component: mark\n    extra: 1\n"),
            "unknown keys",
        ),
        (BASE + "  - stage: mark\n    component: tie\n", "appears twice"),
        (
            "trial: t\ncorpus: standin\nschema: schema/scierc.json\nstages: []",
            "at least one entry",
        ),
        ("just a string", "must be a mapping of keys to values"),
        ("trial: other\n" + BASE.replace("trial: t\n", ""), "says 'trial: other'"),
        ("title: [1, 2]\n" + BASE, "'title' must be a string"),
        (BASE.replace("corpus: standin", "corpus: nope"), "no corpus directory"),
        (BASE.replace("schema: schema/scierc.json", "schema: schema/nope.json"), "no schema file"),
    ],
)
def test_broken_files_are_refused_with_a_reason(repo, text, message):
    with pytest.raises(HarnessError, match=message):
        load_trial(write_trial(repo, "t", text), "t")


def test_bad_names_and_missing_files(repo):
    with pytest.raises(HarnessError, match="not a trial name"):
        load_trial(repo, "../etc")
    with pytest.raises(HarnessError, match="no trial file"):
        load_trial(repo, "t9")
    broken = repo.trial_dir("broken")
    broken.mkdir(parents=True)
    (broken / "trial.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(HarnessError, match="not valid YAML"):
        load_trial(repo, "broken")


def test_paths_are_relative_to_the_root(repo):
    trial = load_trial(repo, "t1")
    assert trial.schema == repo.root / "schema" / "scierc.json"


def test_coverage_warnings_name_unfed_consumes(repo):
    write_trial(repo, "t", BASE + "  - stage: bind\n    component: bind\n")
    trial = load_trial(repo, "t")
    notes = coverage_warnings(trial, load_components(repo))
    assert any("consumes coref" in note for note in notes)
    assert coverage_warnings(load_trial(repo, "t1"), load_components(repo)) == []


def test_components_are_discovered_from_directories(repo):
    components = load_components(repo)
    assert set(components) == {"tie", "mark", "bind", "combo", "glue", "echo-host"}
    mark = components["mark"]
    assert mark.kind == "job" and mark.image == "kgp/gliner:0.1.0"
    assert mark.code == str(repo.path("components", "mark", "code"))
    assert mark.code_dir == repo.path("components", "mark", "code")
    assert components["glue"].service == "probe"
    assert components["echo-host"].kind == "host"
    assert components["bind"].consumes == ("entity", "coref")
    assert components["combo"].emits == ("entity", "relation")


def test_a_declaration_must_match_its_directory_and_record_types(repo):
    base = repo.path("components", "renamed")
    base.mkdir(parents=True)
    (base / "component.yaml").write_text(
        "component: other\nkind: host\nscript: s.py\n", encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="does not match its directory"):
        load_component(base / "component.yaml")
    (base / "component.yaml").write_text(
        "component: renamed\nkind: host\nscript: s.py\nemits: [entity, gadget]\n", encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="the record types are"):
        load_component(base / "component.yaml")
    (base / "component.yaml").write_text(
        "component: renamed\nkind: host\nscript: s.py\nsurprise: 1\n", encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="unknown keys surprise"):
        load_component(base / "component.yaml")
    (base / "component.yaml").write_text(
        "component: renamed\nkind: service\nscript: s.py\n", encoding="utf-8"
    )
    with pytest.raises(HarnessError, match="needs 'service:'"):
        load_component(base / "component.yaml")


def test_the_catalog_groups_job_components_by_image(repo):
    images = job_images(load_components(repo))
    assert set(images) == {"kgp/gliner:0.1.0", "kgp/combo:0.1.0"}
    gliner = images["kgp/gliner:0.1.0"]
    assert [spec.name for spec in gliner] == ["bind", "mark", "tie"]
    assert all(spec.warmup == "warmup.py" for spec in gliner)
    assert [spec.script for spec in images["kgp/combo:0.1.0"]] == ["combo.py"]


def test_warmup_fetches_the_models_the_trials_name(repo):
    assert referenced_models(repo) == {"mark": ["gliner-community/gliner_medium-v2.5"]}
    (repo.trial_dir("t3") / "broken.yaml").write_text("rank: 1\n", encoding="utf-8")
    assert referenced_models(repo) == {"mark": ["gliner-community/gliner_medium-v2.5"]}


def test_param_flags_follow_the_contract():
    assert param_flags({"model": "a/b", "threshold": 0.5, "batch_size": 8}) == [
        "--model",
        "a/b",
        "--threshold",
        "0.5",
        "--batch_size",
        "8",
    ]
    assert param_flags({"download": True, "skip": False, "nothing": None}) == ["--download"]
    assert param_flags({"label": ["a", "b"], "ratio": 0.25}) == [
        "--label",
        "a",
        "--label",
        "b",
        "--ratio",
        "0.25",
    ]
