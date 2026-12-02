"""The agent app's config (agents.toml), the opt-in it is, and the command."""

import os
import subprocess
import tempfile
import unittest

from agents_support import REPO, fake_bearings, fake_herdr, read_calls, write_json, write_script

from screenpad_agents.cli import clients
from screenpad_agents.common import ConfigError
from screenpad_agents.config import load, parse


class ConfigFiles(unittest.TestCase):
    """A temporary directory with fake firstmate checkouts, and agents.toml in it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.code = os.path.join(self.dir, "fm")
        fake_bearings(self.code)
        # A checkout with the reader and without the control plane.
        self.nocontrol = os.path.join(self.dir, "old")
        fake_bearings(self.nocontrol)
        os.remove(os.path.join(self.nocontrol, "bin", "fm-control.sh"))
        self.home = os.path.join(self.dir, "home")
        os.mkdir(self.home)

    def write(self, text):
        path = os.path.join(self.dir, "agents.toml")
        with open(path, "w") as f:
            f.write(text)
        return path


class ConfigTests(ConfigFiles):
    def test_herdr_only(self):
        c = load(self.write('[herdr]\nsession = "default"\n'))
        self.assertEqual((c.herdr, c.session, c.herdr_poll), (["herdr"], "default", 2.0))
        self.assertIsNone(c.home)
        self.assertIs(c.agents_page, False)

    def test_every_setting(self):
        c = load(
            self.write(
                '[herdr]\ncommand = ["wrap", "herdr"]\nsession = "lab-1"\npoll = 5\nagents_page = true\n'
                '[firstmate]\nhome = "%s"\ncode = "%s"\npoll = 120\n' % (self.home, self.code)
            )
        )
        self.assertEqual((c.herdr, c.session, c.herdr_poll), (["wrap", "herdr"], "lab-1", 5.0))
        self.assertIs(c.agents_page, True)
        self.assertEqual(c.home, self.home)
        self.assertEqual(c.bearings, os.path.join(self.code, "bin", "fm-bearings-snapshot.sh"))
        self.assertEqual(c.control, os.path.join(self.code, "bin", "fm-control.sh"))
        self.assertEqual(c.firstmate_poll, 120.0)
        self.assertEqual(c.board, os.path.join(self.code, "bin", "fm-bearings-board.sh"))
        self.assertEqual(c.inbox, os.path.join(self.code, "bin", "fm-inbox.sh"))
        self.assertEqual(c.lavish, ["lavish-axi"])
        c = load(
            self.write(
                '[herdr]\nsession = "lab"\n[firstmate]\nhome = "%s"\ncode = "%s"\n'
                'lavish = ["/usr/bin/node", "/opt/lavish-axi"]\n' % (self.home, self.code)
            )
        )
        self.assertEqual(c.lavish, ["/usr/bin/node", "/opt/lavish-axi"])
        _, firstmate = clients(c)
        self.assertEqual((firstmate.board, firstmate.lavish, firstmate.opener), (c.board, c.lavish, ["gio", "open"]))
        self.assertEqual(firstmate.scope, ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"])
        self.assertEqual(firstmate.inbox, c.inbox)

    def test_the_clients_interrupt_through_the_configured_control_plane(self):
        c = load(
            self.write('[herdr]\nsession = "lab"\n[firstmate]\nhome = "%s"\ncode = "%s"\n' % (self.home, self.code))
        )
        _, firstmate = clients(c)
        self.assertEqual(firstmate.interrupt("fix-api"), "delivered verified=agent-alive cancel=unconfirmed")
        calls = read_calls(os.path.join(self.code, "bin", "control.jsonl"))
        self.assertEqual(calls, [{"FM_HOME": self.home, "fm": ["FM_HOME"], "args": ["fix-api", "interrupt"]}])
        self.assertIsNone(clients(load(self.write('[herdr]\nsession = "lab"\n')))[1])

    def test_a_missing_config_is_no_opt_in(self):
        with self.assertRaisesRegex(ConfigError, "runs only once you write it"):
            load(os.path.join(self.dir, "nope.toml"))

    def test_errors(self):
        fm = '[firstmate]\nhome = "%s"\ncode = "%s"\n' % (self.home, self.code)
        cases = [
            ("", "herdr\\] is required"),
            ("[herdr]\n", "session must be"),
            ('[herdr]\nsession = "a b"\n', "session must be"),
            ('[herdr]\nsession = "x"\nwho = 1\n', "unknown key in \\[herdr\\] 'who'"),
            ('[herdr]\nsession = "x"\n[other]\n', "unknown table 'other'"),
            ("herdr = 1\n", "herdr must be a table"),
            ('[herdr]\nsession = "x"\ncommand = []\n', "command must be"),
            ('[herdr]\nsession = "x"\ncommand = ["herdr", 2]\n', "command must be"),
            ('[herdr]\nsession = "x"\npoll = 0.5\n', "poll must be 1 to 60"),
            ('[herdr]\nsession = "x"\npoll = true\n', "poll must be"),
            ('[herdr]\nsession = "x"\nagents_page = 1\n', "agents_page must be true or false"),
            ('[herdr]\nsession = "x"\nagents_page = "yes"\n', "agents_page must be true or false"),
            ('[herdr]\nsession = "x"\n' + fm + "poll = 30\n", "poll must be 60 to 3600"),
            (
                '[herdr]\nsession = "x"\n[firstmate]\nhome = "rel"\ncode = "%s"\n' % self.code,
                "home must be an absolute",
            ),
            ('[herdr]\nsession = "x"\n[firstmate]\nhome = "%s"\n' % self.home, "code must be an absolute"),
            (
                '[herdr]\nsession = "x"\n[firstmate]\nhome = "/nonexistent"\ncode = "%s"\n' % self.code,
                "not a directory",
            ),
            (
                '[herdr]\nsession = "x"\n[firstmate]\nhome = "%s"\ncode = "%s"\n' % (self.home, self.home),
                "no executable",
            ),
            ('[herdr]\nsession = "x"\n' + fm + "extra = 1\n", "unknown key in \\[firstmate\\] 'extra'"),
            ('[herdr]\nsession = "x"\n' + fm + "lavish = []\n", "\\[firstmate\\] lavish must be a program"),
            ('[herdr]\nsession = "x"\n' + fm.replace(self.code, self.nocontrol), "no executable bin/fm-control.sh"),
            ("[herdr\n", "agents.toml"),
        ]
        for text, error in cases:
            with self.subTest(text=text), self.assertRaisesRegex(ConfigError, error):
                load(self.write(text))

    def test_no_default_points_at_a_firstmate_home(self):
        # Without [firstmate] nothing of firstmate is read; its paths have no default.
        c = parse("x", {"herdr": {"session": "default"}})
        self.assertEqual((c.home, c.bearings, c.control, c.board, c.inbox), (None, None, None, None, None))


class RunsConfigTests(ConfigFiles):
    """[runs]: the Runs page's opt-in and settings."""

    def test_usage(self):
        base = '[herdr]\nsession = "lab"\n'
        self.assertIsNone(load(self.write(base)).usage)  # off unless it is configured
        u = load(self.write(base + "[usage]\n")).usage
        self.assertEqual((u.command, u.poll, u.providers), (["quota-axi"], 60.0, None))  # every provider it can read
        self.assertEqual(u.terminal, ["ptyxis", "--new-window", "-T", "Usage limits", "-x", "bash -c {command}"])
        u = load(
            self.write(
                base + '[usage]\ncommand = ["node", "/x/quota-axi"]\npoll = 300\n'
                'terminal = ["kitty", "-e", "bash -c {command}"]\n'
            )
        ).usage
        self.assertEqual(
            (u.command, u.poll, u.terminal), (["node", "/x/quota-axi"], 300.0, ["kitty", "-e", "bash -c {command}"])
        )
        self.assertEqual(
            load(self.write(base + '[usage]\ncommand = "quota-axi --no-credential-refresh"\n')).usage.command,
            ["quota-axi", "--no-credential-refresh"],
        )
        u = load(self.write(base + '[usage]\nproviders = ["claude", "codex", "claude"]\n')).usage
        self.assertEqual(u.providers, ["claude", "codex"])

    def test_usage_errors(self):
        base = '[herdr]\nsession = "lab"\n[usage]\n'
        for text, message in (
            ("poll = 30\n", r"\[usage\] poll must be 60 to 3600 seconds"),
            ("poll = 7200\n", r"\[usage\] poll must be 60 to 3600 seconds"),
            ('poll = "1m"\n', r"\[usage\] poll must be"),
            ('command = ""\n', r"\[usage\] command must be a program"),
            ("command = []\n", r"\[usage\] command must be a program"),
            ('terminal = ["ptyxis"]\n', r"\[usage\] terminal must hold \{command\}"),
            ("view = 1\n", r"unknown key in \[usage\] 'view'"),
            ("providers = []\n", r"\[usage\] providers must be a list of provider names"),
            ('providers = "claude"\n', r"\[usage\] providers must be a list of provider names"),
            ('providers = ["Claude"]\n', r"\[usage\] providers must be a list of provider names"),
            ("providers = [1]\n", r"\[usage\] providers must be a list of provider names"),
        ):
            with self.assertRaisesRegex(ConfigError, message):
                load(self.write(base + text))
        with self.assertRaisesRegex(ConfigError, "unknown table 'projects'"):
            load(self.write('[herdr]\nsession = "lab"\n[projects]\n'))

    def test_runs(self):
        fm = '[firstmate]\nhome = "%s"\ncode = "%s"\n' % (self.home, self.code)
        c = load(self.write('[herdr]\nsession = "lab"\n'))
        self.assertIsNone(c.runs)
        self.assertFalse(clients(c)[0] is None)
        c = load(self.write('[herdr]\nsession = "lab"\n' + fm + "[runs]\n"))
        r = c.runs
        self.assertEqual((r.repos, r.firstmate, r.command, r.poll, r.idle), ([], True, ["no-mistakes"], 20.0, 120.0))
        self.assertEqual(r.gh, ["gh"])
        self.assertEqual(clients(c)[1].fields, "endpoints,paths")
        c = load(
            self.write(
                '[herdr]\nsession = "lab"\n' + fm + '[runs]\nrepos = ["%s", "%s/"]\nfirstmate = false\n'
                'command = ["wrap", "no-mistakes"]\npoll = 15\nidle = 600\n' % (self.dir, self.dir)
            )
        )
        r = c.runs
        self.assertEqual(
            (r.repos, r.firstmate, r.command, r.poll, r.idle), ([self.dir], False, ["wrap", "no-mistakes"], 15.0, 600.0)
        )
        self.assertEqual(clients(c)[1].fields, "endpoints")
        # Without [firstmate] there is nothing to discover: only the repos.
        c = load(self.write('[herdr]\nsession = "lab"\n[runs]\nrepos = ["%s"]\n' % self.dir))
        self.assertEqual((c.runs.repos, c.runs.firstmate), ([self.dir], False))

    def test_gh_is_a_program_or_a_list_of_words(self):
        base = '[herdr]\nsession = "lab"\n[runs]\nrepos = ["%s"]\n' % self.dir
        self.assertEqual(load(self.write(base + 'gh = "/opt/bin/gh"\n')).runs.gh, ["/opt/bin/gh"])
        self.assertEqual(load(self.write(base + 'gh = ["env", "GH_HOST=github.com", "gh"]\n')).runs.gh[-1], "gh")
        for bad in ("[]", '""', "1"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ConfigError, r"\[runs\] gh must be a program"):
                load(self.write(base + "gh = %s\n" % bad))

    def test_a_watch_command_has_a_run_word(self):
        base = '[herdr]\nsession = "lab"\n[runs]\nrepos = ["%s"]\n' % self.dir
        self.assertIsNone(load(self.write(base)).runs.watch)
        # A string is split into words as a shell would, quotes kept together.
        self.assertEqual(load(self.write(base + 'watch_command = "/opt/w {run}"\n')).runs.watch, ["/opt/w", "{run}"])
        quoted = load(self.write(base + 'watch_command = "\'/opt/my watch\' --run={run} \\"a b\\""\n'))
        self.assertEqual(quoted.runs.watch, ["/opt/my watch", "--run={run}", "a b"])
        listed = load(self.write(base + 'watch_command = ["/opt/w", "--run={run}"]\n'))
        self.assertEqual(listed.runs.watch, ["/opt/w", "--run={run}"])

    def test_runs_errors(self):
        herdr = '[herdr]\nsession = "x"\n'
        cases = [
            ("[runs]\n", "no repos, and no \\[firstmate\\]"),
            ('[runs]\nrepos = "/x"\n', "repos must be a list of absolute paths"),
            ('[runs]\nrepos = ["rel"]\n', "repos must be a list of absolute paths"),
            ('[runs]\nrepos = ["/nonexistent"]\n', "/nonexistent is not a directory"),
            ('[runs]\nrepos = ["%s"]\nfirstmate = 1\n' % self.dir, "firstmate must be true or false"),
            ('[runs]\nrepos = ["%s"]\npoll = 5\n' % self.dir, "\\[runs\\] poll must be 10 to 300"),
            ('[runs]\nrepos = ["%s"]\nidle = 10\n' % self.dir, "\\[runs\\] idle must be 30 to 3600"),
            ('[runs]\nrepos = ["%s"]\npoll = 60\nidle = 30\n' % self.dir, "idle must be at least its poll"),
            ('[runs]\nrepos = ["%s"]\ncommand = []\n' % self.dir, "command must be a program"),
            ('[runs]\nrepos = ["%s"]\nwho = 1\n' % self.dir, "unknown key in \\[runs\\] 'who'"),
            ('[runs]\nrepos = ["%s"]\nwatch_command = "/opt/watch"\n' % self.dir, "watch_command must hold {run}"),
            ('[runs]\nrepos = ["%s"]\nwatch_command = []\n' % self.dir, "watch_command must be a program"),
            ('[runs]\nrepos = ["%s"]\nwatch_command = " "\n' % self.dir, "watch_command must be a program"),
            (
                '[runs]\nrepos = ["%s"]\nwatch_command = "/opt/w \\"{run}"\n' % self.dir,
                "watch_command cannot be split into words",
            ),
        ]
        for text, error in cases:
            with self.subTest(text=text), self.assertRaisesRegex(ConfigError, error):
                load(self.write(herdr + text))
        with self.assertRaisesRegex(ConfigError, "runs must be a table"):
            load(self.write("runs = 1\n" + herdr))


