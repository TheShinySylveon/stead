"""Print or install the weekly local jobs. No remote writes.

Friday at 16:00 this checkout syncs GitHub read-only, assembles the digest if
the cache changed, then assembles the maintenance note. With `--project`, it
also assembles that project's status. Nothing is posted.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import sys
from datetime import datetime, UTC
from pathlib import Path

TASK_NAME = "SteadWeekly"
MONITOR_TASK_NAME = "SteadMonitor"
DARWIN_WEEKLY_LABEL = "dev.stead.weekly"
DARWIN_MONITOR_LABEL = "dev.stead.monitor"
LINUX_WEEKLY_UNIT = "stead-weekly"
LINUX_MONITOR_UNIT = "stead-monitor"
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
# The folder that holds the Stead code (`ctx/` and `stead/`), where the
# scheduled command runs so `python -m stead` resolves. The store is a separate
# `--root`, so the two folders may differ (as they do for a dogfood run).
_CODE_DIR = str(Path(__file__).resolve().parents[1])


def _stead(store: str) -> str:
    """The `python -m stead` prefix for a scheduled call, pointed at a store."""
    return f'"{sys.executable}" -m stead --root "{store}"'


def _posix_dq(value: str) -> str:
    """Double-quote a path for POSIX sh, escaping command/var expansions."""
    escaped = value.replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'"{escaped}"'


def _stead_posix(store: str) -> str:
    return f"{_posix_dq(sys.executable)} -m stead --root {_posix_dq(store)}"


class ScheduleError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def weekly_command(root: Path, project: str | None = None, *,
                   watch: bool = False, merge: bool = False) -> str:
    """One command a scheduler can run. It changes into the code folder and
    points every `stead` call at the store with `--root`."""
    if merge and not watch:
        raise ScheduleError("--merge needs --watch")
    stead = _stead(str(root))
    command = (
        f'cd /d "{_CODE_DIR}" && {stead} sync github --limit 30 --digest '
        f'&& {stead} factory run --factory context-maintenance --shadow'
    )
    if project:
        project = project.strip()
        if not _PROJECT.match(project):
            raise ScheduleError("project must be a plain id, not a shell fragment")
        command += (
            f' && {stead} factory run --factory weekly-project-status '
            f'--project {project} --shadow'
        )
    if watch:
        command += (
            f' && {stead} factory watch --build --publish'
            + (" --merge" if merge else "")
        )
    return command


def monitor_command(root: Path, *, watch: bool = True, merge: bool = False) -> str:
    """The shorter monitor cadence (Windows `cmd` syntax): read-only sync, then
    auto-draft any new spec, then watch/build enabled specs. The weekly digest
    and maintenance jobs stay on the weekly schedule."""
    if merge and not watch:
        raise ScheduleError("--merge needs --watch")
    stead = _stead(str(root))
    command = (f'cd /d "{_CODE_DIR}" && {stead} sync github --limit 30'
               f' && {stead} spec draft --all')
    if watch:
        command += (f' && {stead} factory watch --build --publish'
                    + (" --merge" if merge else ""))
    return command


def _weekly_posix(root: Path, project: str | None = None, *,
                  watch: bool = False, merge: bool = False) -> str:
    if merge and not watch:
        raise ScheduleError("--merge needs --watch")
    stead = _stead_posix(str(root))
    command = (
        f"cd {_posix_dq(_CODE_DIR)} && {stead} sync github --limit 30 --digest "
        f"&& {stead} factory run --factory context-maintenance --shadow"
    )
    if project:
        project = project.strip()
        if not _PROJECT.match(project):
            raise ScheduleError("project must be a plain id, not a shell fragment")
        command += (
            f" && {stead} factory run --factory weekly-project-status "
            f"--project {project} --shadow"
        )
    if watch:
        command += (
            f" && {stead} factory watch --build --publish"
            + (" --merge" if merge else "")
        )
    return (
        f"({command}) && {stead} schedule record --job weekly --ok --summary \"completed\" "
        f"|| {stead} schedule record --job weekly --failed --error \"weekly job failed\""
    )


def _monitor_posix(root: Path, *, watch: bool = True, merge: bool = False) -> str:
    """The monitor command in POSIX syntax, for the cron line."""
    if merge and not watch:
        raise ScheduleError("--merge needs --watch")
    stead = _stead_posix(str(root))
    command = (f"cd {_posix_dq(_CODE_DIR)} && {stead} sync github --limit 30"
               f" && {stead} spec draft --all")
    if watch:
        command += (f" && {stead} factory watch --build --publish"
                    + (" --merge" if merge else ""))
    return (
        f"({command}) && {stead} schedule record --job monitor --ok --summary \"completed\" "
        f"|| {stead} schedule record --job monitor --failed --error \"monitor job failed\""
    )


def monitor_launcher_path(root: Path) -> Path:
    """Short, stable path for the monitor task. Distinct from the weekly job."""
    return root / "private" / "run-monitor.cmd"


def monitor_show(root: Path, *, interval: str = "hourly", watch: bool = True,
                 merge: bool = False) -> str:
    """The command a shorter scheduler runs, printed with the cron/task line."""
    if interval not in ("hourly", "daily"):
        raise ScheduleError("interval must be hourly or daily")
    if interval == "hourly":
        cron, schtasks = "0 * * * *", "HOURLY"
    else:
        cron, schtasks = "0 9 * * *", "DAILY /ST 09:00"
    return (
        f"Monitor ({interval}), from {root}\n"
        f"Read-only sync, then an auto-draft of new specs, then a watched "
        f"build + publish for enabled specs. Nothing merges unless the repo "
        f"says reach: merge.\n\n"
        "Windows Task Scheduler (install writes this to "
        "private/run-monitor.cmd):\n"
        f'schtasks /Create /TN SteadMonitor /SC {schtasks} '
        f'/TR "cmd /c \\"{monitor_launcher_path(root)}\\"" /F\n\n'
        f"cron:\n{cron} {_monitor_posix(root, watch=watch, merge=merge)}\n"
    )


def launcher_path(root: Path) -> Path:
    """Short, stable path for Task Scheduler. The command itself is too long."""
    return root / "private" / "run-weekly.cmd"


def _write_launcher(root: Path, command: str, name: str = "run-weekly.cmd",
                    job: str = "weekly") -> Path:
    path = root / "private" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    stead = _stead(str(root))
    script = (
        "@echo off\r\n"
        f"{command}\r\n"
        "if errorlevel 1 (\r\n"
        f'  {stead} schedule record --job {job} --failed --error "{job} job failed"\r\n'
        "  exit /b 1\r\n"
        ")\r\n"
        f'{stead} schedule record --job {job} --ok --summary "completed"\r\n'
    )
    path.write_text(script, encoding="utf-8")
    return path


def show(root: Path, project: str | None = None, *, watch: bool = False,
         merge: bool = False) -> str:
    command = weekly_command(root, project, watch=watch, merge=merge)
    extra = f", and {project}'s status" if project else ""
    build = ", and a model build + PR for every watched spec" if watch else ""
    merged = " A merged PR needs reach: merge and green checks." if merge else ""
    return (
        f"Weekly Friday 16:00, from {root}\n"
        f"Read-only sync, a local digest if the cache changed, a maintenance\n"
        f"draft{extra}{build}.{merged} Nothing runs in shadow.\n\n"
        f"Command:\n{command}\n\n"
        "Windows (install writes this to private/run-weekly.cmd so the task\n"
        "command stays under the 261 character limit):\n"
        f'schtasks /Create /TN {TASK_NAME} /SC WEEKLY /D FRI /ST 16:00 '
        f'/TR "cmd /c \\"{launcher_path(root)}\\"" /F\n\n'
        "cron:\n"
        f"0 16 * * 5 {_weekly_posix(root, project, watch=watch, merge=merge)}\n"
    )


def _write_posix_launcher(root: Path, posix_command: str, name: str = "run-weekly.sh") -> Path:
    path = root / "private" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    script = f"#!/bin/sh\n{posix_command}\n"
    path.write_text(script, encoding="utf-8", newline="\n")
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass  # chmod is best-effort on platforms without POSIX permission bits
    return path


def _systemd_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _install_darwin(
    root: Path,
    *,
    label: str,
    launcher: Path,
    calendar: dict[str, int],
    home: Path | None,
    runner,
) -> str:
    base_home = Path(home) if home is not None else Path.home()
    agents_dir = base_home / "Library" / "LaunchAgents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    plist_path = agents_dir / f"{label}.plist"
    plist_data = {
        "Label": label,
        "ProgramArguments": ["/bin/sh", str(launcher)],
        "StartCalendarInterval": calendar,
        "StandardOutPath": str(root / "private" / f"{label}.out.log"),
        "StandardErrorPath": str(root / "private" / f"{label}.err.log"),
        "RunAtLoad": False,
    }
    plist_path.write_bytes(plistlib.dumps(plist_data, fmt=plistlib.FMT_XML))
    run = runner or _run
    run(["launchctl", "load", "-w", str(plist_path)])
    return label


def _install_linux(
    *,
    unit_base: str,
    description: str,
    launcher: Path,
    on_calendar: str,
    home: Path | None,
    runner,
) -> str:
    base_home = Path(home) if home is not None else Path.home()
    unit_dir = base_home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    service_path = unit_dir / f"{unit_base}.service"
    timer_path = unit_dir / f"{unit_base}.timer"
    service_text = (
        "[Unit]\n"
        f"Description={description}\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart=/bin/sh {_systemd_quote(str(launcher))}\n"
    )
    timer_text = (
        "[Unit]\n"
        f"Description={description} timer\n\n"
        "[Timer]\n"
        f"OnCalendar={on_calendar}\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    service_path.write_text(service_text, encoding="utf-8", newline="\n")
    timer_path.write_text(timer_text, encoding="utf-8", newline="\n")
    timer_unit = f"{unit_base}.timer"
    run = runner or _run
    run(["systemctl", "--user", "daemon-reload"])
    run(["systemctl", "--user", "enable", "--now", timer_unit])
    return timer_unit


def install(root: Path, *, runner=None, platform: str | None = None,
            project: str | None = None, watch: bool = False,
            merge: bool = False, home: Path | None = None) -> str:
    """Create the current user's weekly task. Does not touch GitHub itself."""
    plat = (platform or sys.platform).lower()
    if plat == "win32":
        command = weekly_command(root, project, watch=watch, merge=merge)
        launcher = _write_launcher(root, command)
        trigger = f'cmd /c "{launcher}"'
        if len(trigger) > 261:
            raise ScheduleError("the launcher path is too long for Task Scheduler")
        argv = [
            "schtasks", "/Create", "/TN", TASK_NAME, "/SC", "WEEKLY", "/D", "FRI",
            "/ST", "16:00", "/TR", trigger, "/F",
        ]
        run = runner or _run
        run(argv)
        return TASK_NAME
    if plat == "darwin":
        posix_cmd = _weekly_posix(root, project, watch=watch, merge=merge)
        launcher = _write_posix_launcher(root, posix_cmd, name="run-weekly.sh")
        return _install_darwin(
            root,
            label=DARWIN_WEEKLY_LABEL,
            launcher=launcher,
            calendar={"Weekday": 5, "Hour": 16, "Minute": 0},
            home=home,
            runner=runner,
        )
    if plat == "linux" or plat.startswith("linux"):
        posix_cmd = _weekly_posix(root, project, watch=watch, merge=merge)
        launcher = _write_posix_launcher(root, posix_cmd, name="run-weekly.sh")
        return _install_linux(
            unit_base=LINUX_WEEKLY_UNIT,
            description="Stead weekly local sync and factory drafts",
            launcher=launcher,
            on_calendar="Fri *-*-* 16:00:00",
            home=home,
            runner=runner,
        )
    raise ScheduleError(
        f"unsupported platform for schedule install: {plat}. Use `stead schedule show` for the cron line."
    )


