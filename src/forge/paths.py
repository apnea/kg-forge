"""Where the runner reads and writes, relative to the repository root.

The layout is ADR-0003: three catalogs (``components/``, ``services/``,
``images/``), two data homes (``schema/``, ``corpus/<name>/``), the workbench
(``trials/<name>/``) and the generated ``out/`` and ``cache/``. The root is
``--root``, the working directory by default, because ``uv run forge`` runs
from the repository root.
"""

from __future__ import annotations

import re
from pathlib import Path

from forge.errors import HarnessError

#: Names of trials, stages and components: file or directory names.
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
#: Directories that make a directory the forge.
ROOT_MARKERS = ("components", "services", "trials")

TRIAL_FILE = "trial.yaml"
SENTENCES_SUFFIX = ".sentences.json"


class Repo:
    """The repository root, and the paths under it."""

    def __init__(self, root: Path | str = ".") -> None:
        self.root = Path(root).resolve()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Repo({str(self.root)!r})"

    def path(self, *parts: str) -> Path:
        """A path under the root. An absolute part is taken as it is."""
        return self.root.joinpath(*parts)

    def resolve(self, value: str) -> Path:
        """A path as a trial file spells it: relative to the root unless
        absolute."""
        path = Path(value)
        return path if path.is_absolute() else self.root / value

    def rel(self, path: Path | str) -> str:
        """A path as printed in messages: relative to the root when inside."""
        path = Path(path)
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def require(self) -> None:
        """Fail unless the root looks like the forge."""
        missing = [name for name in ROOT_MARKERS if not (self.root / name).is_dir()]
        if missing:
            raise HarnessError(
                f"{self.root} is not the kg-forge repository: no "
                + ", ".join(f"'{name}/'" for name in missing)
                + " directory; pass --root"
            )

    # -- trials ------------------------------------------------------------

    def trial_dir(self, name: str) -> Path:
        return self.path("trials", name)

    def trial_path(self, name: str) -> Path:
        return self.trial_dir(name) / TRIAL_FILE

    def trial_names(self) -> list[str]:
        """Trials under ``trials/``: names with a ``trial.yaml``, sorted."""
        root = self.path("trials")
        if not root.is_dir():
            return []
        return sorted(
            path.parent.name
            for path in root.glob(f"*/{TRIAL_FILE}")
            if NAME_RE.match(path.parent.name)
        )

    def results_path(self, trial: str) -> Path:
        return self.trial_dir(trial) / "results" / "summary.json"

    def index_path(self) -> Path:
        return self.path("trials", "index.json")

    # -- catalogs ------------------------------------------------------------

    def component_dirs(self) -> list[Path]:
        """One directory per component, in name order."""
        root = self.path("components")
        if not root.is_dir():
            return []
        return sorted(path for path in root.iterdir() if (path / "component.yaml").is_file())

    def component_code(self, name: str) -> Path:
        return self.path("components", name, "code")

    def service_path(self, name: str) -> Path:
        return self.path("services", f"{name}.yaml")

    def service_names(self) -> list[str]:
        root = self.path("services")
        if not root.is_dir():
            return []
        return sorted(path.stem for path in root.glob("*.yaml") if NAME_RE.match(path.stem))

    # -- data homes ------------------------------------------------------------

    def corpus_path(self, name: str) -> Path:
        return self.path("corpus", name)

    def sentences_path(self, corpus: str, doc_id: str) -> Path:
        return self.corpus_path(corpus) / "sentences" / f"{doc_id}{SENTENCES_SUFFIX}"

    def corpus_doc_ids(self, corpus: str) -> list[str]:
        """Every parsed document of a corpus, by ``doc_id``, sorted."""
        directory = self.corpus_path(corpus) / "sentences"
        if not directory.is_dir():
            return []
        return sorted(
            path.name[: -len(SENTENCES_SUFFIX)]
            for path in directory.glob(f"*{SENTENCES_SUFFIX}")
            if path.is_file()
        )

    # -- generated paths ------------------------------------------------------------

    def out_dir(self, trial: str) -> Path:
        return self.path("out", trial)

    def cache_root(self) -> Path:
        return self.path("cache")
