"""The forge, read only: whether a run's pull request is already over.

A failed run whose pull request was merged or closed anyway (the change
shipped by another route, or was dropped) needs nobody, so the Runs page
asks the forge about the pull request of each branch's newest failed run
(runscan.py) and stops counting those as needing you (runs.Runs.views).

The one command it runs is `gh pr view <url> --json state`, for a URL
pr_url accepts (a pull request on the forge, nothing else); gh answers
`{"state": "OPEN" | "MERGED" | "CLOSED"}`. It runs in the Runs threads, never
on the loop. A pull request that cannot be read (gh missing or not signed
in, the forge down, a timeout) is simply not settled: the run still needs
you, as before. A merged or closed pull request stays so and is remembered;
any other answer, or none, is asked again after RECHECK seconds. When gh
cannot run or gives no answer in time (ForgeDown), the forge is left unasked
for RECHECK seconds (only remembered answers are given meanwhile) so a dead
forge costs one timeout per RECHECK, not one per pull request; gh refusing
one pull request (a deleted repo, no access) leaves only that one unread.
"""

import json
import subprocess
import threading
import time

from .common import FORGE, FORGE_TIMEOUT, pr_url

# What the forge says of a pull request that is over.
SETTLED = ("MERGED", "CLOSED")
# Seconds before a pull request still open, or unreadable, is asked about again.
RECHECK = 300.0
# Answers remembered at most.
MAX_KNOWN = 512


class ForgeError(Exception):
    pass


class ForgeDown(ForgeError):
    """gh could not run, or gave no answer in time."""


class Forge:
    """gh, as a client: command is the program (and any wrapper words)."""

    def __init__(self, command=("gh",), run=subprocess.run, clock=time.monotonic, timeout=FORGE_TIMEOUT):
        self.command, self._run, self.clock, self.timeout = list(command), run, clock, timeout
        self._known: dict = {}  # url: (state or None, when it was read)
        self._lock = threading.Lock()  # this machine's thread and each remote's share one
        self._down_until = None  # after a failure, no one asks the forge before then

    def settled(self, urls):
        """The URLs among urls whose pull request is merged or closed."""
        out = set()
        for url in dict.fromkeys(u for u in urls if pr_url(u)):
            with self._lock:
                known = self._known.get(url)
            if known is not None and (known[0] in SETTLED or self.clock() - known[1] < RECHECK):
                state = known[0]
            elif self._down():
                continue
            else:
                try:
                    state = self.state(url)
                except ForgeDown:
                    state = None
                    with self._lock:
                        self._down_until = self.clock() + RECHECK
                except ForgeError:
                    state = None
                with self._lock:
                    if len(self._known) >= MAX_KNOWN:
                        self._known.clear()
                    self._known[url] = (state, self.clock())
            if state in SETTLED:
                out.add(url)
        return out

    def _down(self):
        with self._lock:
            return self._down_until is not None and self.clock() < self._down_until

    def state(self, url):
        """The pull request's state as the forge says it (OPEN, MERGED or
        CLOSED); ForgeError when it cannot be read, ForgeDown when gh could
        not run or gave no answer in time."""
        if not pr_url(url):
            raise ForgeError("not a pull request on %s: %r" % (FORGE, url))
        argv = self.command + ["pr", "view", url, "--json", "state"]
        try:
            done = self._run(argv, capture_output=True, text=True, timeout=self.timeout, stdin=subprocess.DEVNULL)
        except OSError as e:
            raise ForgeDown("%s: %s" % (self.command[0], e.strerror))
        except subprocess.TimeoutExpired:
            raise ForgeDown("%s gave no answer in %g s" % (self.command[0], self.timeout))
        if done.returncode != 0:
            why = (done.stderr or done.stdout or "").strip().splitlines()
            raise ForgeError("%s pr view: %s" % (self.command[0], why[-1] if why else "exit %d" % done.returncode))
        try:
            state = json.loads(done.stdout or "").get("state")
        except (ValueError, AttributeError):
            raise ForgeError("%s pr view printed no state" % self.command[0])
        if not isinstance(state, str):
            raise ForgeError("%s pr view printed no state" % self.command[0])
        return state.upper()