def install_monitor(root: Path, *, runner=None, platform: str | None = None,
                    interval: str = "hourly", watch: bool = True,
                    merge: bool = False, home: Path | None = None) -> str:
    """Create the current user's shorter monitor task (Windows, macOS, or Linux)."""
    if interval not in ("hourly", "daily"):
        raise ScheduleError("interval must be hourly or daily")
    if merge and not watch:
        raise ScheduleError("--merge needs --watch")
    plat = (platform or sys.platform).lower()
    if plat == "win32":
        command = monitor_command(root, watch=watch, merge=merge)
        launcher = _write_launcher(root, command, name="run-monitor.cmd", job="monitor")
        trigger = f'cmd /c "{launcher}"'
        if len(trigger) > 261:
            raise ScheduleError("the launcher path is too long for Task Scheduler")
        if interval == "hourly":
            argv = ["schtasks", "/Create", "/TN", MONITOR_TASK_NAME,
                    "/SC", "HOURLY", "/TR", trigger, "/F"]
        else:
            argv = ["schtasks", "/Create", "/TN", MONITOR_TASK_NAME,
                    "/SC", "DAILY", "/ST", "09:00", "/TR", trigger, "/F"]
        run = runner or _run
        run(argv)
        return MONITOR_TASK_NAME
    if plat == "darwin":
        posix_cmd = _monitor_posix(root, watch=watch, merge=merge)
        launcher = _write_posix_launcher(root, posix_cmd, name="run-monitor.sh")
        calendar = {"Minute": 0} if interval == "hourly" else {"Hour": 9, "Minute": 0}
        return _install_darwin(
            root,
            label=DARWIN_MONITOR_LABEL,
            launcher=launcher,
            calendar=calendar,
            home=home,
            runner=runner,
        )
    if plat == "linux" or plat.startswith("linux"):
        posix_cmd = _monitor_posix(root, watch=watch, merge=merge)
        launcher = _write_posix_launcher(root, posix_cmd, name="run-monitor.sh")
        on_calendar = "hourly" if interval == "hourly" else "*-*-* 09:00:00"
        return _install_linux(
            unit_base=LINUX_MONITOR_UNIT,
            description=f"Stead {interval} monitor cadence",
            launcher=launcher,
            on_calendar=on_calendar,
            home=home,
            runner=runner,
        )
    raise ScheduleError(
        f"unsupported platform for schedule install: {plat}. Use `stead schedule show --interval` for the cron line."
    )


