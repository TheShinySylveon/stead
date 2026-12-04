"""Import a local email, calendar, or transcript file into the inbox.

No network. Nothing is written into context/. A person still triages the note.
"""

from __future__ import annotations

import email.policy
import html
import importlib
import re
from pathlib import Path

_ICS_UNFOLD = re.compile(r"\r?\n[ \t]")
MAX_IMPORT_BYTES = 2 * 1024 * 1024

_CUE_TIME_RE = re.compile(
    r"^(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*"
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})(?:\s.*)?$"
)
_VTT_VOICE_RE = re.compile(r"<v(?:\.[^>\s]+)?\s+([^>]+)>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?[^>]+>")
_LEADING_TS_RE = re.compile(r"^\[\d{2}:\d{2}(?::\d{2})?\]\s*")
_SPEAKER_PREFIX_RE = re.compile(r"^([A-Za-z][A-Za-z0-9._' -]{0,39}):\s+(.+)$")
_CHECKBOX_ACTION_RE = re.compile(r"^[-*]\s*\[\s*\]\s+(.+)$")
_TODO_ACTION_RE = re.compile(r"(?:^|[\s.;(])TODO\s*[:\-]\s*(.+)$", re.IGNORECASE)
_ACTION_LABEL_RE = re.compile(r"(?:^|[\s.;(])Action(?:\s+item)?\s*:\s*(.+)$", re.IGNORECASE)
_MENTION_WILL_RE = re.compile(r"(@[A-Za-z0-9_.-]+\s+will\s+[^.!?\n]+[.!?]?)", re.IGNORECASE)
_DECISION_RE = re.compile(r"(?:^|[\s.;(])(?:Decision|Agreed|Decided)\s*:\s*(.+)$", re.IGNORECASE)

_NON_SPEAKER_LABELS = frozenset({
    "todo", "action", "action item", "action items", "decision", "decisions",
    "agreed", "decided", "note", "notes", "from", "to", "cc", "date", "subject",
    "location", "description", "summary", "http", "https", "dtstart", "dtend",
    "kind", "language",
})


class InboxImportError(Exception):
    def __init__(self, message: str):
        super().__init__(message)


def import_file(root: Path, source: str) -> list[dict]:
    """Write one or more inbox notes from a local file. Returns their names."""
    path = Path(source)
    if not path.is_file():
        raise InboxImportError(f"file not found: {source}")
    try:
        if path.stat().st_size > MAX_IMPORT_BYTES:
            raise InboxImportError("file is too large to import (limit 2 MB)")
        data = path.read_bytes()
    except OSError as exc:
        raise InboxImportError(f"could not read file: {exc}") from exc
    return import_bytes(root, path.name, data)


def import_bytes(root: Path, filename: str, data: bytes) -> list[dict]:
    """Same import, from bytes the cockpit received."""
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".eml":
        title, body = _email_bytes(filename, data)
        notes = [(title, body)]
    elif suffix == ".ics":
        notes = _calendar_bytes(data)
    elif suffix in {".vtt", ".srt"}:
        title, body = _subtitle_transcript_bytes(filename, data)
        notes = [(title, body)]
    elif suffix in {".md", ".txt"}:
        text = data.decode("utf-8", errors="replace")
        notes = [(_transcript_title_text(filename, text), text)]
    else:
        raise InboxImportError("import a .eml, .ics, .md, .txt, .vtt, or .srt file")
    ui_mod = importlib.import_module("ctx.ui")
    written = []
    for title, body in notes:
        try:
            written.append(ui_mod.capture(root, title, body, source="an imported file"))
        except ui_mod.UiError as exc:
            raise InboxImportError(str(exc)) from exc
    return written


def _email_bytes(filename: str, data: bytes) -> tuple[str, str]:
    message = email.message_from_bytes(data, policy=email.policy.default)
    title = (message.get("subject") or Path(filename).stem).strip() or Path(filename).stem
    body = message.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        try:
            text = body.get_content()
        except (KeyError, LookupError, TypeError, ValueError):
            payload = body.get_payload(decode=True)
            text = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else ""
    if not str(text).strip():
        text = "(no body)"
    sender = message.get("from") or ""
    when = message.get("date") or ""
    header = "\n".join(part for part in (f"From: {sender}" if sender else "",
                                          f"Date: {when}" if when else "") if part)
    return title[:200], (header + "\n\n" + str(text)).strip()


def _calendar_bytes(data: bytes) -> list[tuple[str, str]]:
    text = _ICS_UNFOLD.sub("", data.decode("utf-8", errors="replace"))
    events = []
    current: dict[str, str] = {}
    in_event = False
    for raw in text.splitlines():
        line = raw.strip()
        if line == "BEGIN:VEVENT":
            in_event = True
            current = {}
            continue
        if line == "END:VEVENT" and in_event:
            title = current.get("SUMMARY") or "Calendar event"
            bits = [f"{key}: {current[key]}" for key in ("DTSTART", "DTEND", "LOCATION", "DESCRIPTION")
                    if current.get(key)]
            events.append((title[:200], "\n".join(bits) or "(no details)"))
            in_event = False
            continue
        if not in_event or ":" not in line:
            continue
        key, _, value = line.partition(":")
        current[key.split(";")[0]] = value.replace("\\n", "\n")
    if not events:
        raise InboxImportError("no calendar events in that file")
    return events[:20]


def _format_cue_timestamp(match: re.Match[str]) -> str:
    hours = int(match.group(1) or 0)
    mins = int(match.group(2))
    secs = int(match.group(3))
    if hours > 0:
        return f"[{hours:02d}:{mins:02d}:{secs:02d}]"
    return f"[{mins:02d}:{secs:02d}]"


