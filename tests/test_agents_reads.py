"""The app's background reads run one at a time (common.heavy_read), and what
a tap asks for never waits for the gate.

The user unit caps the app's memory, and a no-mistakes call, gh, quota-axi
(a Node program) and firstmate's reader all count against it: started together
they went over the cap and the kernel killed the app, again and again. Every
command here is a stand-in that only measures how many are running at once;
nothing reaches a real tool."""

import subprocess
import threading
import time
import unittest
from types import SimpleNamespace

from agents_support import FakeFirstmate, FakeHerdr, Rig, config
from runs_support import FakeNoMistakes, detail, run, run_id

from screenpad_agents import runcard
from screenpad_agents.common import heavy_read
from screenpad_agents.config import Runs as RunsSettings
from screenpad_agents.config import Usage as UsageSettings
from screenpad_agents.firstmate import Firstmate
from screenpad_agents.forge import Forge
from screenpad_agents.herdr import Agent
from screenpad_agents.runs import widget_id
from screenpad_agents.runwatch import RunsWatch
from screenpad_agents.usagewatch import UsageWatch

# An executable file, standing in for firstmate's fm-bearings-board.sh (never run: Probe answers).
BOARD = "/bin/true"
API = "/repos/api"
PR = "https://github.com/o/r/pull/1"


class Probe:
    """A stand-in for subprocess.run that counts the calls running at once."""

    def __init__(self, error=None):
        self.error, self.running, self.peak = error, 0, 0
        self.commands: list = []
        self._lock = threading.Lock()

    def __call__(self, argv, **kwargs):
        if argv[0] == BOARD:  # firstmate's board path: cheap, and answered
            return SimpleNamespace(stdout="/fm/.lavish/board.html\n", stderr="", returncode=0)
        with self._lock:
            self.running += 1
            self.commands.append(argv[0])
            self.peak = max(self.peak, self.running)
        try:
            time.sleep(0.02)
            if self.error is not None:
                raise self.error
            return SimpleNamespace(stdout="", stderr="", returncode=1)
        finally:
            with self._lock:
                self.running -= 1


class ProbedNoMistakes(FakeNoMistakes):
    """no-mistakes with one active run, each call of the scan's counted by a Probe."""

    def __init__(self, probe):
        super().__init__()
        self.probe = probe
        self.dirs = {API: (API, "fm/fix", run_id(2))}
        self.runs = {API: [run(2, "fm/fix", "running", PR)]}
        self.details = {run_id(2): detail(2, "fm/fix", at="ci")}

    def _dir(self, what, directory):
        self.probe([what])
        return super()._dir(what, directory)

    def detail(self, rid):
        self.probe(["detail"])
        return super().detail(rid)

    def findings(self, rid, step):
        self.probe(["findings"])
        return super().findings(rid, step)


def attempt(call):
    try:
        call()
    except Exception:  # the stand-ins print nothing: only how many ran at once is measured
        pass


def together(calls):
    threads = [threading.Thread(target=attempt, args=(call,)) for call in calls]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)


class BackgroundReadTests(unittest.TestCase):
    def test_no_two_background_reads_run_together_however_many_threads_ask(self):
        probe = Probe()
        scans = RunsWatch(RunsSettings([API], False), ProbedNoMistakes(probe), None, None)
        usage = UsageWatch(UsageSettings(), lambda *item: None, run=probe)
        forge = Forge(("gh",), run=probe)
        together([scans.scan, usage.read, lambda: forge.state(PR)] * 4)
        self.assertEqual((len(probe.commands), probe.peak), ((3 + 1 + 1) * 4, 1))

    def test_the_reread_of_an_open_card_takes_its_turn_too(self):
        probe = Probe()
        nm = ProbedNoMistakes(probe)
        nm.details = {run_id(2): detail(2, "fm/fix", at="review", findings=1)}
        watch = RunsWatch(RunsSettings([API], False, poll=0.01, idle=0.01), nm, None, lambda *item: None)
        usage = UsageWatch(UsageSettings(), lambda *item: None, run=probe)
        thread = threading.Thread(target=watch.worker, daemon=True)
        thread.start()
        watch._jobs.put(("watch", run_id(2)))
        watch.showing(True)
        end = time.monotonic() + 5
        while probe.commands.count("findings") < 3 and time.monotonic() < end:
            attempt(usage.read)
            time.sleep(0.005)
        watch.stop()
        thread.join(3)
        self.assertGreaterEqual(probe.commands.count("findings"), 3)
        self.assertEqual(probe.peak, 1)

    def test_a_read_that_times_out_or_fails_hands_the_gate_on(self):
        for error in (subprocess.TimeoutExpired("quota-axi", 1), OSError(2, "gone")):
            probe = Probe(error)
            usage = UsageWatch(UsageSettings(), lambda *item: None, run=probe)
            for _ in range(2):
                attempt(usage.read)
            self.assertEqual(len(probe.commands), 2)
        self.assertTrue(heavy_read.acquire(timeout=1))
        heavy_read.release()