def uninstall(
    root: Path,
    *,
    job: str = "all",
    platform: str | None = None,
    home: Path | None = None,
    runner=None,
) -> dict:
    """Remove installed weekly and/or monitor scheduled jobs across win32, darwin, and linux."""
    job_name = (job or "all").strip().lower()
    if job_name not in ("all", "weekly", "monitor"):
        raise ScheduleError(f"unknown job {job!r} (expected weekly, monitor, or all)")
    targets = ("weekly", "monitor") if job_name == "all" else (job_name,)
    plat = (platform or sys.platform).lower()
    run = runner or _run
    base_home = Path(home) if home is not None else Path.home()
    removed: list[str] = []
    files_removed: list[str] = []

    def _unlink(path: Path) -> None:
        if path.is_file() or path.is_symlink():
            path.unlink()
            files_removed.append(str(path))

    if plat == "win32":
        specs = {
            "weekly": (TASK_NAME, root / "private" / "run-weekly.cmd"),
            "monitor": (MONITOR_TASK_NAME, root / "private" / "run-monitor.cmd"),
        }
        for target in targets:
            task_name, launcher = specs[target]
            try:
                run(["schtasks", "/Delete", "/TN", task_name, "/F"])
                removed.append(task_name)
            except ScheduleError:
                if job_name != "all":
                    raise
            _unlink(launcher)
        return {
            "ok": True,
            "platform": "windows",
            "job": job_name,
            "removed": removed,
            "files_removed": files_removed,
        }

    if plat == "darwin":
        agents_dir = base_home / "Library" / "LaunchAgents"
        specs = {
            "weekly": (DARWIN_WEEKLY_LABEL, root / "private" / "run-weekly.sh"),
            "monitor": (DARWIN_MONITOR_LABEL, root / "private" / "run-monitor.sh"),
        }
        for target in targets:
            label, launcher = specs[target]
            plist_path = agents_dir / f"{label}.plist"
            if plist_path.is_file() or plist_path.is_symlink():
                run(["launchctl", "unload", "-w", str(plist_path)])
                _unlink(plist_path)
                removed.append(label)
            _unlink(launcher)
        return {
            "ok": True,
            "platform": "darwin",
            "job": job_name,
            "removed": removed,
            "files_removed": files_removed,
        }

    if plat == "linux" or plat.startswith("linux"):
        unit_dir = base_home / ".config" / "systemd" / "user"
        specs = {
            "weekly": (LINUX_WEEKLY_UNIT, root / "private" / "run-weekly.sh"),
            "monitor": (LINUX_MONITOR_UNIT, root / "private" / "run-monitor.sh"),
        }
        touched_systemd = False
        for target in targets:
            unit_base, launcher = specs[target]
            timer_unit = f"{unit_base}.timer"
            service_path = unit_dir / f"{unit_base}.service"
            timer_path = unit_dir / timer_unit
            if timer_path.is_file() or service_path.is_file():
                run(["systemctl", "--user", "disable", "--now", timer_unit])
                _unlink(timer_path)
                _unlink(service_path)
                removed.append(timer_unit)
                touched_systemd = True
            _unlink(launcher)
        if touched_systemd:
            run(["systemctl", "--user", "daemon-reload"])
        return {
            "ok": True,
            "platform": "linux",
            "job": job_name,
            "removed": removed,
            "files_removed": files_removed,
        }

    raise ScheduleError(f"unsupported platform for schedule uninstall: {plat}")