class CommandTests(unittest.TestCase):
    """The installed-style launcher, run in isolated mode as the unit runs it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.env = dict(os.environ, XDG_CONFIG_HOME=os.path.join(self.dir, "config"), XDG_RUNTIME_DIR=self.dir)

    def agents(self, *args):
        return subprocess.run(
            [os.path.join(REPO, "agents.py"), *args], capture_output=True, text=True, env=self.env, timeout=30
        )

    def test_refuses_to_run_without_a_config(self):
        for command in ("run", "show"):
            with self.subTest(command=command):
                done = self.agents(command)
                self.assertEqual(done.returncode, 2)
                self.assertIn("agents.toml does not exist; the agent app runs only once you write it", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "screenpad")))

    def test_show(self):
        herdr = fake_herdr(self.dir)
        write_json(
            os.path.join(self.dir, "agents.json"),
            [
                {"agent": "claude", "agent_status": "blocked", "pane_id": "w1:p1", "cwd": "/w/api"},
                {"agent": "codex", "agent_status": "working", "pane_id": "w2:p1", "cwd": "/w/web"},
            ],
        )
        code = os.path.join(self.dir, "fm")
        fake_bearings(code)
        model = os.path.join(code, "bin", "model.json")
        write_json(
            model,
            {
                "schema": "fm-bearings.v1",
                "decisions_open": [{"id": "d1"}],
                "contributions": {"captain": [{"id": "c1"}]},
                "endpoints": [{"id": "fix-api", "backend": "herdr", "target": "lab:w1:p1"}],
            },
        )
        path = os.path.join(self.dir, "agents.toml")
        with open(path, "w") as f:
            f.write(
                '[herdr]\ncommand = "%s"\nsession = "lab"\n[firstmate]\nhome = "%s"\ncode = "%s"\n'
                % (herdr, self.dir, code)
            )
        os.makedirs(os.path.join(self.dir, "data"))
        with open(os.path.join(self.dir, "data", "projects.md"), "w") as f:
            f.write("- api [no-mistakes +yolo] - the API\n- site [direct-PR] - the site\n")
        done = self.agents("show", "--config", path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            done.stdout.splitlines(),
            [
                "Herdr session lab: 2 agents · 1 blocked · 1 working",
                "  w1:p1    claude   blocked    fix-api",
                "  w2:p1    codex    working    -",
                "Captain's Call: 2 waiting",
                "Projects: api (validated · auto-merge · desktop first · opus), "
                "site (plain PR · you merge · desktop first · opus)",
            ],
        )
        done = self.agents("show", "--json", "--config", path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('"page": "agents"', done.stdout)
        self.assertIn('"page": "projects"', done.stdout)
        write_json(os.path.join(self.dir, "agents.json"), "down")
        done = self.agents("show", "--config", path)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Herdr unavailable", done.stdout)

    def test_show_runs_quota_axi_for_the_usage_tile(self):
        herdr = fake_herdr(self.dir)
        quota = write_script(
            os.path.join(self.dir, "quota-axi"),
            """
            import json, sys
            assert sys.argv[1:] == ["--json"], sys.argv
            print(json.dumps({"schemaVersion": 5, "providers": [
                {"provider": "claude", "windows": [],
                 "state": {"status": "auth_required", "error": "credentials_invalid"}},
                {"provider": "codex", "windows": [{"id": "window:720h", "percentRemaining": 87,
                                                   "resetsAt": "2026-12-26T10:15:33.000Z"}]},
            ]}))
            """,
        )
        path = os.path.join(self.dir, "agents.toml")
        with open(path, "w") as f:
            f.write('[herdr]\ncommand = "%s"\nsession = "lab"\n[usage]\ncommand = "%s"\n' % (herdr, quota))
        done = self.agents("show", "--config", path)
        lines = done.stdout.splitlines()
        usage = next(i for i, line in enumerate(lines) if line.startswith("Usage: "))
        self.assertEqual(lines[usage].split(" | ")[1], "claude no data: credentials invalid")
        self.assertTrue(lines[usage].startswith("Usage: codex 87% ↻"), lines[usage])
        self.assertIn("  codex    30-day window     87% left", lines)
        self.assertIn("  claude   no data: credentials invalid", lines)
        done = self.agents("show", "--json", "--config", path)
        self.assertIn('"tile": "usage"', done.stdout)
        self.assertIn('"page": "limits"', done.stdout)


class RemoteConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.script = os.path.join(tmp.name, "viewer.py")
        with open(self.script, "w") as f:
            f.write("pass\n")

    def runs(self, **runs):
        data = {"herdr": {"session": "default"}, "runs": runs}
        return parse("agents.toml", data).runs

    def remote(self, **table):
        base = {"name": "desktop", "ssh": "desktop", "home": "/home/m/fm"}
        return self.runs(remote=[dict(base, **table)]).remotes[0]

    def test_a_remote_alone_is_enough_for_the_runs_page(self):
        runs = self.runs(remote=[{"name": "desktop", "ssh": "desktop", "repos": ["/srv/api/"]}])
        self.assertEqual(runs.repos, [])
        r = runs.remotes[0]
        self.assertEqual((r.name, r.ssh, r.home, r.code, r.repos), ("desktop", "desktop", None, None, ["/srv/api"]))
        self.assertEqual((r.command, r.terminal, r.watch_script), (["no-mistakes"], None, None))

    def test_every_setting(self):
        r = self.remote(
            code="/opt/fm",
            repos=["/srv/api"],
            command="/opt/bin/no-mistakes",
            terminal="term -x 'bash -c {command}'",
            watch_script=self.script,
        )
        self.assertEqual(
            (r.home, r.code, r.repos, r.command), ("/home/m/fm", "/opt/fm", ["/srv/api"], ["/opt/bin/no-mistakes"])
        )
        self.assertEqual((r.terminal, r.watch_script), (["term", "-x", "bash -c {command}"], self.script))
        self.assertEqual(self.remote().code, "/home/m/fm")  # the checkout is the home by default
        with self.assertRaisesRegex(ConfigError, "unknown key in \\[runs\\] 'machine'"):
            self.runs(machine="desk", remote=[{"name": "n", "ssh": "h", "home": "/h"}])

    def test_errors(self):
        bad: list[tuple[dict, str]] = [
            ({"name": "a b"}, "name must be a short name"),
            ({"ssh": "-oProxyCommand=x"}, "ssh must be an ssh target"),
            ({"ssh": "host name"}, "ssh must be an ssh target"),
            ({"ssh": 3}, "ssh must be an ssh target"),
            ({"home": "relative"}, "home must be an absolute path"),
            ({"home": None, "code": "/c", "repos": ["/r"]}, "code needs home"),
            ({"home": None}, "no repos and no home"),
            ({"repos": ["rel"]}, "repos must be a list of absolute paths"),
            ({"terminal": ["t", "{command}"]}, "terminal and watch_script go together"),
            ({"watch_script": "/x"}, "terminal and watch_script go together"),
            ({"terminal": ["t"], "watch_script": "SCRIPT"}, "terminal must hold {command}"),
            ({"terminal": ["t", "{command}"], "watch_script": "/nonexistent.py"}, "watch_script must be a file"),
            ({"command": []}, "[[runs.remote]] command"),
            ({"color": "red"}, "unknown key in [[runs.remote]] 'color'"),
        ]
        for table, message in bad:
            table = {k: (self.script if v == "SCRIPT" else v) for k, v in table.items()}
            base = {"name": "desktop", "ssh": "desktop", "home": "/home/m/fm"}
            base.update(table)
            if base.get("home", 1) is None:
                del base["home"]
            with self.assertRaisesRegex(ConfigError, message.replace("[", r"\[").replace("]", r"\]")):
                self.runs(remote=[base])
        two = [{"name": "d", "ssh": "d", "home": "/h"}] * 2
        with self.assertRaisesRegex(ConfigError, "two .* are named d"):
            self.runs(remote=two)
        with self.assertRaisesRegex(ConfigError, "array of tables"):
            self.runs(remote={"name": "d"})

    def test_without_a_remote_the_runs_config_is_what_it_was(self):
        with self.assertRaisesRegex(ConfigError, "no repos, and no"):
            self.runs()
        self.assertEqual(self.runs(repos=[os.path.dirname(self.script)]).remotes, [])


if __name__ == "__main__":
    unittest.main()
