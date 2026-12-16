"""The app's heavy reads run one at a time (common.heavy_read).

The user unit caps the app's memory, and a no-mistakes call, gh, quota-axi
(a Node program), firstmate's reader and lavish-axi all count against it:
started together they went over the cap and the kernel killed the app, again
and again. Every command here is a stand-in that only measures how many are
running at once; nothing reaches a real tool."""

import functools
import subprocess
import threading
import time
import unittest
from types import SimpleNamespace

import agents_support  # noqa: F401  (puts the checkout and vendor/ on sys.path)

from screenpad_agents.common import HEAVY_READS, heavy_read
from screenpad_agents.config import Usage as UsageSettings
from screenpad_agents.firstmate import Firstmate
from screenpad_agents.forge import Forge
from screenpad_agents.nomistakes import NoMistakes
from screenpad_agents.usagewatch import UsageWatch

# An executable file, standing in for firstmate's fm-bearings-board.sh (never run: Probe answers).
BOARD = "/bin/true"


class Probe:
    """A stand-in for subprocess.run that counts the calls running at once."""

    def __init__(self, error=None):
        self.error, self.running, self.peak, self.calls = error, 0, 0, 0
        self._lock = threading.Lock()

    def __call__(self, argv, **kwargs):
        if argv[0] == BOARD:  # firstmate's board path: cheap, and answered
            return SimpleNamespace(stdout="/fm/.lavish/board.html\n", stderr="", returncode=0)
        with self._lock:
            self.running += 1
            self.calls += 1
            self.peak = max(self.peak, self.running)
        try:
            time.sleep(0.02)
            if self.error is not None:
                raise self.error
            return SimpleNamespace(stdout="", stderr="", returncode=1)
        finally:
            with self._lock:
                self.running -= 1


def attempt(call):
    try:
        call()
    except Exception:  # the stand-ins print nothing: only how many ran at once is measured
        pass


class HeavyReadTests(unittest.TestCase):
    def reads(self, probe):
        """Every heavy read of the app, each as a call that may fail."""
        nm = NoMistakes(["no-mistakes"], run=probe)
        fm = Firstmate("/fm", "/fm/bin/reader", "/fm/bin/control", run=probe, board=BOARD)
        usage = UsageWatch(UsageSettings(), lambda *item: None, run=probe)
        forge = Forge(("gh",), run=probe)
        pr = "https://github.com/o/r/pull/1"
        return [
            lambda: nm.listing("/repo"),
            lambda: nm.current("/repo"),
            lambda: nm.detail("01M6GNTQTCC9X19MXGM8EE4B01"),
            lambda: fm.read(),
            lambda: fm.board_url(),
            lambda: usage.read(),
            lambda: forge.state(pr),
        ]

    def test_the_gate_lets_one_heavy_read_run_at_a_time(self):
        self.assertEqual(HEAVY_READS, 1)

    def test_no_two_heavy_reads_run_together_however_many_threads_ask(self):
        probe = Probe()
        threads = [threading.Thread(target=attempt, args=(call,)) for call in self.reads(probe) * 4]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual((probe.calls, probe.peak), (7 * 4, 1))

    def test_five_no_mistakes_reads_at_once_run_one_after_another(self):
        probe = Probe()
        nm = NoMistakes(["no-mistakes"], run=probe)
        threads = [threading.Thread(target=attempt, args=(lambda: nm.current("/repo"),)) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual((probe.calls, probe.peak), (5, 1))

    def test_a_read_that_times_out_or_fails_hands_the_gate_on(self):
        for error in (subprocess.TimeoutExpired("no-mistakes", 1), OSError(2, "gone")):
            probe = Probe(error)
            nm = NoMistakes(["no-mistakes"], run=probe)
            for _ in range(2):
                attempt(functools.partial(nm.current, "/repo"))
            self.assertEqual(probe.calls, 2)
        self.assertTrue(heavy_read.acquire(timeout=1))
        heavy_read.release()

    def test_a_command_that_acts_does_not_wait_for_a_heavy_read(self):
        probe = Probe()
        fm = Firstmate("/fm", "/fm/bin/reader", "/fm/bin/control", run=probe, board=BOARD)
        done = []
        with heavy_read:  # a heavy read is running now
            t = threading.Thread(target=lambda: (attempt(lambda: fm.interrupt("fix-api")), done.append(1)))
            t.start()
            t.join(2)
            self.assertEqual(done, [1])
        self.assertEqual(probe.calls, 1)


class WaitTests(unittest.TestCase):
    def test_the_reader_waits_for_a_heavy_read(self):
        probe = Probe()
        fm = Firstmate("/fm", "/fm/bin/reader", "/fm/bin/control", run=probe, board=BOARD)
        done = threading.Event()
        with heavy_read:
            t = threading.Thread(target=lambda: (attempt(fm.read), done.set()))
            t.start()
            self.assertFalse(done.wait(0.2))
            self.assertEqual(probe.calls, 0)
        t.join(5)
        self.assertEqual(probe.calls, 1)


if __name__ == "__main__":
    unittest.main()
