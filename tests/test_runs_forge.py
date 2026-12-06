"""Runs that are over: a failed run whose pull request merged or closed anyway
needs nobody, and a run no-mistakes handed off to human reviewers is finished,
not active. The forge client (gh, faked behind its command-runner seam: nothing
reaches a real forge), the scan asking it, the page and tile, and the loop."""

import json
import os
import subprocess
import tempfile
import unittest

from agents_support import FakeFirstmate, FakeHerdr, Rig, config
from runs_support import FakeNoMistakes, run, run_id, scan

from screenpad_agents.config import Runs as RunsSettings
from screenpad_agents.firstmate import Bearings, Review
from screenpad_agents.fleet import Fleet
from screenpad_agents.forge import RECHECK, Forge, ForgeError
from screenpad_agents.nomistakes import Run
from screenpad_agents.runs import Runs
from screenpad_agents.runscan import read

API = "/repos/api"
PR = "https://github.com/o/r/pull/50"
OTHER = "https://github.com/o/r/pull/51"


class FakeGh:
    """The stand-in for subprocess.run that gh goes through: answers for
    each pull request URL (a state, or an exception), records every argv."""

    def __init__(self, states=None):
        self.states, self.calls = dict(states or {}), []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        answer = self.states.get(argv[3], "OPEN")
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):  # (exit code, stdout, stderr)
            return subprocess.CompletedProcess(argv, *answer)
        return subprocess.CompletedProcess(argv, 0, json.dumps({"state": answer}), "")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ForgeTests(unittest.TestCase):
    def forge(self, states=None, **kwargs):
        self.gh, self.clock = FakeGh(states), Clock()
        return Forge(("gh",), run=self.gh, clock=self.clock, **kwargs)

    def test_it_asks_gh_only_for_a_pull_request_s_state(self):
        forge = self.forge({PR: "MERGED"})
        self.assertEqual(forge.state(PR), "MERGED")
        self.assertEqual(self.gh.calls, [["gh", "pr", "view", PR, "--json", "state"]])

    def test_a_merged_or_closed_pull_request_is_settled_an_open_one_is_not(self):
        forge = self.forge({PR: "MERGED", OTHER: "OPEN", "https://github.com/o/r/pull/52": "CLOSED"})
        self.assertEqual(
            forge.settled([PR, OTHER, "https://github.com/o/r/pull/52"]), {PR, "https://github.com/o/r/pull/52"}
        )

    def test_only_a_pull_request_on_the_forge_is_asked_about(self):
        forge = self.forge()
        for bad in ("https://gitlab.com/o/r/pull/1", "http://github.com/o/r/pull/1", "--help", "", None):
            with self.subTest(bad=bad):
                self.assertEqual(forge.settled([bad]), set())
        with self.assertRaises(ForgeError):
            forge.state("--help")
        self.assertEqual(self.gh.calls, [])

    def test_a_settled_pull_request_is_remembered_and_an_open_one_asked_again_later(self):
        forge = self.forge({PR: "MERGED", OTHER: "OPEN"})
        forge.settled([PR, OTHER])
        forge.settled([PR, OTHER])
        self.assertEqual([c[3] for c in self.gh.calls], [PR, OTHER])
        self.clock.now += RECHECK - 1
        forge.settled([PR, OTHER])
        self.assertEqual(len(self.gh.calls), 2)
        self.clock.now += 2
        self.gh.states[OTHER] = "MERGED"
        self.assertEqual(forge.settled([PR, OTHER]), {PR, OTHER})
        self.assertEqual([c[3] for c in self.gh.calls], [PR, OTHER, OTHER])
        forge.settled([PR, OTHER])
        self.assertEqual(len(self.gh.calls), 3)  # both settled now: never asked again

    def test_a_pull_request_that_cannot_be_read_is_not_settled(self):
        failures = {
            "exit": (1, "", "gh: not logged in\nrun gh auth login"),
            "mute": (1, "", ""),
            "garbled": (0, "no json", ""),
            "no state": (0, '{"title": "x"}', ""),
            "not an object": (0, "[1]", ""),
            "gone": FileNotFoundError(2, "No such file or directory"),
            "slow": subprocess.TimeoutExpired("gh", 1),
        }
        for name, answer in failures.items():
            with self.subTest(name):
                forge = self.forge({PR: answer})
                self.assertEqual(forge.settled([PR]), set())
        with self.assertRaisesRegex(ForgeError, "run gh auth login"):
            self.forge({PR: failures["exit"]}).state(PR)
        with self.assertRaisesRegex(ForgeError, "no answer in"):
            self.forge({PR: failures["slow"]}, timeout=1).state(PR)

    def test_a_dead_forge_costs_one_call_per_recheck_however_many_reads(self):
        third = "https://github.com/o/r/pull/52"
        for down in (subprocess.TimeoutExpired("gh", 10), FileNotFoundError(2, "No such file or directory")):
            with self.subTest(type(down).__name__):
                forge = self.forge({PR: down, OTHER: "MERGED", third: "MERGED"})
                for _ in range(5):
                    self.assertEqual(forge.settled([PR, OTHER, third]), set())
                    self.clock.now += RECHECK / 10
                self.assertEqual(len(self.gh.calls), 1)
                # Once RECHECK has passed the forge, back up, is asked again.
                self.clock.now += RECHECK
                self.gh.states[PR] = "OPEN"
                self.assertEqual(forge.settled([PR, OTHER, third]), {OTHER, third})
                self.assertEqual([c[3] for c in self.gh.calls], [PR, PR, OTHER, third])

    def test_a_pull_request_gh_refuses_does_not_keep_the_others_unread(self):
        forge = self.forge({PR: (1, "", "GraphQL: Could not resolve to a Repository"), OTHER: "MERGED"})
        self.assertEqual(forge.settled([PR, OTHER]), {OTHER})
        self.assertEqual(forge.settled([PR, OTHER]), {OTHER})
        self.assertEqual([c[3] for c in self.gh.calls], [PR, OTHER])

    def test_remembered_answers_are_still_given_while_the_forge_is_down(self):
        forge = self.forge({PR: "MERGED", OTHER: subprocess.TimeoutExpired("gh", 10)})
        self.assertEqual(forge.settled([PR]), {PR})
        self.assertEqual(forge.settled([OTHER, PR]), {PR})
        self.assertEqual([c[3] for c in self.gh.calls], [PR, OTHER])


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.nm = FakeNoMistakes()
        self.nm.dirs = {API: (API, "main", None)}
        self.nm.runs = {
            API: [
                run(6, "fm/new", "failed", PR),
                run(5, "fm/new", "failed", OTHER),  # older than the newest of its branch
                run(4, "fm/fine", "completed", "https://github.com/o/r/pull/60"),
                run(3, "fm/bare", "failed"),  # no pull request
                run(2, "fm/two", "failed", "https://github.com/o/r/pull/61"),
                run(1, "fm/two", "completed", "https://github.com/o/r/pull/62"),
            ]
        }
        self.gh = FakeGh({PR: "MERGED"})

    def test_the_newest_failed_run_of_each_branch_with_a_pull_request_is_asked_about(self):
        found = read(self.nm, [API], forge=Forge(run=self.gh))
        self.assertEqual(found.settled, {PR})
        self.assertEqual(sorted(c[3] for c in self.gh.calls), [PR, "https://github.com/o/r/pull/61"])

    def test_without_a_forge_nothing_is_asked_and_nothing_is_settled(self):
        found = read(self.nm, [API])
        self.assertEqual(found.settled, frozenset())
        self.assertEqual(self.gh.calls, [])

    def test_a_forge_that_fails_leaves_the_scan_whole(self):
        self.gh.states = {PR: (1, "", "down")}
        found = read(self.nm, [API], forge=Forge(run=self.gh))
        self.assertEqual(found.settled, frozenset())
        self.assertEqual([p.repo for p in found.projects], [API])


