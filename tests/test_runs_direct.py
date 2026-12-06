"""A failed run whose task shipped through a pull request opened outside
no-mistakes (a retry opened directly) needs nobody: the forge's merged or
closed pull requests of the repository are listed, once per repository (gh
faked behind its command-runner seam: nothing reaches a real forge), and a
failed run is settled when one's head branch is a newer retry of its task (the
same branch name once one trailing -v<N> is dropped, a higher N than the
failed run's branch, no suffix counting as 1, and not the branch of any
no-mistakes run)."""

import subprocess
import unittest

from agents_support import FakeFirstmate, FakeHerdr, Rig, config
from runs_support import Clock, FakeGh, FakeNoMistakes, run, run_id, scan

from screenpad_agents.config import Runs as RunsSettings
from screenpad_agents.firstmate import Bearings
from screenpad_agents.fleet import Fleet
from screenpad_agents.forge import RECHECK, Forge, ForgeError
from screenpad_agents.runs import Runs
from screenpad_agents.runscan import read

API = "/repos/api"
REPO = "o/r"
OLD = "https://github.com/o/r/pull/9"  # a run of the repository, to say which it is
SCOUT = [run(3, "fm/map-v2", "failed"), run(2, "fm/map", "failed"), run(1, "fm/old", "completed", OLD)]


class ForgeListTests(unittest.TestCase):
    def forge(self, lists):
        self.gh, self.clock = FakeGh(lists=lists), Clock()
        return Forge(("gh",), run=self.gh, clock=self.clock)

    def test_it_lists_the_head_branches_of_pull_requests_that_are_over(self):
        forge = self.forge({REPO: [("fm/a", "MERGED"), ("fm/b", "CLOSED"), ("fm/c", "OPEN")]})
        self.assertEqual(forge.shipped(REPO), {"fm/a", "fm/b"})
        self.assertEqual(
            self.gh.calls,
            [["gh", "pr", "list", "--repo", REPO, "--state", "all", "--limit", "200", "--json", "headRefName,state"]],
        )

    def test_only_a_repository_on_the_forge_is_asked_about(self):
        forge = self.forge({})
        for bad in ("--help", "o", "o/r/x", "", None, "-o/r"):
            with self.subTest(bad=bad):
                self.assertEqual(forge.shipped(bad), frozenset())
        with self.assertRaises(ForgeError):
            forge.over("--help")
        self.assertEqual(self.gh.calls, [])

    def test_one_query_per_repository_each_recheck(self):
        forge = self.forge({REPO: [("fm/a", "MERGED")], "o/s": []})
        forge.shipped(REPO)
        forge.shipped(REPO)
        forge.shipped("o/s")
        self.assertEqual(self.gh.listed(), [REPO, "o/s"])
        self.clock.now += RECHECK + 1
        self.gh.lists[REPO] = [("fm/a", "MERGED"), ("fm/b", "CLOSED")]
        self.assertEqual(forge.shipped(REPO), {"fm/a", "fm/b"})
        self.assertEqual(self.gh.listed(), [REPO, "o/s", REPO])

    def test_a_forge_that_cannot_be_read_gives_what_was_known(self):
        forge = self.forge({REPO: [("fm/a", "MERGED")]})
        self.assertEqual(forge.shipped(REPO), {"fm/a"})
        for down in (subprocess.TimeoutExpired("gh", 10), FileNotFoundError(2, "gone"), (1, "", "not logged in")):
            with self.subTest(str(down)):
                self.clock.now += RECHECK + 1
                self.gh.lists[REPO] = down
                self.assertEqual(forge.shipped(REPO), {"fm/a"})
        fresh = self.forge({REPO: subprocess.TimeoutExpired("gh", 10)})
        self.assertEqual(fresh.shipped(REPO), frozenset())

    def test_a_dead_forge_is_asked_once_per_recheck_whatever_the_repository(self):
        forge = self.forge({REPO: subprocess.TimeoutExpired("gh", 10), "o/s": [("fm/a", "MERGED")]})
        self.assertEqual(forge.shipped(REPO), frozenset())
        self.assertEqual(forge.shipped("o/s"), frozenset())
        self.assertEqual(self.gh.listed(), [REPO])
        self.clock.now += RECHECK + 1
        self.assertEqual(forge.shipped("o/s"), {"fm/a"})

    def test_an_answer_that_is_no_list_is_not_trusted(self):
        for answer in ((0, '{"a": 1}', ""), (0, "nope", ""), (0, '[1, {"headRefName": 2}, {"state": "MERGED"}]', "")):
            with self.subTest(answer=answer):
                self.assertEqual(self.forge({REPO: answer}).shipped(REPO), frozenset())


