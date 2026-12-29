"""Command line for the runner: ``forge <command>``.

    forge run --trial TRIAL [--docs A,B]   every stage, then assertions and a report
    forge graph --trial TRIAL              a finished trial's canonical graph files
    forge warmup [--image IMAGE]           each job image once, with a network
    forge services up|stop|status NAME     the operator's service lifecycle
    forge images [NAME]                    build the catalog's image recipes
    forge index                            regenerate trials/index.json

The exit code is 0 when everything worked, 1 when something was recorded as
failed (the run went on), and 2 when the forge could not start at all: a bad
invocation, a broken trial file, a missing service.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from forge.component import load_components
from forge.docker import Docker, execute, host_user
from forge.errors import HarnessError
from forge.graph import build_graph
from forge.paths import Repo
from forge.run import build_index, run_trial
from forge.service import (
    load_service,
    service_status,
    start_service,
    stop_service,
)
from forge.stage import StageOptions
from forge.trial import load_trial
from forge.warmup import warm_up

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def _log(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def _comma_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root", default=".", help="repository root (default: the working directory)"
    )


def _trial(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--trial", required=True, metavar="NAME", help="trials/<NAME>/trial.yaml")
    parser.add_argument(
        "--docs",
        type=_comma_list,
        default=None,
        metavar="A,B",
        help="only these documents (default: every document of the trial's corpus)",
    )


def _gpus(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--gpus", action="store_true", help="pass --gpus all to job containers")


def _timeout(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--job-timeout",
        type=float,
        default=3600.0,
        metavar="SECONDS",
        help="limit for one stage invocation (0: none)",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=300.0,
        metavar="SECONDS",
        help="limit for one health probe of a service",
    )
    parser.add_argument(
        "--user",
        default=host_user(),
        metavar="UID:GID",
        help="the user a job container runs as (default: this user)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forge", description="Run knowledge-graph construction trials."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = commands.add_parser(
        "run", help="every stage of a trial, then assertions, a report and a summary"
    )
    _root(run)
    _trial(run)
    _gpus(run)
    run.add_argument(
        "--no-cache", action="store_true", help="run every stage again and replace its output"
    )
    _timeout(run)
    run.set_defaults(func=_run)

    warm = commands.add_parser("warmup", help="run each job image once so weights download")
    _root(warm)
    _gpus(warm)
    warm.add_argument(
        "--image", action="append", default=None, metavar="IMAGE", help="only this image"
    )
    warm.add_argument(
        "--job-timeout",
        type=float,
        default=3600.0,
        metavar="SECONDS",
        help="limit for one container",
    )
    warm.add_argument(
        "--user",
        default=host_user(),
        metavar="UID:GID",
        help="the user the cache volume is handed to and warm-up runs as (default: this user)",
    )
    warm.set_defaults(func=_warmup)

    services = commands.add_parser("services", help="start, stop or inspect a service template")
    _root(services)
    services.add_argument("action", choices=["up", "stop", "status"], help="what to do")
    services.add_argument("name", nargs="?", metavar="NAME", help="services/<NAME>.yaml")
    services.set_defaults(func=_services)

    images = commands.add_parser("images", help="build the image recipes the catalogs name")
    _root(images)
    images.add_argument(
        "--name", action="append", default=None, metavar="IMAGE", help="only this image tag"
    )
    images.set_defaults(func=_images)

    index = commands.add_parser("index", help="regenerate trials/index.json")
    _root(index)
    index.set_defaults(func=_index)

    graph = commands.add_parser(
        "graph", help="a finished trial's canonical entities, triples and graph files"
    )
    _root(graph)
    graph.add_argument("--trial", required=True, metavar="NAME", help="trials/<NAME>/trial.yaml")
    graph.set_defaults(func=_graph)
    return parser


def _options(args: argparse.Namespace, gpus: bool) -> StageOptions:
    return StageOptions(
        gpus=gpus,
        no_cache=getattr(args, "no_cache", False),
        job_timeout=args.job_timeout,
        request_timeout=getattr(args, "request_timeout", 300.0),
        user=getattr(args, "user", None) or host_user(),
    )


def _run(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    trial = load_trial(repo, args.trial)
    gpus = args.gpus or bool(trial.setting("gpus", False))
    return run_trial(repo, args.trial, args.docs, _options(args, gpus), docker, _log)


def _warmup(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    return warm_up(repo, args.image, _options(args, args.gpus), docker, _log)


def _services(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    docker = docker or Docker()
    if args.action == "status":
        for name, state in service_status(repo, docker):
            _log(f"{name:12s} {state}")
        return EXIT_OK
    if not args.name:
        raise HarnessError(f"forge services {args.action} needs a service name")
    template = load_service(repo.service_path(args.name))
    if args.action == "up":
        start_service(repo, template, docker, _log)
        return EXIT_OK
    stop_service(template, docker)
    _log(f"{template.name}: removed {template.container_name}")
    return EXIT_OK


def _build_recipe(image: str, build: str, repo: Repo) -> list[list[str]]:
    """One ``docker build`` for a recipe: root context with ``-f`` when the
    recipe carries a dockerignore (it keeps the root context small), else
    the recipe directory is the context."""
    directory = repo.resolve(build)
    dockerfile = directory / "Dockerfile"
    if not dockerfile.is_file():
        raise HarnessError(f"no Dockerfile in {repo.rel(directory)}; cannot build {image}")
    ignored = (directory / "Dockerfile.dockerignore").is_file() or (
        directory / ".dockerignore"
    ).is_file()
    if ignored:
        return [["docker", "build", "-t", image, "-f", str(dockerfile), str(repo.root)]]
    return [["docker", "build", "-t", image, str(directory)]]


def _images(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    del docker  # builds run through execute(); a test fake is not needed yet
    wanted = set(args.name or [])
    recipes: dict[str, str] = {}
    for component in load_components(repo).values():
        if component.kind == "job" and component.image and component.build:
            recipes.setdefault(component.image, component.build)
    for name in repo.service_names():
        template = load_service(repo.service_path(name))
        if template.build:
            recipes.setdefault(template.image, template.build)
    failures = 0
    for image, build in sorted(recipes.items()):
        if wanted and image not in wanted:
            continue
        for argv in _build_recipe(image, build, repo):
            _log(" ".join(argv))
            done = execute(argv)
            if done.returncode != 0:
                failures += 1
                _log(f"FAIL {image}: {done.stderr.strip()[-400:]}")
    if wanted:
        unknown = sorted(wanted - set(recipes))
        if unknown:
            raise HarnessError(
                f"no recipe builds {', '.join(unknown)}; "
                f"the recipes build {', '.join(sorted(recipes))}"
            )
    return EXIT_FAILED if failures else EXIT_OK


def _index(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    del args, docker
    rows = build_index(repo)
    _log(f"{repo.rel(repo.index_path())}: {len(rows)} trial(s)")
    return EXIT_OK


def _graph(args: argparse.Namespace, repo: Repo, docker: Docker | None) -> int:
    del docker  # the graph command reads stored files; no container runs
    return build_graph(repo, args.trial, _log)


def main(argv: Sequence[str] | None = None, docker: Docker | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    function: Callable[[argparse.Namespace, Repo, Docker | None], int] = args.func
    try:
        return function(args, Repo(args.root), docker)
    except HarnessError as error:
        sys.stderr.write(f"forge: {error}\n")
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