class SlowCards(FakeNoMistakes):
    """no-mistakes whose card reads last until release, counted while running."""

    def __init__(self):
        super().__init__()
        self.details = {run_id(n): detail(n, "fm/fix", at="ci") for n in (2, 3)}
        self.release = threading.Event()
        self.running, self.peak = 0, 0

    def detail(self, rid):
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        self.release.wait(5)
        with self.lock:
            self.running -= 1
        return super().detail(rid)


class CardReadTests(unittest.TestCase):
    def test_reopening_cards_while_a_read_is_slow_starts_no_second_read(self):
        nm, posted = SlowCards(), []
        watch = RunsWatch(RunsSettings([API], False), nm, None, lambda *item: posted.append(item))
        for _ in range(10):
            watch._watch_card(run_id(2))
            watch._watch_card(None)
        watch._watch_card(run_id(3))
        time.sleep(0.1)
        nm.release.set()
        end = time.monotonic() + 3
        while run_id(3) not in [item[1] for item in posted] and time.monotonic() < end:
            time.sleep(0.01)
        # the card left open is read once the slow one ends
        self.assertEqual(([item[1] for item in posted], nm.peak), ([run_id(2), run_id(3)], 1))


class HeldGateTests(unittest.TestCase):
    """The gate held, as by a quota-axi that stalls."""

    def test_the_periodic_reader_waits_and_a_tap_reads_at_once(self):
        firstmate = FakeFirstmate()
        with heavy_read:
            rig = Rig(self, FakeHerdr(), firstmate)
            rig.turn(30)
            self.assertEqual(firstmate.reads, 0)
            rig.app.refresh_calls()
            rig.until(lambda: firstmate.reads == 1)

    def test_the_periodic_reader_reads_once_the_gate_is_free(self):
        firstmate = FakeFirstmate()
        with heavy_read:
            rig = Rig(self, FakeHerdr(), firstmate)
            rig.turn(5)
        rig.until(lambda: firstmate.reads == 1)

    def test_a_board_look_and_an_interrupt_queued_behind_it_do_not_wait(self):
        probe = Probe()
        firstmate = Firstmate("/fm", "/fm/bin/reader", "/fm/bin/control", run=probe, board=BOARD)
        with heavy_read:
            rig = Rig(self, FakeHerdr(), firstmate)
            rig.app.board.look()
            rig.app._control.put(("interrupt", "w1:p1", "fix-api"))
            rig.until(lambda: "/fm/bin/control" in probe.commands)
            acted = [c for c in probe.commands if c != "/fm/bin/reader"]  # the look also reads firstmate again
            self.assertEqual(acted, ["lavish-axi", "/fm/bin/control"])

    def test_a_runs_card_and_open_pr_do_not_wait_for_a_scan_that_does(self):
        nm = ProbedNoMistakes(Probe())
        cfg = config(herdr_poll=0.05)
        cfg.runs = RunsSettings([API], False, poll=0.05, idle=0.05)
        opened: list = []
        rig = Rig(
            self,
            FakeHerdr([Agent("w1:p1", "claude", "working", API)]),
            FakeFirstmate(),
            cfg=cfg,
            nomistakes=nm,
            opener=opened.append,
        )

        def widget(wid):
            page = rig.apps.pages.get("runs")
            return next((w.look for w in page.widgets if w.id == wid), {}) if page else {}

        def cell():
            page = rig.apps.pages.get("runs")
            return next((w.id for w in page.widgets if w.look.get("label") == "api"), None) if page else None

        rig.until(lambda: cell() is not None)
        rig.apps.press(rig.client(), "runs", cell(), "tap")
        rig.until(lambda: widget(widget_id("run.", run_id(2))) != {})
        with heavy_read:
            rig.turn(20)  # the next scan is now waiting for its turn
            rig.apps.press(rig.client(), "runs", widget_id("run.", run_id(2)), "tap")
            rig.until(lambda: widget(runcard.PR).get("label") == "Open PR #1")
            rig.until(lambda: ("detail", run_id(2)) in nm.calls[-1:])
            rig.apps.press(rig.client(), "runs", runcard.PR, "tap")
            rig.until(lambda: opened == [PR])

    def test_the_usage_viewer_opens_while_its_read_waits(self):
        launched: list = []
        usage = UsageWatch(UsageSettings(), lambda *item: None, run=Probe(), launcher=launched.append)
        thread = threading.Thread(target=usage.worker, daemon=True)
        with heavy_read:
            thread.start()
            usage.showing(True)
            usage.open_view()
            end = time.monotonic() + 3
            while not launched and time.monotonic() < end:
                time.sleep(0.01)
            self.assertEqual(len(launched), 1)
        usage.stop()
        thread.join(3)


if __name__ == "__main__":
    unittest.main()
