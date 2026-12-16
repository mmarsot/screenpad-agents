"""One read of a machine's no-mistakes projects and copies: a runs.Scan.

runwatch.py reads this machine with it and remotewatch.py a remote one
(over ssh): the same read-only commands (nomistakes.py), whichever client
runs them. In every directory (the configured repos, firstmate's clones
and its tasks' worktrees) no-mistakes names the repository (axi), and in
every copy (those, and the Herdr agents' cwds) it resolves the current
branch's run (axi status); each active run is then read in detail
(axi status --run). The pull request of the newest failed run of a branch
is looked up on the forge (forge.py), to tell a failure that merged anyway,
and so are the pull requests of the retries of its task that passed since.
"""

import contextlib
import os

from . import runmodel as model
from .common import pr_repo
from .nomistakes import NoMistakesError, NotARepo, Unreachable

UNGATED = contextlib.nullcontext()


def read(
    client,
    configured=(),
    clones=(),
    worktrees=(),
    cwds=(),
    machine=None,
    tasks=None,
    real=os.path.realpath,
    forge=None,
    gate=UNGATED,
):
    """A Scan of client's projects: configured repos (shown even when
    unreadable), then clones and worktrees; copies are the configured repos,
    worktrees and cwds with a run. machine tags the projects and copies of a
    remote machine, tasks gives its worktrees' task ids by path, and real
    resolves a path (a remote machine's are not this machine's to resolve).
    forge (forge.Forge) says which pull requests of each branch's newest
    failed run are merged or closed already (Scan.settled); None asks none.
    gate is held around each no-mistakes call (this machine's: common.heavy_read).
    NoMistakesError when no project could be read at all; Unreachable at
    once when the machine cannot be reached."""
    configured, worktrees = list(configured), list(worktrees)
    projects: dict = {}
    seen, errors = set(), []
    for d in configured + list(clones) + worktrees:
        resolved = real(d)
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            with gate:
                repo, listed = client.listing(d)
        except Unreachable:
            raise
        except NoMistakesError as e:
            if not isinstance(e, NotARepo):
                errors.append(str(e))
            if d in configured:
                projects.setdefault(resolved, model.Project(resolved, error=str(e), machine=machine))
            continue
        projects.setdefault(repo, model.Project(repo, listed, machine=machine))
    if errors and not any(p.error is None for p in projects.values()):
        raise NoMistakesError(errors[0])
    copies, looked = [], set()
    for d in configured + worktrees + list(cwds):
        resolved = real(d)
        if resolved in looked:
            continue
        looked.add(resolved)
        try:
            with gate:
                branch, run_id = client.current(d)
        except Unreachable:
            raise
        except NoMistakesError:
            continue
        if run_id is not None:
            copies.append(model.Copy(resolved, branch, run_id, machine, (tasks or {}).get(resolved)))
    details = {}
    for p in projects.values():
        for r in p.runs:
            if r.active:
                try:
                    with gate:
                        details[r.id] = client.detail(r.id)
                except Unreachable:
                    raise
                except NoMistakesError:
                    pass
    settled = _settled(forge, projects.values())
    return model.Scan(projects.values(), copies, details, settled, _shipped(forge, projects.values(), settled))


def _settled(forge, projects):
    """The pull requests that the forge says are over (merged or closed):
    those of each branch's newest run, when it failed, and of the retries
    that passed after it (runmodel.settled_urls)."""
    if forge is None:
        return ()
    urls = [u for p in projects for u in model.settled_urls(p.runs)]  # runs newest first, as no-mistakes lists them
    return forge.settled(urls) if urls else ()


def _shipped(forge, projects, settled):
    """{(project key, head branch)} of the merged or closed pull requests in
    the project's repository that are a newer retry (runmodel.newer_retry)
    of a failed run still needing you: opened outside no-mistakes, so no run
    of it settles the failure. The repository is the one the project's runs'
    pull requests are in; one query for each (a project none of whose runs
    has a pull request is not asked about)."""
    out = set()
    for p in projects:
        failed = []
        newest = set()
        for i, r in enumerate(p.runs):
            if r.branch not in newest and r.status == "failed" and not model.is_settled(p.runs, i, settled):
                failed.append(i)
            newest.add(r.branch)
        repo = next((pr_repo(r.pr) for r in p.runs if pr_repo(r.pr)), None)
        if forge is None or not failed or repo is None:
            continue
        out |= {(p.key, b) for b in forge.shipped(repo) if any(model.newer_retry(p.runs, i, b) for i in failed)}
    return out