class RetryScanTests(unittest.TestCase):
    def read(self, runs, states):
        nm = FakeNoMistakes()
        nm.dirs = {API: (API, "main", None)}
        nm.runs = {API: runs}
        self.gh = FakeGh(states)
        return read(nm, [API], forge=Forge(run=self.gh))

    def test_a_passed_retry_s_pull_request_is_asked_about_beside_the_failure_s(self):
        found = self.read(
            [
                run(3, "fm/t-v2", "completed", OTHER),
                run(2, "fm/other", "completed", "https://github.com/o/r/pull/9"),
                run(1, "fm/t", "failed"),
            ],
            {OTHER: "MERGED"},
        )
        self.assertEqual(found.settled, {OTHER})
        self.assertEqual([c[3] for c in self.gh.calls], [OTHER])  # nothing for the unrelated branch

    def test_a_retry_still_failed_or_older_is_not_asked_about(self):
        found = self.read(
            [run(3, "fm/t-v2", "failed", OTHER), run(2, "fm/t", "failed"), run(1, "fm/t-v3", "completed", PR)],
            {OTHER: "MERGED", PR: "MERGED"},
        )
        self.assertEqual(found.settled, {OTHER})  # the failed -v2 run's own pull request, not the older retry's
        self.assertEqual([c[3] for c in self.gh.calls], [OTHER])


