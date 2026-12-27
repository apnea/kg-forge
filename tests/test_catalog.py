"""The real catalog: the declarations this repository ships must load.

One broken ``component.yaml`` raises during discovery, which makes every
forge command fail — ``forge --help`` included — so the shipped catalog
itself gets a test. The fixture repos in conftest cover the loader's rules;
this one covers the thing it loads.
"""

from conftest import REPO_ROOT

from forge.component import load_components
from forge.paths import Repo
from forge.service import load_services


def test_the_real_catalog_loads():
    repo = Repo(REPO_ROOT)
    components = load_components(repo)
    assert set(components) >= {"coreferee", "gliner-ner", "gliner-relex", "openie"}
    assert load_services(repo)