class DirectPullRequestTests(unittest.TestCase):
    def read(self, runs, lists, directory=None):
        nm = FakeNoMistakes()
        nm.dirs = {API: (API, "main", None)}
        nm.runs = {API: runs}
        self.gh = FakeGh(lists=lists)
        return read(nm, [API], forge=Forge(run=self.gh))

    def fleet(self):
        f = Fleet("lab", True)
        f.set_agents([])
        f.set_bearings(Bearings(0, False, {}, {}))
        return f

    def needs(self, found):
        board = Runs()
        board.set_scan(found)
        views = board.views(self.fleet())
        return {v.run.id: v.attention for v in views[API]}, board.counts(views)

    def test_a_retry_merged_by_a_direct_pull_request_settles_the_failures_of_its_task(self):
        found = self.read(SCOUT, {REPO: [("fm/map-v3", "MERGED")]})
        attention, counts = self.needs(found)
        self.assertEqual(attention, {run_id(3): False, run_id(2): False, run_id(1): False})
        self.assertEqual(counts, (0, 0, 0))
        self.assertEqual(self.gh.listed(), [REPO])

    def test_a_closed_pull_request_of_a_newer_retry_settles_it_too(self):
        _, counts = self.needs(self.read(SCOUT, {REPO: [("fm/map-v3", "CLOSED")]}))
        self.assertEqual(counts, (0, 0, 0))

    def test_a_pull_request_of_a_branch_no_mistakes_ran_settles_nothing(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state):
                attention, counts = self.needs(self.read(SCOUT, {REPO: [("fm/map", state)]}))
                self.assertEqual((attention[run_id(3)], attention[run_id(2)]), (True, True))
                self.assertEqual(counts, (0, 2, 0))
                attention, counts = self.needs(self.read(SCOUT, {REPO: [("fm/map-v2", state)]}))
                self.assertEqual((attention[run_id(3)], attention[run_id(2)]), (True, True))
                self.assertEqual(counts, (0, 2, 0))

    def test_a_failed_newer_retry_whose_pull_request_is_over_settles_nothing(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state):
                p = "https://github.com/o/r/pull/12"
                runs = [run(2, "fm/t-v2", "failed", p), run(1, "fm/t", "failed")]
                self.gh = FakeGh({p: state}, {REPO: [("fm/t-v2", state)]})
                nm = FakeNoMistakes()
                nm.dirs = {API: (API, "main", None)}
                nm.runs = {API: runs}
                attention, counts = self.needs(read(nm, [API], forge=Forge(run=self.gh)))
                self.assertEqual((attention[run_id(2)], attention[run_id(1)]), (False, True))
                self.assertEqual(counts, (0, 1, 0))

    def test_a_merged_branch_reused_or_of_an_older_run_still_needs_you(self):
        runs = [run(3, "fm/x", "failed"), run(2, "fm/x-v4", "failed"), run(1, "fm/old", "completed", OLD)]
        attention, counts = self.needs(self.read(runs, {REPO: [("fm/x-v4", "MERGED"), ("fm/x", "MERGED")]}))
        self.assertEqual((attention[run_id(3)], attention[run_id(2)]), (True, True))
        self.assertEqual(counts, (0, 2, 0))

    def test_an_open_pull_request_or_none_keeps_the_failures_needing_you(self):
        for name, lists in (("open", {REPO: [("fm/map-v3", "OPEN")]}), ("none", {REPO: []})):
            with self.subTest(name):
                attention, counts = self.needs(self.read(SCOUT, lists))
                self.assertEqual((attention[run_id(3)], attention[run_id(2)]), (True, True))
                self.assertEqual(counts, (0, 2, 0))

    def test_names_that_only_look_alike_are_not_the_task(self):
        others = [
            (b, "MERGED") for b in ("fm/map2", "fm/map-v2-x", "fm/mapx", "fm/maps-v3", "feature/map-v3", "map-v3")
        ]
        _, counts = self.needs(self.read(SCOUT, {REPO: others}))
        self.assertEqual(counts, (0, 2, 0))

    def test_an_unreadable_forge_keeps_the_failures_needing_you(self):
        for down in (subprocess.TimeoutExpired("gh", 10), FileNotFoundError(2, "gone"), (1, "", "not logged in")):
            with self.subTest(str(down)):
                found = self.read(SCOUT, {REPO: down})
                self.assertEqual(self.needs(found)[1], (0, 2, 0))
                self.assertEqual(found.shipped, frozenset())

    def test_only_a_failure_still_needing_you_is_looked_up_and_only_in_its_own_repository(self):
        self.read([run(2, "fm/ok", "completed", OLD), run(1, "fm/old", "failed", OLD)], {})
        self.assertEqual(self.gh.listed(), [REPO])  # the failure's own pull request is not over
        self.read([run(1, "fm/ok", "completed", OLD)], {})
        self.assertEqual(self.gh.listed(), [])  # nothing failed
        self.read([run(1, "fm/bare", "failed")], {REPO: [("fm/bare", "MERGED")]})
        self.assertEqual(self.gh.listed(), [])  # no run says which repository it is
        self.read([run(2, "fm/x", "failed", OLD), run(1, "fm/y", "completed")], {})
        self.assertEqual(self.gh.views(), [OLD])
        self.assertEqual(self.gh.listed(), [REPO])

    def test_a_failure_settled_by_a_run_is_not_looked_up(self):
        self.gh = FakeGh({OLD: "MERGED"}, {})
        nm = FakeNoMistakes()
        nm.dirs = {API: (API, "main", None)}
        nm.runs = {API: [run(1, "fm/x", "failed", OLD)]}
        found = read(nm, [API], forge=Forge(run=self.gh))
        self.assertEqual(found.settled, {OLD})
        self.assertEqual(self.gh.listed(), [])

    def test_a_task_shipped_in_one_project_does_not_settle_another(self):
        board = Runs()
        board.set_scan(scan([(API, [run(1, "fm/map", "failed")]), ("/repos/web", [run(2, "fm/map", "failed")])]))
        self.assertEqual(board.counts(board.views(self.fleet())), (0, 2, 0))
        board.set_scan(
            scan(
                [(API, [run(1, "fm/map", "failed")]), ("/repos/web", [run(2, "fm/map", "failed")])],
                shipped={(API, "fm/map-v2")},
            )
        )
        self.assertEqual(board.counts(board.views(self.fleet())), (0, 1, 0))

    def test_the_loop_stops_counting_a_failure_shipped_directly(self):
        nm = FakeNoMistakes()
        nm.dirs = {API: (API, "main", None)}
        nm.runs = {API: SCOUT}
        asked = []

        class Direct:
            def settled(self, urls):
                return set()

            def shipped(self, repo):
                asked.append(repo)
                return {"fm/map-v3"}

        cfg = config(herdr_poll=0.05)
        cfg.runs = RunsSettings([API], False, poll=0.05, idle=60.0)
        rig = Rig(self, FakeHerdr([]), FakeFirstmate(), cfg=cfg, nomistakes=nm, forge=Direct())
        rig.until(lambda: "runs" in rig.apps.provided() and asked)
        rig.until(lambda: rig.apps.provided()["runs"]["text"] == "none active")
        self.assertNotIn("badge", rig.apps.provided()["runs"])
        self.assertEqual(asked[0], REPO)


if __name__ == "__main__":
    unittest.main()
