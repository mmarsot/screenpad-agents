# The Runs page

With a `[runs]` table in its config, the [agent app](agents.md) adds a second page to the touch bar's apps page: **Runs**, the [no-mistakes](https://github.com/kunchenguid/no-mistakes) pipeline runs of your projects and their status. It only reads them: it starts, answers, aborts, retries or syncs no run, and never touches the no-mistakes daemon. The one thing it does is open a run's pull request in your browser, when you ask.

- **both machines**: with a [`[[runs.remote]]`](#a-remote-machine) in the config, the runs of another machine (a desktop reached over ssh) too, each labelled with its machine, and a row that says so when that machine cannot be reached;
- **a grid of project cells**: one cell per project, three to a row, with its name, its machine's label when there are several machines, and how many runs are going on now (`2 active`, `no active run`, `1 needs you`). A page holds at most nine (three rows of three); with more, the page takes **pages of nine** (in a stable order, the order they are read in, so turning pages never skips or reshuffles one), with **Previous**, the span (`1-9 of 14`) and **Next** in the row under them, so every project is reachable. The grid is always the same size: a cell is the size of one in a full 3 by 3 page whatever the number of projects on it (also in a project's runs), and the positions without a project are empty, nothing drawn and nothing to touch, so the cells never change size when you turn a page. A **tap on a project** opens its runs;
- **a project's runs**: **Back** and the project's name, then every run no-mistakes lists for it, the active ones first and the rest in the order no-mistakes has them (newest first), each in a cell with its task or branch and its status; nine to a page, with **Prev** and **Next** beside the title with more. A tap on a run opens its card, and Back on the card returns to the project's runs;
- **each run joined to its agent and its firstmate task**: a run shows under the task's name when it is one, otherwise under its branch, with what it is doing (`running · review`, `waiting on you · review`, `failed · push`, `passed · PR #12`);
- **a warning** when one agent, one repo copy or one branch has more than one active run: normally there is at most one per agent. The project's cell turns red and says so (in the grid and at the top of its runs), and the runs involved carry a `2+` badge;
- **a run's card** when you tap it in a project's runs: its steps, findings and how it ended, **Focus** to its agent's pane, and **Open PR** once the run has opened a pull request;
- an optional **`runs` tile** for the bar: a lighthouse, with how many runs need you (the home page's list adds how many are active). The Runs page has the lighthouse too, in the home page's list; see [its icons](agents.md#its-icons).

## Turning it on

Add to `~/.config/screenpad/agents.toml`:

```toml
[runs]
repos = ["/home/you/code/api"]   # repo directories to watch; may be empty with [firstmate]
```

With `[firstmate]` configured, `[runs]` alone is enough: the app also watches the projects firstmate knows (below). Then restart the app (`systemctl --user restart screenpad-agents`) and check what it reads with `screenpad-agents show`, which prints each project's runs after the agents.

To give the tile a spot, add a button for it in `~/.config/screenpad/touchbar.toml` (at most three buttons in all):

```toml
[[button]]
icon = "emblem-ok-symbolic"
label = "Runs"
tile = "runs"
```

| Setting | Meaning |
|---|---|
| `[runs] repos` | repo directories (absolute paths) to watch, `[]` by default. Each one shows even when no-mistakes cannot read it, with why |
| `[runs] firstmate` | `true` by default: with `[firstmate]`, also watch firstmate's registered clones and its live tasks' worktrees. `false` watches only `repos` |
| `[runs] command` | the no-mistakes program, `"no-mistakes"` by default; or a list of words, for a wrapper and its arguments. The unit runs with your session's `PATH` |
| `[runs] poll` | seconds between two reads while a run is active, 10 to 300, default 20 |
| `[runs] watch_command` | optional: the command that opens a live view of a run, as a string (split into words as a shell would, quotes allowed, but no shell runs it) or a list of words, with `{run}` in it where the run's id goes, for example `"/path/to/watch-run {run}"`. Without it a run's card has no [Watch](#watching-a-run) |
| `[runs] idle` | seconds between two reads while none is, 30 to 3600 and at least `poll`, default 120 |
| `[[runs.remote]]` | optional, repeatable: another machine whose runs the page shows too, read over ssh; see [A remote machine](#a-remote-machine) |

Without `[runs]` there is no Runs page and no `runs` tile, and no-mistakes is never run.

## A remote machine

The page reads the machine it runs on. Add a `[[runs.remote]]` table for each other machine whose runs it should show, for example a desktop where most of the work runs:

```toml
[runs]

[[runs.remote]]
name = "desktop"                             # its label on the page
ssh = "desktop"                              # the ssh target: an alias of ~/.ssh/config, or user@host
home = "/home/you/fm-homes/desktop"          # its firstmate home, to find its projects and tasks
repos = []                                   # repo directories there to watch, besides firstmate's
terminal = ["ptyxis", "--new-window", "-x", "bash -c {command}"]
watch_script = "/home/you/code/nm-watch.py"  # the viewer Watch runs there (a file here, sent over ssh)
```

| Setting | Meaning |
|---|---|
| `name` | the machine's label, up to 20 letters, digits, `_` and `-`; different from the other remotes'. This machine is labelled `laptop` |
| `ssh` | the ssh target; `ssh` is run with `BatchMode=yes` (it never asks for a password or a passphrase: key authentication must work unattended) and a 4 second connect timeout |
| `home` | the machine's firstmate home, an absolute path there: its registered clones (the directories in `<home>/projects/`) and its live tasks' worktrees (its own reader, below) are watched, like this machine's with `[runs] firstmate` |
| `code` | the machine's firstmate checkout with `bin/fm-bearings-snapshot.sh`, `home` by default |
| `repos` | repo directories on the machine to watch, `[]` by default; `home` or `repos` is needed |
| `command` | the no-mistakes program there, `"no-mistakes"` by default, as a string or a list of words |
| `terminal` | the words of a terminal window opened here for Watch, with `{command}` in one of them (replaced by the line to run in it, quoted); no other word is changed |
| `watch_script` | a script here, by absolute path, that is the live view: it is sent to the machine and run there with the run's id, and only reads. `terminal` and `watch_script` go together; without them a remote run's card has no Watch |

What it does for each remote machine:

- **Reads** run in a thread of the machine's own, so a slow or dead machine never delays this machine's runs or a touch. The page asks the same read-only commands as here ([How it reads](#how-it-reads)), each over `ssh <target> 'cd <dir> && no-mistakes axi …'`, sharing one ssh connection (`ControlMaster`, kept 60 seconds in `$XDG_RUNTIME_DIR`). The machine is read as often as this one: every `[runs] poll` seconds while one of its runs is active, `idle` otherwise, and not while the touch bar is disconnected. Its firstmate's reader is run over ssh at most once a minute, and its projects directory listed with each read.
- **Labels** every run with its machine: a run's cell reads `desktop · running · review`, a project's cell `desktop · 1 active`, a card's first line starts with the machine, and this machine's runs say `laptop` the same way. Two machines' projects are separate even when their paths are the same, and the warning for more than one active run is checked per machine.
- **Says when the machine cannot be reached**: when ssh cannot connect or authenticate, or the machine answers nothing within 12 seconds, a red row `desktop unreachable` with ssh's own message (`ssh: connect to host desktop port 22: Connection timed out`) is the projects page's first row (a project's runs have no notice; with three or more machines down, the second row counts the others and names them, so a row of projects and the pager still fit), the tile says `desktop unreachable` beside its count and turns amber, and the machine's runs leave the page, so a missing desktop never looks like a desktop with nothing running. The journal logs it once (`desktop unreachable: ` and ssh's message), and `desktop answers again` when it recovers. A failing ssh is found by its first call, within the connect timeout, not by one call per project. When ssh connects but no-mistakes fails there for every project (it is not on the `PATH` of a non-interactive ssh shell, say, so the shell says `not found`), the row, tile and journal say `desktop: no-mistakes unavailable` with the error instead, and the machine's runs leave the page the same way.
- **Opens** a remote run's pull request from its card with the run's URL, like any run. Its card has no Review, Approve or Changes (those are for this machine's firstmate tasks) and its Focus says `runs on desktop`: the agents are not in this machine's Herdr.
- **Watch** on a remote run's card opens a new window of `terminal` here that runs `ssh -t <target>` and, there, `python3 -I` on the viewer `watch_script` (its source is sent in the command, so nothing is installed or changed on the machine), with the run's id, then waits for a key before closing. It reads only. The same `terminal` and `watch_script` words as [Watch](#watching-a-run) otherwise: started detached in a scope of its own and not waited for beyond 2 seconds.

## Which projects

- every directory in `[runs] repos`;
- with `[runs] firstmate`, firstmate's registered clones, the directories in `<home>/projects/`, and the worktree firstmate records for each live task (its reader's `paths`, below), so a task's run made in its own copy is found.

no-mistakes names the repository it knows each directory as (`repo:` in `no-mistakes axi`), so a clone and its worktrees are one project, named after the clone's directory. A discovered directory no-mistakes does not watch (not a git repository, or `no-mistakes init` never run there) is left out.

## The joins

A run is made on a branch; no-mistakes resolves the run of a repo copy's current branch (`no-mistakes axi status` in that copy). The app asks that in every repo copy it knows: the configured repos, the tasks' worktrees, and each Herdr agent's `cwd`. A run is then joined to:

- the **copy** that resolves a run of the same branch: the run `axi status` gives there, and any other run of that run's branch in the same project (a copy on a detached `HEAD`, which names no branch itself, still joins this way);
- the **agent** whose Herdr `cwd` is that copy, or else the agent in the pane of the task whose worktree it is (the task's endpoint, as on the Agents page);
- the **firstmate task** whose recorded worktree is that copy, or else the task of that agent.

A run on a branch no copy resolves (an old run, a removed worktree) shows without an agent or task. On a [remote machine](#a-remote-machine) a copy's task is the one its own firstmate records there, and no agent of this machine's Herdr is joined.

## Status, and what needs you

| A run that is | Shows | Tone |
|---|---|---|
| active, at a gate (parked, or a step `awaiting_approval` or `fix_review`) | `waiting on you · <step>` | amber; it needs you |
| active otherwise (`pending`, `running`) | its step and the step's status | green |
| the newest run of its branch, failed, its pull request not merged or closed (or none, or unreadable) | `failed · <step>` | red; it needs you |
| the newest run of its branch, failed, its pull request already merged or closed | `failed · <step>` | grey; nobody needs to act |
| handed off (no-mistakes finished every step and left the pull request to human reviewers) | `handed off · PR #12` | grey; not active |
| completed, cancelled, or an older failure | `passed`, `cancelled`, `failed` | grey |

A run no longer going has one of `completed`, `checks_passed`, `passed`, `failed`, `cancelled` or `handed_off`; any other status (`pending`, `running`, `awaiting_approval`, `fixing` ...) is a run still active.

**A failure whose pull request is already over.** A run can fail (a CI timeout, the daemon shutting down) after its pull request was opened, and the change still ship by another route. For the newest failed run of each branch with a pull request on GitHub, the app asks the forge with `gh pr view <url> --json state`, and when the answer is `MERGED` or `CLOSED` the run no longer needs you. It stays listed as `failed` on its project's runs, in grey. If gh is missing, not signed in or does not answer within 10 seconds, the run still needs you, as before: nothing is guessed. A merged or closed answer is remembered; an open one is asked again after five minutes, and when gh is missing or gives no answer in time the forge is not asked again for five minutes, so a forge that is down costs one 10 second wait every five minutes, not one per pull request. A pull request gh refuses (its repository deleted, no access) is left unread alone, and the others are still asked. A run with no pull request is not asked about on its own.

**A failure redone on a retry branch.** A run that failed only because the base moved is redone on a branch of the same task with a `-v2`, `-v3`… suffix, and the failed run never opened a pull request, so the rule above could never settle it. The newest failed run of a branch also stops needing you when a newer run of the same task passed on another branch and that run's pull request is merged or closed. The same task is the same repository and the same branch name once one trailing `-v<N>` is dropped (`fm/x`, `fm/x-v2`, `fm/x-v3`); a run still active or failed, an older run, or a branch that only looks alike (`fm/x2`, `fm/x-v2-y`) settles nothing. The retry's pull request is the only extra thing asked of the forge. The failed run stays listed as `failed`, in grey. 

**A failure redone by a pull request opened directly.** A retry can also be shipped without no-mistakes at all (a pull request opened by hand from `fm/x-v3`), so no run of it exists to settle the failure. For a repository with a failed run still needing you, the app lists its pull requests with `gh pr list --repo <owner/repo> --state all --limit 200 --json headRefName,state` (newest 200, one query per repository, remembered for five minutes), and a failed run stops needing you when a merged or closed pull request is a newer retry of its task: its head branch has the same task (equal once one trailing `-v<N>` is dropped on both sides), a higher `-v<N>` than the failed run's branch (no suffix counts as 1), and is not the branch of any no-mistakes run of the project (a run's pull request settles a failure only when that run passed, as above). `fm/x-v3` settles `fm/x` and `fm/x-v2`; `fm/x2`, the failed run's own branch (reused after its pull request was merged), an older attempt's branch and a newer retry that failed or is still running under no-mistakes settle nothing. The repository is the one the project's other runs' pull requests are in, so a project none of whose runs has a pull request is not asked about; an open pull request, no pull request, or an unreadable forge (gh missing, not signed in, no answer in 10 seconds, with the same pause of five minutes as above) leaves the run needing you, and a head branch once seen merged or closed stays known. The failed run stays listed as `failed`, in grey. This and the two reads above are the only things the app asks of the forge, read-only, from this machine for every machine's runs.

The page's and the tile's badge count the runs that need you. The warning rule: two or more active runs with the same agent, the same repo copy or the same branch of one project. Their project's cell turns red, says `N active runs for <task or branch>: at most one each`, and the tile and page turn red.

## A run's card

Tapping a run in a project's runs opens its card in place of them, until **Back** (which returns to the project's runs) or the run leaving the project's list:

- the branch, the run's status and its PR;
- each step with its status, its duration once it finished, and its findings count;
- the findings' ids and severities from the last round of each step that has findings (at most six named, the rest counted), or no-mistakes' own summary (`6 info`);
- `waiting on a decision: answer it in the agent's pane` while it waits at a gate, then the outcome and error once it ended.

**Focus** (a spyglass) focuses the pane of the run's agent in Herdr, like Focus on an agent's card (which opens the review instead for a done agent whose task is [ready for review](agents.md#changes-ready-for-review)); with no agent joined it is dimmed and says so in place of its spyglass. The card answers nothing: a gate is answered where the run is driven, in the agent's pane.

## Watching a run

With `[runs] watch_command` set, a run's card has **Watch**. A tap starts the command with the run's id in place of `{run}`, detached: its input and output go to `/dev/null`, it runs in a scope of its own (`systemd-run --user --scope --collect --quiet --`, like the browser and the review command), and the app does not wait for it beyond 2 seconds, so a terminal window it opens, and the program in it, outlive the call. The command is yours: it is meant to open a read-only live view of the run's step logs and of what the step agents do, on the main screen, and it can do that however you like (a terminal window running a log follower, for example). The app passes the id only when it is a run id as no-mistakes prints it, and none of its `FM_*` variables. The button says **starting the view…**, then `opened on the main screen`, or `not opened: why` in red when the command failed within 2 seconds of starting (its own message is in the journal) or `systemd-run` is missing; a tap tries again. Watch reads nothing of no-mistakes and polls nothing; it is on the card of every run, active or not.

```toml
[runs]
watch_command = "/path/to/watch-run {run}"
```

## A ready pull request

A run's card is also where a ready pull request is answered, with the [same buttons as Captain's Call](agents.md#changes-ready-for-review): **Review**, **Approve** and **Changes** (Request changes, shortened to fit a fifth of the bar), in the card's bottom row beside Watch and Open PR, when the run

- is the newest run of its branch,
- ended without failing (`completed`, `checks_passed`, `passed` or `handed_off`) with a pull request on GitHub (the run's `pr`, as for Open PR),
- and is joined to a firstmate task (without a task, the card has Open PR only).

The buttons act exactly as on Captain's Call: Review and Request changes start `[firstmate] review_command` with the task's id, Approve and Request changes send firstmate one note through `fm-inbox.sh`, once, and Approve's note names the pull request (`Captain approves the change for task <id> (ready head <head>) and approves merging <url>.`); the head is the run's own (`axi`'s `head`), and a run that names none has Review only. Nothing here merges, and nothing here is driven in no-mistakes. Without `review_command` only Approve is shown. The verdict is the one of the round, the task and the first seven characters of the head, so approving on this card and on Captain's Call is one verdict, and the card keeps showing it as `Approved` while firstmate handles it.

The bottom row holds these buttons only when it has room: with all of Review, Approve, Changes, Watch and Open PR there is no cell left for the state widget (the project, the run's phrase and tone), and the project moves to the first line of the card, before the branch. With fewer buttons the state widget keeps the cells they leave.

A done agent (Herdr says `idle` or `done`) whose run is ready like this opens the review when its Focus is tapped, instead of its terminal ([agents](agents.md#changes-ready-for-review)): the Runs page's own Focus, an agent card's Focus.

## Opening a run's pull request

![A run's card: fix-login-redirect's steps, each completed up to ci running, under its branch, status and pull request URL; Back, Focus and the task with its pane on the right, the project api running at ci with PR #14 in green across the bottom, and Open PR #14 with its signal flag in the bottom right corner](images/runs-card.png)

*The card of a run watching CI, opened from the Runs page. Rendered like the page above.*

Once no-mistakes has opened the run's pull request (from its `pr` step on: while it watches CI, and after the run passed or failed), the card has **Open PR #12** (a signal flag) in its bottom right corner. A tap on Open PR opens the pull request in your browser on the main screen, the same way [Captain's Call opens the decisions board](agents.md#opening-the-board): the desktop's URL handler in a transient scope of its own, outside the app's unit,

```sh
systemd-run --user --scope --collect --quiet -- gio open https://github.com/<owner>/<repo>/pull/<number>
```

| The button says | When | A tap |
|---|---|---|
| **Open PR #12** | the run has a pull request | opens it |
| **Opening PR…** (no touch) | the URL handler is running | |
| **PR #12 opened** | it opened | opens it again |
| **Open PR #12** (not opened: why), in red | `systemd-run` is missing or could not make the scope, or the URL handler failed | tries again |

The URL is no-mistakes' own: the run's `pr` in `no-mistakes axi status --run <id>` (the card's read), else in the run list of `no-mistakes axi`, already read for the page; nothing more is read for it, and no URL is ever made up from a branch or a number. Only a pull request's own https URL on GitHub, `https://github.com/<owner>/<repo>/pull/<number>` with nothing else (no user, port, query or fragment), is opened; a run whose `pr` is anything else has no Open PR. The journal says what came of each open (`opened PR <url>`, or `PR <url> not opened: <why>`).

## How it reads

Only these no-mistakes commands run, each read-only, and no other (`screenpad_agents/nomistakes.py` refuses any other argument list):

| Command | Where | What it gives |
|---|---|---|
| `no-mistakes axi` | in each project directory | the repository no-mistakes knows it as, and its newest runs (`runs[N]{id,branch,status,head,pr}`, the ten newest) |
| `no-mistakes axi status` | in each repo copy | the copy's current branch and that branch's run |
| `no-mistakes axi status --run <id>` | | each active run in detail: steps, gate, outcome, error; and the open card's run |
| `no-mistakes axi rounds --run <id> --step <step> --json` | | the findings of the open card's steps that have some |

With a [remote machine](#a-remote-machine) these same commands run over ssh there, and these two firstmate reads: `find -L <home>/projects -mindepth 1 -maxdepth 1 -type d`, and `FM_HOME=<home> <code>/bin/fm-bearings-snapshot.sh --json --fields endpoints,paths`. `screenpad_agents/ssh.py` refuses any no-mistakes command the local client would; nothing there is started, answered, aborted or changed.

The commands it asks of the forge are `gh pr view <url> --json state` and `gh pr list --repo <owner/repo> --state all --limit 200 --json headRefName,state`, in the Runs threads, for the pull request of each branch's newest failed run, and the pull requests of its repository ([A failure whose pull request is already over](#status-and-what-needs-you)); it reads, and a failure of it changes nothing else.

The one command the Runs page runs that acts is opening a pull request, on Open PR: `systemd-run --user --scope --collect --quiet -- gio open <url>`, with the run's `pr` the commands above gave ([Opening a run's pull request](#opening-a-runs-pull-request)); `systemd-run` and `gio` get no `FM_*` variable. It runs in a thread of its own, so it never waits for a read.

firstmate's task worktrees come from its own reader: with `[runs] firstmate`, the reader the app already runs is asked for `--fields endpoints,paths` instead of `--fields endpoints`. Of firstmate's home the app reads nothing else but the names of the directories in `<home>/projects/`.

Each call takes about 30 ms. They run in a thread of their own, off the app's loop: every `[runs] poll` seconds while any run is active, every `[runs] idle` seconds while none is (and after a failed read), within a `poll` when a new task copy or agent appears, and **not at all while the touch bar is not connected**. Opening a card reads its run in another thread ([one card at a time on each machine, and which reads wait their turn](agents.md#memory)). A page is sent only when what it shows changed, and no widget text holds a time that changes on every read (a running step shows no duration), so a read that changed nothing repaints nothing.

## Troubleshooting

| Problem | Where to look |
|---|---|
| The Runs page or the `runs` tile says **no-mistakes unavailable** | no-mistakes could not be run in any project (the tile says so in place of its lighthouse, even while the page still shows the last runs read); `screenpad-agents show` prints why. Is `no-mistakes` on the unit's `PATH` (else set `[runs] command`)? |
| A configured repo says `repo not initialized` | no-mistakes does not watch it: `no-mistakes init` there |
| **No projects** | none of the directories configured or found is a repository no-mistakes watches |
| A run shows without its agent or task | no repo copy the app knows has the run's branch checked out, or no Herdr agent's `cwd` is that copy; `screenpad-agents show` lists each run with its pane |
| A run's card has no **Review**, **Approve** or **Changes** | it is not the newest run of its branch, it has not ended green, it has no GitHub pull request, no firstmate task is joined to it, or (for Review and Changes) `[firstmate] review_command` is not set; see [A ready pull request](#a-ready-pull-request) |
| A run's card has no **Watch** | `[runs] watch_command` is not set (for a remote machine's run: its `terminal` and `watch_script` are) |
| **desktop unreachable** (a remote machine's name) | ssh could not connect, or the machine answered nothing in time; ssh said why on the row. Does `ssh <target> true` work from this session without a prompt (`BatchMode`: a key, no passphrase asked; a host key already trusted)? Is the machine up, and its name or Tailscale address right? The unit's ssh uses your `~/.ssh/config`, not a terminal's agent unless `SSH_AUTH_SOCK` is set for it |
| **desktop: no-mistakes unavailable** | ssh reached the machine, but no-mistakes failed there; its message is on the row. A non-interactive ssh shell often lacks `~/.local/bin` or `~/go/bin` on its `PATH` (Ubuntu's `~/.bashrc` returns early for one): set the remote's `command` to no-mistakes' absolute path there, and check `ssh <target> 'cd <repo> && no-mistakes axi'` |
| A remote machine shows but its tasks' runs have no task name | its firstmate reader failed (`FM_HOME` or `code` wrong there): the projects and runs still show; `screenpad-agents show` prints the runs it read |
| Watch on a remote run opens a window that closes at once or says an error | the window runs `ssh -t` first: read what it printed before closing; `python3` must exist on the machine, and the viewer is read from `watch_script` here when Watch is tapped |
| **Watch** says **not opened** | the button says why: `systemd-run` missing, or the command exited non-zero within 2 seconds (its message is in the journal) |
| A run's card has no **Open PR** | no-mistakes has not opened its pull request yet (the run's `pr` in `no-mistakes axi status --run <id>` is empty), or that `pr` is no GitHub pull request URL: only `https://github.com/<owner>/<repo>/pull/<number>` is opened |
| **Open PR** says **not opened** | the button says why (the journal has it whole): `systemd-run` not found by the unit, it could not make the scope, or `gio open` failed (its own message is in the journal, `journalctl --user -u screenpad-agents`), as for [the decisions board](agents.md#troubleshooting) |
| A project is red | more than one run is active for one agent, copy or branch; `no-mistakes axi status` in that copy says which run is the branch's |
