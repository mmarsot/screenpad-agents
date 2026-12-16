"""Names, paths, timings and the errors of the agent app.

The touch bar's own limits, its socket's path and clip() are the client
library's (screenpad_app), as for any app.
"""

import os
import re
import threading

import screenpad_app

# Who the app is on the touch bar's socket, and what it gives it.
APP = "agents"
FLEET_TILE = "agents"
CALLS_TILE = "calls"
PAGE = "agents"
RUNS_TILE = "runs"
RUNS_PAGE = "runs"
CALLS_PAGE = "calls"
PROJECTS_PAGE = "projects"
USAGE_TILE = "usage"
LIMITS_PAGE = "limits"
BEARINGS_TILE = "bearings"

CONFIG = ("screenpad", "agents.toml")
# The app's icons: SVGs in icons/ next to the package, in the checkout as in
# the installed copy (install.sh), given to the touch bar by absolute path.
# Each is drawn on its own navy disc, so it reads on every tone.
ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "icons")
HELM, CAPTAIN, LIGHTHOUSE = "helm", "captain", "lighthouse"
BACK_ICON, FOCUS_ICON, INTERRUPT_ICON = "back", "spyglass", "anchor"
PR_ICON = "flag"
PROJECTS_ICON, GAUGE_ICON, COMPASS_ICON = "projects", "gauge", "compass"
# The Limits page: a provider's logo (monochrome marks for personal use).
PROVIDER_ICONS = {"claude": "claude", "codex": "openai"}
# What the config error points to: install.sh installs no docs.
DOCS = "https://github.com/mmarsot/screenpad-agents/blob/main/docs/agents.md"

# How often Herdr is asked (seconds), and the bounds a config may set.
HERDR_POLL = 2.0
HERDR_POLL_RANGE = (1.0, 60.0)
HERDR_TIMEOUT = 5.0
# firstmate's reader takes about 3 s; it runs at most once a minute, plus on
# demand when the Captain's Call tile or widget is tapped.
FIRSTMATE_POLL = 60.0
FIRSTMATE_POLL_RANGE = (60.0, 3600.0)
FIRSTMATE_TIMEOUT = 30.0
BEARINGS_SCHEMA = "fm-bearings.v1"
# The Runs page reads no-mistakes (each call about 30 ms) every RUNS_POLL
# seconds while a run is active, every RUNS_IDLE seconds while none is, and
# not at all while the touch bar is not connected.
RUNS_POLL = 20.0
RUNS_POLL_RANGE = (10.0, 300.0)
RUNS_IDLE = 120.0
RUNS_IDLE_RANGE = (30.0, 3600.0)
NO_MISTAKES_TIMEOUT = 15.0
# The user unit caps the app's memory (MemoryMax in systemd/screenpad-agents.service)
# and everything it starts counts against it. Measured: the program itself is
# about 25 MB, one no-mistakes call 20 MB, firstmate's reader 60 MB (its tree
# peak), lavish-axi 40 MB and quota-axi 55 MB, but all of them at once (as on
# every start, and when a run is active) peaked at 133 MB. So the background
# reads (the Runs page's no-mistakes on this machine, gh, quota-axi and
# firstmate's periodic reader) take this gate and run one at a time. What a tap
# runs never takes it, nor do the cheap reads (Herdr, ssh); a tap's reread of
# firstmate still follows a read its thread is already running.
heavy_read = threading.Lock()
# A pull request's state is asked of the forge (forge.py) with a call this long.
FORGE_TIMEOUT = 10.0
# A remote machine's Runs page is read over ssh (ssh.py): connecting gives
# up after REMOTE_CONNECT seconds, a whole call after REMOTE_TIMEOUT, and
# the machine's firstmate reader (about 3 s) after FIRSTMATE_TIMEOUT.
REMOTE_CONNECT = 4
REMOTE_TIMEOUT = 12.0
# The Projects page reads firstmate's two small files (projectmodel.py) every
# PROJECTS_POLL seconds while the touch bar is connected, and every
# PENDING_POLL while a change it asked for is not yet there; it gives up
# showing a change as pending after PENDING_HOLD seconds.
PROJECTS_POLL = 60.0
PENDING_POLL = 15.0
PENDING_HOLD = 900.0
# The usage tile runs quota-axi (usage.py) at most once every USAGE_POLL
# seconds, only while the touch bar is connected; a read gives up after
# USAGE_TIMEOUT.
USAGE_POLL = 60.0
USAGE_POLL_RANGE = (60.0, 3600.0)
USAGE_TIMEOUT = 60.0
# A decisions board built within this many seconds is fresh: Bearings opens
# it as it is, and asks firstmate to rebuild an older one.
BOARD_FRESH = 600.0
# Waiting for the touch bar's daemon when it is not running.
RECONNECT = 5.0