class RetryPageTests(unittest.TestCase):
    def needs(self, runs, settled):
        f = Fleet("lab", True)
        f.set_agents([])
        f.set_bearings(Bearings(0, False, {}, {}))
        b = Runs()
        b.set_scan(scan([(API, runs)], settled=settled))
        views = b.views(f)
        return {v.run.id: v.attention for v in views[API]}, b.counts(views)

    def test_a_failure_redone_on_a_retry_branch_whose_pull_request_is_over_needs_nobody(self):
        for retry in ("fm/t-v2", "fm/t-v3"):
            with self.subTest(retry):
                attention, counts = self.needs([run(2, retry, "completed", PR), run(1, "fm/t", "failed")], {PR})
                self.assertFalse(attention[run_id(1)])
                self.assertEqual(counts, (0, 0, 0))
        attention, _ = self.needs(
            [run(3, "fm/t-v3", "completed", PR), run(2, "fm/t-v2", "failed"), run(1, "fm/t", "failed")], {PR}
        )
        self.assertEqual(attention, {run_id(3): False, run_id(2): False, run_id(1): False})

    def test_a_retry_still_open_or_failed_keeps_the_failure_needing_you(self):
        for name, runs, settled in (
            ("open", [run(2, "fm/t-v2", "completed", PR), run(1, "fm/t", "failed")], set()),
            ("failed", [run(2, "fm/t-v2", "failed", PR), run(1, "fm/t", "failed")], {PR}),
            ("running", [run(2, "fm/t-v2", "running", PR), run(1, "fm/t", "failed")], {PR}),
        ):
            with self.subTest(name):
                attention, _ = self.needs(runs, settled)
                self.assertTrue(attention[run_id(1)])

    def test_a_retry_older_than_the_failure_does_not_settle_it(self):
        attention, _ = self.needs([run(2, "fm/t", "failed"), run(1, "fm/t-v2", "completed", PR)], {PR})
        self.assertTrue(attention[run_id(2)])

    def test_branches_that_only_look_alike_are_not_one_task(self):
        for other in ("fm/t2", "fm/t-v2-x", "fm/t-vx", "fm/tt-v2", "fm/t-v2-v3", "feature/t-v2"):
            with self.subTest(other):
                attention, _ = self.needs([run(2, other, "completed", PR), run(1, "fm/t", "failed")], {PR})
                self.assertTrue(attention[run_id(1)])

    def test_the_retry_may_be_the_one_without_a_suffix(self):
        attention, _ = self.needs([run(2, "fm/t", "completed", PR), run(1, "fm/t-v2", "failed")], {PR})
        self.assertFalse(attention[run_id(1)])


