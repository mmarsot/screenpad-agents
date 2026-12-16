"""The app's loop: Herdr and firstmate called off the loop, the touch bar on it.

Worker threads do the slow calls and hand their results to the loop through
a queue (and a pipe that wakes its select):

- Herdr's: reads the agents every [herdr] poll seconds, and the screen of the
  agent whose card is open; does the jobs the loop gives it (focus a pane,
  send an answer through the guard of screen.py, send an interrupt's keys),
  each followed by a read at once;
- firstmate's: runs its reader every [firstmate] poll seconds (at least 60),
  and again on demand when the Captain's Call tile or widget is tapped; taps
  during a read add one read after it, not one each; only the periodic
  read takes the heavy-read gate (common.heavy_read);
- firstmate's control: interrupts a task's agent through fm-control.sh, which
  takes seconds, so neither reader waits on it, opens the decisions board
  (firstmate.py) when Captain's Call is tapped, asks firstmate for one
  when its card's Request is chosen, and checks for it while the app waits
  for it (boardrequest.py);
- the Runs page's, with [runs]: reads no-mistakes (runwatch.py, where what
  a tap asks for runs in threads of its own);
- the Projects page's and the usage tile's (extras.py): firstmate's settings
  files and the requests for a change, and quota-axi.

The loop keeps the connection to the touch bar through the client library's
Link (retrying every RECONNECT seconds while the daemon is not running or
refuses the app's protocol version), sends the page and tiles when what they
show changed (all of them again after a reconnect), and turns touches into
work for the threads: a tap on an agent's widget opens its card (fleet.py,
card.py), whose buttons focus, interrupt and answer; a tap on the agents tile
focuses the first blocked agent; one on the Captain's Call widget opens its
view in place of the grid (callpage.py), the same as the app's "calls" page:
the calls waiting, and the decisions board's button (boardrequest.py); one on
the calls tile opens the board straight away, one on the bearings tile asks
firstmate to rebuild it unless it is fresh and opens it as soon as it is. Each
reads firstmate again (the panel answers no Captain's Call).
"""

import os
import queue
import select
import subprocess
import sys
import threading
import time

from screenpad_app import Link
from screenpad_app.common import MAX_PAGES

from . import callpage, reviewcall
from . import card as cards
from .boardrequest import BoardRequest
from .common import (
    APP,
    BEARINGS_TILE,
    CALLS_PAGE,
    CALLS_TILE,
    FLEET_TILE,
    LIMITS_PAGE,
    PAGE,
    PROJECTS_PAGE,
    RECONNECT,
    RUNS_PAGE,
    RUNS_TILE,
    USAGE_TILE,
    heavy_read,
)
from .common import why as _why
from .extras import Extras
from .firstmate import FirstmateError
from .fleet import CALLS_WIDGET, Fleet
from .herdrwork import HerdrWorker
from .remotewatch import build
from .reviewrequest import Reviews
from .runs import down_notice
from .runwatch import RunsWatch