def _clean_cue_lines(raw_lines: list[str]) -> str:
    joined = " ".join(line.strip() for line in raw_lines if line.strip())
    if not joined:
        return ""
    speaker = ""
    voice_match = _VTT_VOICE_RE.search(joined)
    if voice_match:
        speaker = voice_match.group(1).strip()
    stripped = _HTML_TAG_RE.sub("", joined)
    stripped = html.unescape(stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if not stripped:
        return ""
    if speaker and not stripped.lower().startswith(f"{speaker.lower()}:"):
        return f"{speaker}: {stripped}"
    return stripped


def _subtitle_transcript_bytes(filename: str, data: bytes) -> tuple[str, str]:
    """Convert a WebVTT (.vtt) or SubRip (.srt) transcript into clean Markdown."""
    raw = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    title = Path(filename or "transcript").stem

    idx = 0
    n = len(lines)
    while idx < n and not lines[idx].strip():
        idx += 1

    # Strip WEBVTT header and optional header metadata lines
    if idx < n and lines[idx].strip().upper().startswith("WEBVTT"):
        rest = lines[idx].strip()[6:].lstrip(" -:\t").strip()
        if rest:
            title = rest[:200]
        idx += 1
        while idx < n and lines[idx].strip():
            idx += 1

    cues: list[str] = []
    current_ts: str | None = None
    current_lines: list[str] = []
    skip_block = False

    def _flush() -> None:
        nonlocal current_ts, current_lines
        if current_ts is not None:
            cleaned = _clean_cue_lines(current_lines)
            if cleaned:
                cues.append(f"{current_ts} {cleaned}")
        current_ts = None
        current_lines = []

    while idx < n:
        stripped = lines[idx].strip()
        if skip_block:
            if not stripped:
                skip_block = False
            idx += 1
            continue

        if current_ts is None and (
            stripped == "NOTE"
            or stripped.startswith(("NOTE ", "NOTE\t", "STYLE", "REGION"))
        ):
            skip_block = True
            idx += 1
            continue

        time_match = _CUE_TIME_RE.match(stripped)
        if time_match:
            _flush()
            current_ts = _format_cue_timestamp(time_match)
            idx += 1
            continue

        if current_ts is not None:
            if not stripped:
                _flush()
            elif idx + 1 < n and _CUE_TIME_RE.match(lines[idx + 1].strip()):
                # Cue index/identifier for the next cue when blank line was omitted
                _flush()
            else:
                current_lines.append(stripped)
        idx += 1

    _flush()
    if not cues:
        raise InboxImportError("no transcript cues found in that file")
    return title[:200], "\n".join(cues) + "\n"


def _append_unique(target: list[str], seen: set[str], value: str) -> None:
    cleaned = value.strip()
    key = cleaned.casefold()
    if cleaned and key not in seen:
        seen.add(key)
        target.append(cleaned)


def extract_transcript_items(text: str) -> dict:
    """Deterministically extract action items, candidate decisions, and speakers."""
    action_items: list[str] = []
    decisions: list[str] = []
    speakers: list[str] = []
    seen_actions: set[str] = set()
    seen_decisions: set[str] = set()
    seen_speakers: set[str] = set()

    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        without_ts = _LEADING_TS_RE.sub("", line).strip()
        content = without_ts

        if not without_ts.startswith(("-", "*", "#")):
            spk_match = _SPEAKER_PREFIX_RE.match(without_ts)
            if spk_match:
                candidate = spk_match.group(1).strip()
                if candidate.lower() not in _NON_SPEAKER_LABELS:
                    _append_unique(speakers, seen_speakers, candidate)
                    content = spk_match.group(2).strip()

        matched_explicit_action = False
        for pattern in (_CHECKBOX_ACTION_RE, _TODO_ACTION_RE, _ACTION_LABEL_RE):
            m = pattern.search(content)
            if m:
                _append_unique(action_items, seen_actions, m.group(1))
                matched_explicit_action = True
                break

        if not matched_explicit_action:
            for m in _MENTION_WILL_RE.finditer(content):
                _append_unique(action_items, seen_actions, m.group(1))

        dec_match = _DECISION_RE.search(content)
        if dec_match:
            _append_unique(decisions, seen_decisions, dec_match.group(1))

    return {
        "action_items": action_items,
        "decisions": decisions,
        "speakers": speakers,
    }


def _transcript_title_text(filename: str, text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()[:200]
        if stripped:
            return stripped[:200]
    return Path(filename or "import").stem


def _transcript_title(path: Path) -> str:
    return _transcript_title_text(path.name, path.read_text(encoding="utf-8"))


def list_notes(root: Path) -> tuple[str, list[dict]]:
    """Scan inbox/ for markdown notes. Returns (status, rows).

    status is 'missing' when inbox/ does not exist, 'empty' when it holds no
    markdown notes, or 'ok' with one row per note. Each row carries 'name',
    'kind', and 'title'. Proposal files are classified by filename prefix as
    'decision' or 'glossary'; every other note is 'note'. The title is the
    first '# ' heading in the file, falling back to the file stem.
    """
    folder = root / "inbox"
    if not folder.is_dir():
        return "missing", []
    rows = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.name.startswith(".") or path.name == "README.md":
            continue
        if not path.name.endswith(".md"):
            continue
        name = path.name
        if name.startswith("propose-decision-"):
            kind = "decision"
        elif name.startswith("propose-glossary-"):
            kind = "glossary"
        elif name.startswith("propose-rule-"):
            kind = "rule"
        else:
            kind = "note"
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            body = ""
        title = ""
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        if not title:
            title = path.stem
        rows.append({"name": name, "kind": kind, "title": title})
    if not rows:
        return "empty", []
    return "ok", rows