# Herdr's agent states. Herdr is authoritative; anything else is "unknown".
STATES = ("working", "blocked", "idle", "done", "unknown")
STATE_TONES = {"working": "accept", "blocked": "warning"}

# The Agents page's grid: COLUMNS wide, MIN_ROWS rows or more as agents
# need, up to the touch bar's own limit (screenpad_app.MAX_ROWS).
COLUMNS = 4
MIN_ROWS = 2
# firstmate's interrupt (bin/fm-control.sh <task> interrupt) waits for the
# harness to acknowledge, about 5 s; past this it is reported failed.
CONTROL_TIMEOUT = 60.0
# Finding and opening the decisions board: fm-bearings-board.sh path, the
# Lavish session listing (node, about 0.5 s), and the URL handler (which
# opens a run's pull request too).
BOARD_TIMEOUT = 15.0
LAVISH_TIMEOUT = 15.0
OPEN_TIMEOUT = 15.0
# A configured command is not waited for; a failure within this many seconds
# of starting it is reported.
LAUNCH_GRACE = 2.0
# Asking firstmate for the board: one note in its inbox (fm-inbox.sh note).
INBOX_TIMEOUT = 15.0
# The word of [firstmate] review_command that becomes the task's id.
TASK_PLACEHOLDER = "{task}"
# The word of [runs] watch_command that becomes the run's id.
RUN_PLACEHOLDER = "{run}"
# After asking firstmate for the board, how long the app waits for it to be
# open (seconds; building it takes about a minute): taps meanwhile queue no
# second note, and the card then offers to ask again. While it waits it
# checks every BOARD_POLL seconds, and once firstmate has replied without
# the board open, it waits BOARD_REPLY_GRACE more at most.
BOARD_WAIT = 180.0
BOARD_POLL = 10.0
BOARD_REPLY_GRACE = 30.0
# How long a request keeps its id, so a retry replays its note rather than
# queueing a second; firstmate may have handled an older one.
BOARD_REQUEST_HOLD = 300.0


class AgentsError(Exception):
    """A problem the app reports in one line and exits on (code 2)."""


class ConfigError(AgentsError):
    pass


def in_background(target, *args):
    """Run what a tap asked for in a thread of its own, so it never queues
    behind a background read in the thread that would otherwise run it."""
    threading.Thread(target=target, args=args, daemon=True).start()


class OneAtATime:
    """A tap's read, in the background but never two at once: what is asked
    for during a read is read when it ends, the latest only (None: nothing).
    A thread for each tap would let repeated taps pile up processes."""

    def __init__(self, read):
        self._read, self._wanted, self._busy = read, None, False
        self._lock = threading.Lock()

    def ask(self, what):
        with self._lock:
            self._wanted = what
            if self._busy or what is None:
                return
            self._busy = True
        in_background(self._drain)

    def _drain(self):
        while True:
            with self._lock:
                what, self._wanted = self._wanted, None
                if what is None:
                    self._busy = False
                    return
            self._read(what)


def why(error, expected):
    """What to show and log for an error a worker caught: an expected one
    says why itself; any other is a bug, named by its type."""
    return str(error) if isinstance(error, expected) else "%s: %s" % (type(error).__name__, error)


def socket_path():
    """The touch bar's socket, found the way any app finds it."""
    try:
        return screenpad_app.socket_path()
    except screenpad_app.TouchbarError as e:
        raise AgentsError(str(e))


def ssh_control_path():
    """Where ssh keeps the one connection a poll's calls share (the user's
    runtime directory), or None without one: each call then connects."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.path.isabs(base) or "%" in base:
        return None
    return os.path.join(base, "screenpad-agents-ssh-%C")


def icon(name):
    """The absolute path of one of the app's icons."""
    return os.path.join(ICONS, name + ".svg")


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, *CONFIG)


# The forge whose pull requests the Runs page opens, and a pull request's
# URL there: https, no user, port, query or fragment, only its own path
# (owner, repository other than . or .., number).
FORGE = "github.com"
PR_URL = re.compile(
    "https://"
    + re.escape(FORGE)
    + r"/[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.\.?/)[A-Za-z0-9._-]{1,100}/pull/[1-9][0-9]{0,9}"
)


def pr_repo(url):
    """ "owner/repo" of a pull request's URL (PR_URL), else None."""
    return "/".join(url.split("/")[3:5]) if pr_url(url) else None


def pr_url(text):
    """text when it is a pull request's URL on FORGE (PR_URL), else None:
    never a URL of another host, scheme or shape."""
    return text if isinstance(text, str) and PR_URL.fullmatch(text) else None