class App:
    def __init__(
        self,
        config,
        herdr,
        firstmate,
        socket_path,
        log=None,
        clock=time.monotonic,
        nomistakes=None,
        opener=None,
        launcher=None,
        ssh_run=None,
        usage_run=None,
        usage_launcher=None,
        forge=None,
    ):
        self.config, self.herdr, self.firstmate = config, herdr, firstmate
        self.socket_path, self.clock = socket_path, clock
        self.log = log or (lambda line: print("screenpad-agents: " + line, file=sys.stderr, flush=True))
        self.fleet = Fleet(config.session, firstmate is not None)
        self.runs = None
        if config.runs is not None and nomistakes is not None:
            opens = {"opener": opener} if opener is not None else {}
            opens.update({"launcher": launcher} if launcher is not None else {})
            remotes = build(config.runs, self._post, clock, ssh_run or subprocess.run, forge)
            self.runs = RunsWatch(
                config.runs, nomistakes, config.home, self._post, clock, remotes=remotes, forge=forge, **opens
            )
        self.extras = Extras(config, firstmate, self._post, self.log, self._tell, clock, usage_run, usage_launcher)
        # The touch bar takes MAX_PAGES pages from an app. With firstmate the
        # Agents page is given only with [herdr] agents_page, and then, with
        # every other page on, Captain's Call's own page gives way (its
        # widget is on the Agents page, and the calls tile opens its board).
        self.fleet.agents_page = firstmate is None or config.agents_page
        given = self.fleet.agents_page + (self.runs is not None) + self.extras.pages()
        self.fleet.calls_page = firstmate is None or given + 1 <= MAX_PAGES
        if firstmate is not None and not self.fleet.calls_page:
            self.log(
                "the touch bar takes %d pages from an app: no calls page (Captain's Call is on the Agents page)"
                % MAX_PAGES
            )
        self.stopping = threading.Event()
        self._results: queue.Queue = queue.Queue()
        self._jobs: queue.Queue = queue.Queue()
        self.herdr_worker = HerdrWorker(herdr, self._jobs, self._post, self.stopping, clock, config.herdr_poll)
        self._control: queue.Queue = queue.Queue()
        self._read_firstmate = threading.Event()
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        tiles = self.fleet.tiles() + ([RUNS_TILE] if self.runs else []) + self.extras.tiles()
        self.link = Link(socket_path, APP, tiles, retry=RECONNECT, log=self.log, clock=clock)
        self._threads = []
        self._told = set()
        self._dirty = False
        self.board = BoardRequest(firstmate, self._control, self._post, self.log, self.refresh_calls, clock)
        self.fleet.board = self.board.board
        self.reviews = Reviews(firstmate, self._control, self._post, self.log)
        self.fleet.reviews = self.reviews

    # --- the worker threads ------------------------------------------------

    def start(self):
        workers = [("herdr", self.herdr_worker.run)]
        if self.firstmate is not None:
            workers += [("firstmate", self._firstmate_worker), ("control", self._control_worker)]
        if self.runs is not None:
            workers.append(("runs", self.runs.worker))
            workers += [("runs-" + name, remote.worker) for name, remote in self.runs.remotes.items()]
        workers += self.extras.workers()
        self._threads = [threading.Thread(target=run, name=name, daemon=True) for name, run in workers]
        for t in self._threads:
            t.start()

    def _post(self, *item):
        self._results.put(item)
        self._wake()

    def _wake(self):
        try:
            os.write(self._wake_w, b"x")
        except OSError:
            pass

    def _firstmate_worker(self):
        asked = False
        while not self.stopping.is_set():
            gated = False
            while not (asked or gated):  # a periodic read takes its turn, until a tap asks
                gated = heavy_read.acquire(timeout=0.1)
                asked = self._read_firstmate.is_set()
            self._read_firstmate.clear()
            try:
                if not self.stopping.is_set():
                    self._post("bearings", self.firstmate.read(), None)
            except Exception as e:
                self._post("bearings", None, _why(e, FirstmateError))
            finally:
                if gated:
                    heavy_read.release()
            asked = self._read_firstmate.wait(self.config.firstmate_poll)

    def _control_worker(self):
        while not self.stopping.is_set():
            try:
                job = self._control.get(timeout=self.board.timeout())
            except queue.Empty:
                job = ("check",)  # the board's next check is due
            if job is None or self.stopping.is_set():
                return
            if self.board.work(job) or self.reviews.work(job):
                continue
            _, pane, task_id = job
            try:
                self._post("interrupted", pane, self.firstmate.interrupt(task_id), None)
            except Exception as e:
                self._post("interrupted", pane, None, _why(e, FirstmateError))

    # --- the loop ------------------------------------------------------------

    def run(self):
        self.start()
        try:
            while not self.stopping.is_set():
                self.step(1.0)
        finally:
            self.close()

    def stop(self):
        self.stopping.set()
        self._wake()

    def step(self, timeout):
        """One turn of the loop: connect if due, wait up to timeout, then
        handle what the threads and the touch bar sent."""
        if self.link.connect():
            self._dirty = True  # a new connection has shown nothing yet
        fd = self.link.fileno()
        ready, _, _ = select.select([self._wake_r] + ([fd] if fd is not None else []), [], [], timeout)
        changed = self._drain()
        if self.board.tick():
            changed = True
        if fd is not None and fd in ready:
            for msg in self.link.receive():
                self.handle(msg)
        if self.runs is not None:
            self.runs.showing(self.link.connected)
        self.extras.showing(self.link.connected)
        if (changed or self._dirty) and self.link.connected:
            self._dirty = False
            runs = self.runs.board.messages(self.fleet) if self.runs is not None else []
            self.link.show(self.fleet.messages() + runs + self.extras.messages())

    def _drain(self):
        try:
            while os.read(self._wake_r, 4096):
                pass
        except BlockingIOError:
            pass
        changed = False
        while True:
            try:
                what, *rest = self._results.get_nowait()
            except queue.Empty:
                return changed
            changed = self._result(what, *rest) or changed

    def _result(self, what, *rest):
        """Take one result of a thread in; True if what the bar shows changed."""
        if what == "agents":
            value, error = rest
            had_card = self.fleet.card is not None
            self.fleet.set_agents(value, error)
            if had_card and self.fleet.card is None:
                self._jobs.put(("watch", None))
            self._tell("herdr", error)
            if self.runs is not None:
                self.runs.update(self.fleet)
        elif what == "bearings":
            value, error = rest
            self.fleet.set_bearings(value, error)
            if value is not None and not error:
                ready = self.runs.board.ready_reviews(self.fleet) if self.runs is not None else []
                self.reviews.bearings(value, [reviewcall.key(r) for r in ready])
            self._tell("firstmate", error)
            if self.runs is not None:
                self.runs.update(self.fleet)
        elif what in ("runs", "remote", "run", "opened", "launched"):
            if what == "runs":
                self._tell("no-mistakes", rest[1])
            elif what == "remote":
                name, _, error, unreachable = rest
                self._tell(name, "%s: %s" % (down_notice(name, unreachable), error) if error else None)
            elif what == "opened":
                _, url, error = rest
                self.log("PR %s not opened: %s" % (url, error) if error else "opened PR %s" % url)
            elif what == "launched":
                _, error = rest
                self.log("the watch view did not open: %s" % error if error else "opened the watch view")
            return self.runs is not None and self.runs.result(what, *rest)
        elif what == "screen":
            self.fleet.set_screen(rest[0])
        elif what == "answered":
            self._answered(*rest)
        elif what == "interrupted":
            pane, done, error = rest
            self.log("interrupt %s: %s" % (pane, done or error))
            card = self.fleet.card
            if card is not None and card.pane == pane:
                card.interrupting = False
                card.note = "interrupt: %s" % (done or "failed: %s" % error)
        elif what in ("board", "look", "requested", "watched"):
            return self.board.result(what, *rest)
        elif what.startswith("review-"):
            return self.reviews.result(what, *rest)
        elif what == "log":
            self.log(rest[0])
            return False
        else:
            changed = self.extras.result(what, *rest)
            return True if changed is None else changed
        return True

    def bearings(self):
        """A tap on the bearings tile: open the decisions board if it is
        fresh, else ask firstmate to rebuild it and open it once it is."""
        if self.firstmate is not None and self.board.rebuild():
            self._dirty = True

    def request_board(self):
        """Request board chosen: ask firstmate for the board."""
        if self.firstmate is not None and self.board.request():
            self._dirty = True

    def _answered(self, pane, answer, why, fresh):
        card = self.fleet.card
        if why is None:
            self.log("answered %s in pane %s" % (answer, pane))
            if card is not None and card.pane == pane:
                self.fleet.close_card()
                self._jobs.put(("watch", None))
            return
        self.log("nothing sent to pane %s: %s" % (pane, why))
        if card is not None and card.pane == pane:
            card.pending = False
            card.note = "nothing sent: %s" % why
            if fresh is not None:
                self.fleet.set_screen(fresh)

    def _tell(self, source, error):
        """Log a source's error once, and once again when it recovers."""
        if error and source not in self._told:
            self._told.add(source)
            self.log(error)
        elif not error and source in self._told:
            self._told.discard(source)
            self.log("%s answers again" % source)

    # --- touches -------------------------------------------------------------

    def handle(self, msg):
        op = msg.get("op")
        if op == "welcome":
            for tile in msg.get("unplaced") or []:
                # Optional ones: page = "calls" is what the bar needs for
                # Captain's Call, and the agents and bearings tiles may stay off it.
                if tile in (CALLS_TILE, FLEET_TILE, BEARINGS_TILE, USAGE_TILE):
                    continue
                self.log('tile "%s" has no spot; give it one with tile = "%s" in touchbar.toml' % (tile, tile))
            for tile in msg.get("taken") or []:
                self.log('another app already provides the tile "%s"' % tile)
        elif op == "error":
            self.log("the touch bar refused %s: %s" % (msg.get("request"), msg.get("message")))
        elif op == "event" and msg.get("page") == CALLS_PAGE and self.firstmate is not None:
            if msg.get("type") == "tap" and self._call_tap(msg.get("widget")):
                self._dirty = True
        elif op == "event" and msg.get("page") == LIMITS_PAGE:
            if msg.get("type") == "tap":
                self.extras.touch(LIMITS_PAGE, msg.get("widget"))
        elif op == "event" and msg.get("page") == PROJECTS_PAGE:
            if msg.get("type") == "tap" and self.extras.touch(PROJECTS_PAGE, msg.get("widget")):
                self._dirty = True
        elif op == "event" and msg.get("page") == PAGE and msg.get("type") in ("tap", "long"):
            self._touch(msg.get("widget"), msg["type"])
        elif op == "event" and msg.get("page") == RUNS_PAGE and self.runs is not None:
            if msg.get("type") == "tap" and self._run_review_tap(msg.get("widget")):
                self._dirty = True
                return
            changed, pane = self.runs.touch(msg.get("widget"), msg.get("type"), self.fleet)
            self._dirty = self._dirty or changed
            self._focus_pane(pane)
        elif op == "event" and msg.get("type") == "up" and msg.get("inside") is True:
            if msg.get("tile") == FLEET_TILE:
                self._focus_pane(self.fleet.first_blocked())
            elif msg.get("tile") == CALLS_TILE:
                self.captains_call()
            elif msg.get("tile") == BEARINGS_TILE:
                self.bearings()
            elif msg.get("tile") == RUNS_TILE and self.runs is not None:
                self._focus_pane(self.runs.board.first_attention_pane(self.fleet))
            else:
                self.extras.tap_tile(msg.get("tile"))

    def _touch(self, widget, touch):
        card = self.fleet.shown_card()
        if self.fleet.calls_open:
            if touch != "tap":
                return
            if widget == callpage.BACK:
                self.fleet.close_calls()
                self._dirty = True
            elif self._call_tap(widget):
                self._dirty = True
        elif card is not None:
            self._card_touch(card, widget, touch)
        elif touch != "tap":
            return
        elif widget == CALLS_WIDGET:
            self.open_calls()
        else:
            pane = self.fleet.pane_of(widget)
            if pane is not None and self.fleet.open_card(pane) is not None:
                self._jobs.put(("watch", pane))
                self._dirty = True

    def _call_tap(self, widget):
        """A tap on Captain's Call's page: the board's button, or a change
        ready for review; True if the page changed."""
        board = self.board.choose(widget)
        return self.reviews.choose(widget, self.fleet.bearings) or board

    def _run_review_tap(self, widget):
        """A tap on a button of the open run's change ready for review (the
        card shows the same buttons as Captain's Call); True if it was one
        and the page changed."""
        review = self.runs.board.card_review(self.fleet) if self.runs is not None else None
        return review is not None and self.reviews.act(widget, review)

    def _card_touch(self, card, widget, touch):
        agent = self.fleet.agent_of(card.pane)
        chosen = card.answer_for(agent, widget, touch)
        if chosen is not None:
            answer, keys = chosen
            card.pending, card.note = True, None
            self._jobs.put(("answer", card.screen, answer, keys))
            self._dirty = True
        elif touch != "tap":
            return
        elif widget == cards.BACK:
            self.fleet.close_card()
            self._jobs.put(("watch", None))
            self._dirty = True
        elif widget == cards.FOCUS:
            self._focus_pane(card.pane)
        elif widget == cards.INTERRUPT:
            self._interrupt(card, agent)

    def _interrupt(self, card, agent):
        route, value = self.fleet.interrupt_route(agent)
        if route is None or card.interrupting:
            return
        card.interrupting, card.note = True, "interrupting…"
        self._dirty = True
        if route == "firstmate":
            self._control.put(("interrupt", card.pane, value))
        else:
            self._jobs.put(("keys", card.pane, agent.kind, value))

    def _focus_pane(self, pane):
        """Focus pane's terminal in Herdr, unless its agent is done (idle or
        done) and its task is ready for review (a decision, a pull request
        waiting for the captain, or a run's ready pull request) with a
        review command configured: then the review opens instead (a
        terminal of little use to the reviewer). A blocked agent always
        gets its terminal."""
        if pane is None:
            return
        agent = self.fleet.agent_of(pane)
        review = None
        if agent is not None and agent.state in ("idle", "done"):
            review = self.reviews.ready(self.fleet.task_of(pane), self.fleet.bearings)
            if review is None and self.runs is not None and self.reviews.can_open:
                review = self.runs.board.pane_review(self.fleet, pane)
        if review is None:
            self._jobs.put(("focus", pane))
        elif self.reviews.open(review):
            self._dirty = True

    def refresh_calls(self):
        if self.firstmate is not None:
            self._read_firstmate.set()

    def captains_call(self):
        """A tap on the calls tile: read firstmate again, and open its
        decisions board."""
        if self.firstmate is not None:
            self.board.tap()

    def open_calls(self):
        """A tap on the Captain's Call widget: its view in place of the
        grid, firstmate read again and the board looked for."""
        if self.firstmate is not None:
            self.fleet.open_calls()
            self._jobs.put(("watch", None))
            self.board.look()
            self._dirty = True

    def close(self):
        self.stopping.set()
        self._read_firstmate.set()
        self._jobs.put(None)
        self._control.put(None)
        if self.runs is not None:
            self.runs.stop()
        self.extras.stop()
        self.link.close()
        for t in self._threads:
            t.join(timeout=2.0)
        # A thread still running could write to a reused descriptor number,
        # so the pipe is closed only once they all ended.
        if self._wake_r >= 0 and not any(t.is_alive() for t in self._threads):
            for fd in (self._wake_r, self._wake_w):
                os.close(fd)
            self._wake_r = self._wake_w = -1