class PageTests(unittest.TestCase):
    def fleet(self):
        f = Fleet("lab", True)
        f.set_agents([])
        f.set_bearings(Bearings(0, False, {}, {}))
        return f

    def board(self, runs, settled=(), details=()):
        b = Runs()
        b.set_scan(scan([(API, runs)], settled=settled, details=details))
        return b

    def test_a_failed_run_whose_pull_request_is_over_does_not_need_you(self):
        f = self.fleet()
        runs = [run(2, "fm/moved", "failed", PR), run(1, "fm/open", "failed", OTHER)]
        b = self.board(runs, settled={PR})
        views = {v.run.id: v for v in b.views(f)[API]}
        self.assertFalse(views[run_id(2)].attention)
        self.assertEqual(views[run_id(2)].tone(), "neutral")
        self.assertTrue(views[run_id(1)].attention)
        self.assertEqual(b.counts(b.views(f)), (0, 1, 0))
        self.assertEqual(b.tile(b.views(f))["text"], "none active · 1 needs you")

    def test_without_the_forge_s_word_it_still_needs_you(self):
        f = self.fleet()
        for runs in ([run(1, "fm/x", "failed", PR)], [run(1, "fm/x", "failed")]):
            b = self.board(runs, settled={OTHER})
            self.assertEqual(b.counts(b.views(f)), (0, 1, 0))
            self.assertEqual(b.tile(b.views(f))["tone"], "warning")
        b = self.board([run(1, "fm/x", "failed", PR)], settled={PR})
        self.assertEqual(b.counts(b.views(f)), (0, 0, 0))
        self.assertEqual(b.tile(b.views(f))["tone"], "neutral")
        self.assertEqual(b.tile(b.views(f))["text"], "none active")
        self.assertNotIn("badge", b.tile(b.views(f)))

    def test_settled_pull_requests_of_two_machines_are_both_kept(self):
        f = self.fleet()
        b = Runs(machines=["desk"])
        b.set_scan(scan([(API, [run(2, "fm/a", "failed", PR)])], settled={PR}))
        b.set_remote("desk", scan([("/home/x/api", [run(1, "fm/b", "failed", OTHER)])], settled={OTHER}))
        self.assertEqual(b.counts(b.views(f)), (0, 0, 0))


class HandedOffTests(unittest.TestCase):
    def test_handed_off_is_finished_not_active(self):
        self.assertFalse(Run(run_id(1), "fm/x", "handed_off").active)
        for status in ("running", "pending", "awaiting_approval", "fixing"):
            self.assertTrue(Run(run_id(1), "fm/x", status).active, status)
        self.assertFalse(scan([(API, [run(1, "fm/x", "handed_off", PR)])]).active())
        self.assertTrue(scan([(API, [run(1, "fm/x", "running")])]).active())

    def test_a_handed_off_run_is_said_so_and_counts_as_none_active(self):
        f = Fleet("lab", True)
        f.set_agents([])
        f.set_bearings(Bearings(0, False, {}, {}))
        b = Runs()
        b.set_scan(scan([(API, [run(1, "fm/x", "handed_off", PR)])]))
        views = b.views(f)
        self.assertEqual(views[API][0].phrase(), "handed off · PR #50")
        self.assertEqual(b.counts(views), (0, 0, 0))
        self.assertEqual(b.summary(views), "no active run")
        self.assertEqual(views[API][0].tone(), "neutral")

    def test_a_handed_off_run_leaves_a_pull_request_ready_for_the_captain(self):
        copy = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, copy)
        f = Fleet("lab", True)
        f.set_agents([])
        f.set_bearings(Bearings(0, False, {}, {"fix-x": copy}))
        for status, expected in (("handed_off", Review("fix-x", "a4d609fe", PR)), ("cancelled", None)):
            with self.subTest(status):
                b = Runs()
                b.set_scan(scan([(API, [run(1, "fm/x", status, PR)])], copies=[(copy, "fm/x", 1)]))
                view = b.views(f)[API][0]
                self.assertEqual(view.task, "fix-x")
                self.assertEqual(view.review(), expected)


class LoopTests(unittest.TestCase):
    def test_the_page_stops_counting_a_failure_that_merged_and_a_run_handed_off(self):
        nm = FakeNoMistakes()
        nm.dirs = {API: (API, "main", None)}
        nm.runs = {API: [run(2, "fm/moved", "failed", PR), run(1, "fm/shipped", "handed_off", OTHER)]}
        asked = []

        class Merged:
            def settled(self, urls):
                asked.append(list(urls))
                return {PR}

        cfg = config(herdr_poll=0.05)
        cfg.runs = RunsSettings([API], False, poll=0.05, idle=60.0)
        rig = Rig(self, FakeHerdr([]), FakeFirstmate(), cfg=cfg, nomistakes=nm, forge=Merged())

        def text():
            page = rig.apps.pages.get("runs")
            return (
                next((w.look.get("text") for w in page.widgets if w.look.get("label") == "api"), None) if page else None
            )

        rig.until(lambda: text() is not None)
        self.assertEqual(text(), "no active run")
        self.assertEqual(rig.apps.provided()["runs"]["text"], "none active")
        self.assertNotIn("badge", rig.apps.provided()["runs"])
        self.assertEqual(asked[0], [PR])


if __name__ == "__main__":
    unittest.main()