HEALTH_FILE = "private/schedule-health.jsonl"
KNOWN_JOBS = ("weekly", "monitor")


def health_path(root: Path) -> Path:
    return root / HEALTH_FILE


def record_job_run(root: Path, job: str, *, ok: bool, summary: str = "",
                   error: str = "", duration_s: float = 0.0,
                   timestamp: str | None = None) -> dict:
    """Append one scheduled job execution record to ``private/schedule-health.jsonl``."""
    job_name = (job or "").strip().lower()
    if job_name not in KNOWN_JOBS:
        raise ScheduleError(f"unknown scheduled job {job!r} (expected weekly or monitor)")
    entry = {
        "job": job_name,
        "timestamp": timestamp or datetime.now(UTC).isoformat(timespec="seconds"),
        "ok": bool(ok),
        "exit_status": 0 if ok else 1,
        "summary": (summary or "").strip()[:300],
        "error": (error or "").strip()[:500],
        "duration_s": round(max(0.0, float(duration_s)), 2),
    }
    path = health_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def job_status(root: Path, *, limit: int = 20) -> dict:
    """Read local scheduled job health offline from ``private/schedule-health.jsonl``."""
    path = health_path(root)
    entries: list[dict] = []
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("job") in KNOWN_JOBS:
                    entries.append(rec)
        except OSError:
            entries = []

    jobs: dict[str, dict] = {}
    for name in KNOWN_JOBS:
        job_entries = [e for e in entries if e.get("job") == name]
        if not job_entries:
            jobs[name] = {
                "job": name,
                "total_runs": 0,
                "last_run": None,
                "last_ok": None,
                "exit_status": None,
                "last_summary": "",
                "last_error": "",
                "consecutive_failures": 0,
            }
            continue
        latest = job_entries[-1]
        consec = 0
        for rec in reversed(job_entries):
            if rec.get("ok"):
                break
            consec += 1
        last_err = ""
        for rec in reversed(job_entries):
            if not rec.get("ok") and rec.get("error"):
                last_err = str(rec["error"])
                break
        jobs[name] = {
            "job": name,
            "total_runs": len(job_entries),
            "last_run": latest.get("timestamp"),
            "last_ok": bool(latest.get("ok")),
            "exit_status": int(latest.get("exit_status", 0 if latest.get("ok") else 1)),
            "last_summary": str(latest.get("summary") or ""),
            "last_error": last_err,
            "consecutive_failures": consec,
        }

    recent = list(reversed(entries[-max(1, int(limit)):]))
    healthy = all(j["last_ok"] is not False for j in jobs.values())
    return {"jobs": jobs, "recent": recent, "healthy": healthy}


def _run(argv: list[str]) -> str:
    prog = argv[0] if argv else "scheduler"
    try:
        done = subprocess.run(argv, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        raise ScheduleError(detail or f"{prog} failed") from exc
    except FileNotFoundError as exc:
        raise ScheduleError(f"{prog} is not installed") from exc
    return done.stdout or ""
