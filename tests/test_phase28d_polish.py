"""Phase 28D tests: slop --diff/--staged/--github-annotations, worktree hooks, macOS/Linux schedules."""

from __future__ import annotations

import io
import json
import os
import plistlib
import stat
import subprocess
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

from ctx import ci_hooks, cli, db, objects, schedule, slop, ui


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class SlopGitDiffAndAnnotationsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        self.repo = Path(self._tmp.name) / "repo"
        self.root.mkdir(parents=True)
        self.repo.mkdir(parents=True)
        db.init_db(self.root)

        _git(self.repo, "init", "-b", "main")
        _git(self.repo, "config", "user.email", "dev@example.com")
        _git(self.repo, "config", "user.name", "Dev")

        # Initial commit contains untouched legacy slop that should not be flagged by later diffs
        (self.repo / "app.py").write_text(
            "def legacy():\n"
            "    try:\n"
            "        return 1\n"
            "    except:\n"
            "        return 0\n\n"
            "def greet():\n"
            "    return 'hi'\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "initial")

    def test_check_target_git_diff_and_github_annotations(self) -> None:
        (self.repo / "app.py").write_text(
            "def legacy():\n"
            "    try:\n"
            "        return 1\n"
            "    except:\n"
            "        return 0\n\n"
            "def greet():\n"
            "    print('debug')\n"
            "    try:\n"
            "        return 'hi'\n"
            "    except:\n"
            "        return 'err'\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "add slop in new hunk")

        res = slop.check_target(self.root, git_diff="HEAD~1..HEAD", cwd=self.repo)
        self.assertFalse(res["ok"])
        self.assertEqual(res["mode"], "git_diff")
        self.assertEqual(res["diff_range"], "HEAD~1..HEAD")
        self.assertEqual(res["hard_count"], 1)
        self.assertEqual(res["advisory_count"], 1)
        rules = {f["rule"]: f for f in res["findings"]}
        self.assertIn("bare-except", rules)
        self.assertIn("debug-print", rules)
        self.assertEqual(rules["debug-print"]["line"], 8)
        self.assertEqual(rules["bare-except"]["line"], 11)

        ann = slop.format_github_annotations(res["findings"])
        self.assertIn("::error file=app.py,line=11::[bare-except]", ann)
        self.assertIn("::warning file=app.py,line=8::[debug-print]", ann)

        # Both `stead slop --diff ... --github-annotations` and `stead slop check --diff ...` work
        old_cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            for argv in (
                ["--root", str(self.root), "slop", "--diff", "HEAD~1..HEAD", "--github-annotations"],
                ["--root", str(self.root), "slop", "check", "--diff", "HEAD~1..HEAD", "--github-annotations"],
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli.main(argv)
                self.assertEqual(rc, 1)
                out = buf.getvalue()
                self.assertIn("::error file=app.py,line=11::[bare-except]", out)
                self.assertIn("::warning file=app.py,line=8::[debug-print]", out)
        finally:
            os.chdir(old_cwd)

    def test_staged_diff_and_injection_guards(self) -> None:
        # Reject flag injection and NUL bytes
        for bad in ("-v", "--output=/tmp/x", "HEAD~1\x00..HEAD", "HEAD\n--stat"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    slop.check_target(self.root, git_diff=bad, cwd=self.repo)

        with self.assertRaises(ValueError):
            slop.check_target(self.root, git_diff="HEAD~1..HEAD", staged=True, cwd=self.repo)

        # Stage only an advisory print -> ok=True, exit code 0
        (self.repo / "staged_only.py").write_text("print('staged')\n", encoding="utf-8")
        _git(self.repo, "add", "staged_only.py")

        res = slop.check_target(self.root, staged=True, cwd=self.repo)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "git_diff")
        self.assertEqual(res["diff_range"], "--staged")
        self.assertEqual(res["hard_count"], 0)
        self.assertEqual(res["advisory_count"], 1)

        old_cwd = os.getcwd()
        try:
            os.chdir(self.repo)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "slop", "--staged", "--github-annotations"])
            self.assertEqual(rc, 0)
            self.assertIn("::warning file=staged_only.py,line=1::[debug-print]", buf.getvalue())
        finally:
            os.chdir(old_cwd)


class WorktreeHookInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        self.main_repo = Path(self._tmp.name) / "main-repo"
        self.wt_dir = Path(self._tmp.name) / "wt-feature"
        self.root.mkdir(parents=True)
        self.main_repo.mkdir(parents=True)
        db.init_db(self.root)

        _git(self.main_repo, "init", "-b", "main")
        _git(self.main_repo, "config", "user.email", "dev@example.com")
        _git(self.main_repo, "config", "user.name", "Dev")
        (self.main_repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        _git(self.main_repo, "add", "-A")
        _git(self.main_repo, "commit", "-m", "init")
        _git(self.main_repo, "worktree", "add", "-b", "feat/wt", str(self.wt_dir))

        objects.write_object(
            self.root,
            "repo",
            self.root / "context" / "repos" / "wt-repo.md",
            {
                "id": "repo-wt",
                "type": "repo",
                "title": "WT Repo",
                "created": "2026-12-03",
                "updated": "2026-12-03",
                "status": "active",
                "kind": "own",
                "code_path": str(self.wt_dir),
            },
            "# WT Repo\n",
        )

    def test_install_pre_push_hook_resolves_git_worktree_commondir(self) -> None:
        self.assertTrue((self.wt_dir / ".git").is_file())
        res = ci_hooks.install_pre_push_hook(self.root, "repo-wt")
        self.assertTrue(res["ok"])
        hook_path = Path(res["hook_path"])
        expected = (self.main_repo / ".git" / "hooks" / "pre-push").resolve()
        self.assertEqual(hook_path.resolve(), expected)
        self.assertTrue(hook_path.is_file())
        self.assertIn(ci_hooks.STEAD_HOOK_MARKER, hook_path.read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(hook_path.stat().st_mode), 0o700)

    def test_install_pre_push_hook_resolves_relative_gitdir_pointer(self) -> None:
        rel_wt = Path(self._tmp.name) / "rel-wt"
        rel_wt.mkdir()
        gitdir_target = Path(self._tmp.name) / "shared-git" / "worktrees" / "rel-wt"
        common_git = Path(self._tmp.name) / "shared-git"
        gitdir_target.mkdir(parents=True)
        (gitdir_target / "commondir").write_text("../..\n", encoding="utf-8")
        (rel_wt / ".git").write_text("gitdir: ../shared-git/worktrees/rel-wt\n", encoding="utf-8")
        objects.write_object(
            self.root,
            "repo",
            self.root / "context" / "repos" / "rel-wt.md",
            {
                "id": "repo-rel-wt",
                "type": "repo",
                "title": "Rel WT",
                "created": "2026-12-03",
                "updated": "2026-12-03",
                "status": "active",
                "kind": "own",
                "code_path": str(rel_wt),
            },
            "# Rel WT\n",
        )
        res = ci_hooks.install_pre_push_hook(self.root, "repo-rel-wt")
        self.assertEqual(Path(res["hook_path"]).resolve(), (common_git / "hooks" / "pre-push").resolve())

    def test_github_action_uses_github_annotations_flag(self) -> None:
        wf = ci_hooks.render_github_action()
        self.assertIn("stead slop check --diff HEAD~1..HEAD --github-annotations", wf)


class CrossPlatformScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "ws"
        self.home = Path(self._tmp.name) / "home"
        self.root.mkdir(parents=True)
        self.home.mkdir(parents=True)
        db.init_db(self.root)

    def test_darwin_install_and_uninstall_weekly_and_monitor(self) -> None:
        calls: list[list[str]] = []
        weekly_name = schedule.install(
            self.root, platform="darwin", home=self.home, runner=lambda argv: calls.append(argv) or "",
        )
        self.assertEqual(weekly_name, "dev.stead.weekly")
        weekly_plist = self.home / "Library" / "LaunchAgents" / "dev.stead.weekly.plist"
        weekly_sh = self.root / "private" / "run-weekly.sh"
        self.assertTrue(weekly_plist.is_file())
        self.assertTrue(weekly_sh.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(weekly_sh.stat().st_mode), 0o700)
        parsed = plistlib.loads(weekly_plist.read_bytes())
        self.assertEqual(parsed["Label"], "dev.stead.weekly")
        self.assertEqual(parsed["StartCalendarInterval"], {"Weekday": 5, "Hour": 16, "Minute": 0})
        self.assertEqual(calls[0], ["launchctl", "load", "-w", str(weekly_plist)])

        mon_name = schedule.install_monitor(
            self.root,
            interval="hourly",
            platform="darwin",
            home=self.home,
            runner=lambda argv: calls.append(argv) or "",
        )
        self.assertEqual(mon_name, "dev.stead.monitor")
        mon_plist = self.home / "Library" / "LaunchAgents" / "dev.stead.monitor.plist"
        parsed_mon = plistlib.loads(mon_plist.read_bytes())
        self.assertEqual(parsed_mon["StartCalendarInterval"], {"Minute": 0})

        # Daily monitor overwrites plist with Hour=9, Minute=0
        schedule.install_monitor(
            self.root,
            interval="daily",
            platform="darwin",
            home=self.home,
            runner=lambda argv: calls.append(argv) or "",
        )
        parsed_daily = plistlib.loads(mon_plist.read_bytes())
        self.assertEqual(parsed_daily["StartCalendarInterval"], {"Hour": 9, "Minute": 0})

        # Uninstall all
        uninst_calls: list[list[str]] = []
        res = schedule.uninstall(
            self.root,
            job="all",
            platform="darwin",
            home=self.home,
            runner=lambda argv: uninst_calls.append(argv) or "",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["removed"], ["dev.stead.weekly", "dev.stead.monitor"])
        self.assertFalse(weekly_plist.exists())
        self.assertFalse(mon_plist.exists())
        self.assertFalse(weekly_sh.exists())
        self.assertFalse((self.root / "private" / "run-monitor.sh").exists())
        self.assertIn(["launchctl", "unload", "-w", str(weekly_plist)], uninst_calls)
        self.assertIn(["launchctl", "unload", "-w", str(mon_plist)], uninst_calls)

    def test_linux_install_and_uninstall_weekly_and_monitor(self) -> None:
        calls: list[list[str]] = []
        weekly_unit = schedule.install(
            self.root, platform="linux", home=self.home, runner=lambda argv: calls.append(argv) or "",
        )
        self.assertEqual(weekly_unit, "stead-weekly.timer")
        unit_dir = self.home / ".config" / "systemd" / "user"
        w_svc = unit_dir / "stead-weekly.service"
        w_tmr = unit_dir / "stead-weekly.timer"
        self.assertTrue(w_svc.is_file())
        self.assertTrue(w_tmr.is_file())
        self.assertIn("OnCalendar=Fri *-*-* 16:00:00", w_tmr.read_text(encoding="utf-8"))
        self.assertIn("Persistent=true", w_tmr.read_text(encoding="utf-8"))
        self.assertEqual(calls[0], ["systemctl", "--user", "daemon-reload"])
        self.assertEqual(calls[1], ["systemctl", "--user", "enable", "--now", "stead-weekly.timer"])

        mon_unit = schedule.install_monitor(
            self.root,
            interval="daily",
            platform="linux",
            home=self.home,
            runner=lambda argv: calls.append(argv) or "",
        )
        self.assertEqual(mon_unit, "stead-monitor.timer")
        m_tmr = unit_dir / "stead-monitor.timer"
        self.assertIn("OnCalendar=*-*-* 09:00:00", m_tmr.read_text(encoding="utf-8"))

        uninst_calls: list[list[str]] = []
        res = schedule.uninstall(
            self.root,
            job="all",
            platform="linux",
            home=self.home,
            runner=lambda argv: uninst_calls.append(argv) or "",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["removed"], ["stead-weekly.timer", "stead-monitor.timer"])
        self.assertFalse(w_svc.exists())
        self.assertFalse(w_tmr.exists())
        self.assertFalse(m_tmr.exists())
        self.assertIn(["systemctl", "--user", "disable", "--now", "stead-weekly.timer"], uninst_calls)
        self.assertIn(["systemctl", "--user", "disable", "--now", "stead-monitor.timer"], uninst_calls)
        self.assertEqual(uninst_calls[-1], ["systemctl", "--user", "daemon-reload"])

    def test_win32_uninstall_and_unsupported_platform_guard(self) -> None:
        calls: list[list[str]] = []
        schedule.install(self.root, platform="win32", runner=lambda argv: calls.append(argv) or "")
        self.assertTrue((self.root / "private" / "run-weekly.cmd").is_file())
        res = schedule.uninstall(
            self.root, job="weekly", platform="win32", runner=lambda argv: calls.append(argv) or "",
        )
        self.assertEqual(res["removed"], ["SteadWeekly"])
        self.assertFalse((self.root / "private" / "run-weekly.cmd").exists())
        self.assertIn(["schtasks", "/Delete", "/TN", "SteadWeekly", "/F"], calls)

        with self.assertRaises(schedule.ScheduleError):
            schedule.install(self.root, platform="freebsd", runner=lambda argv: "")
        with self.assertRaises(schedule.ScheduleError):
            schedule.uninstall(self.root, platform="freebsd", runner=lambda argv: "")

    def test_cli_and_api_schedule_uninstall_parity(self) -> None:
        fake_res = {
            "ok": True,
            "platform": "darwin",
            "job": "weekly",
            "removed": ["dev.stead.weekly"],
            "files_removed": [],
        }
        with unittest.mock.patch("ctx.schedule.uninstall", return_value=fake_res) as m_uninst:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "schedule", "uninstall", "--job", "weekly", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue()), fake_res)
            m_uninst.assert_called_once_with(self.root.resolve(), job="weekly")

        with unittest.mock.patch("ctx.schedule.uninstall", return_value=fake_res) as m_uninst2:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--root", str(self.root), "schedule", "--uninstall", "--job", "weekly", "--json"])
            self.assertEqual(rc, 0)
            m_uninst2.assert_called_once_with(self.root.resolve(), job="weekly")

        with unittest.mock.patch("ctx.schedule.uninstall", return_value=fake_res) as m_api:
            status, body, _ct = ui.dispatch(
                self.root,
                "POST",
                "/api/schedule",
                {},
                {"action": "uninstall", "job": "weekly"},
                token_ok=True,
            )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), fake_res)
            m_api.assert_called_once_with(self.root, job="weekly")

        # Refused on shared server
        with unittest.mock.patch("ctx.ui.shared_server", return_value=True):
            status, _body, _ct = ui.dispatch(
                self.root,
                "POST",
                "/api/schedule",
                {},
                {"action": "uninstall", "job": "all"},
                token_ok=True,
            )
            self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
