"""Pure-stdlib exact text replacement and single-file unified diff patching.

Extracted from ``ctx/agent.py`` so both the build loop and review-address loop
share focused, testable file-editing helpers.
"""

from __future__ import annotations

import re
import textwrap

_HUNK_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:\s.*)?$"
)


def _leading_ws(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def _indent_kind(lines: list[str]) -> str:
    """Classify leading whitespace across non-blank lines: none, spaces, tabs, or mixed."""
    saw_space = False
    saw_tab = False
    for line in lines:
        if not line.strip():
            continue
        ws = _leading_ws(line)
        if " " in ws and "\t" in ws:
            return "mixed"
        if " " in ws:
            saw_space = True
        if "\t" in ws:
            saw_tab = True
        if saw_space and saw_tab:
            return "mixed"
    if saw_tab:
        return "tabs"
    if saw_space:
        return "spaces"
    return "none"


def _common_indent(lines: list[str]) -> str:
    """Return the longest common leading whitespace across non-blank lines."""
    indents = [_leading_ws(line) for line in lines if line.strip()]
    if not indents:
        return ""
    prefix = indents[0]
    for ws in indents[1:]:
        limit = min(len(prefix), len(ws))
        i = 0
        while i < limit and prefix[i] == ws[i]:
            i += 1
        prefix = prefix[:i]
        if not prefix:
            break
    return prefix


def _dedent_with_rstrip(lines: list[str], indent: str) -> list[str]:
    n = len(indent)
    return ["" if not line.strip() else line[n:].rstrip(" \t") for line in lines]


def _split_preserving_eol(text: str) -> tuple[list[str], str, bool]:
    had_trailing_nl = text.endswith("\n")
    eol = "\r\n" if "\r\n" in text else "\n"
    if not text:
        return [], eol, False
    lines = text.replace("\r\n", "\n").split("\n")
    if had_trailing_nl and lines and lines[-1] == "":
        lines.pop()
    return lines, eol, had_trailing_nl


def _reindent_diff_block(new_block: list[str], old_indent: str, cand_indent: str) -> list[str]:
    """Shift ``new_block`` lines by the indent delta between ``cand_indent`` and ``old_indent``."""
    out: list[str] = []
    if len(cand_indent) >= len(old_indent) and cand_indent.startswith(old_indent):
        delta = cand_indent[len(old_indent):]
        for line in new_block:
            out.append((delta + line) if line.strip() else "")
    elif old_indent.startswith(cand_indent):
        strip_n = len(old_indent) - len(cand_indent)
        prefix = old_indent[:strip_n]
        for line in new_block:
            if not line.strip():
                out.append("")
            elif line.startswith(prefix):
                out.append(line[strip_n:])
            else:
                out.append(cand_indent + line.lstrip(" \t"))
    else:
        old_n = len(old_indent)
        for line in new_block:
            if not line.strip():
                out.append("")
            elif line.startswith(old_indent):
                out.append(cand_indent + line[old_n:])
            else:
                out.append(cand_indent + line.lstrip(" \t"))
    return out


def apply_edit(current: str, old, new) -> tuple[str, str]:
    """Replace exactly one occurrence of ``old`` with ``new``.

    Uses a deterministic 3-tier fallback when exact substring matching finds 0
    hits: (1) exact substring, (2) line-wise trailing-whitespace normalization
    (``rstrip``), and (3) unique ``textwrap.dedent`` re-indentation across the
    file. Refuses ambiguous matches and mixed tabs/spaces.
    """
    if not isinstance(old, str) or not old:
        raise ValueError("old is required: the exact existing text to replace")
    if not isinstance(new, str):
        raise ValueError("new is required: the replacement text (it may be empty)")
    count = current.count(old)
    if count > 1:
        raise ValueError(f"old matches {count} places. Include more surrounding "
                         "lines so it matches exactly one.")
    if count == 1:
        line = current.count("\n", 0, current.index(old)) + 1
        updated = current.replace(old, new, 1)
        return updated, (f"replaced the text at line {line}; "
                         f"the file now has {len(updated.splitlines())} lines")

    current_lines, eol, had_trailing_nl = _split_preserving_eol(current)
    old_norm = old.replace("\r\n", "\n")
    new_norm = new.replace("\r\n", "\n")
    old_lines = old_norm.splitlines()
    new_lines = new_norm.splitlines() if new_norm else []
    n_old = len(old_lines)

    # Tier 2: line-wise trailing-whitespace normalization (rstrip).
    if 0 < n_old <= len(current_lines):
        old_rstrip = [ln.rstrip(" \t") for ln in old_lines]
        rstrip_matches = [
            i for i in range(len(current_lines) - n_old + 1)
            if [ln.rstrip(" \t") for ln in current_lines[i:i + n_old]] == old_rstrip
        ]
        if len(rstrip_matches) > 1:
            raise ValueError(
                f"old matches {len(rstrip_matches)} places (via trailing-whitespace "
                "normalization). Include more surrounding lines so it matches exactly one."
            )
        if len(rstrip_matches) == 1:
            pos = rstrip_matches[0]
            working = list(current_lines)
            working[pos:pos + n_old] = new_lines
            updated = (eol.join(working) + (eol if had_trailing_nl else "")) if working else ""
            return updated, (
                f"replaced the text at line {pos + 1} (matched via rstrip); "
                f"the file now has {len(updated.splitlines())} lines"
            )

    # Tier 3: deterministic unique re-indentation via textwrap.dedent.
    old_dedented_lines = [ln.rstrip(" \t") for ln in textwrap.dedent(old_norm).splitlines()]
    old_kind = _indent_kind(old_lines)
    new_kind = _indent_kind(new_lines)
    if (
        0 < len(old_dedented_lines) <= len(current_lines)
        and any(ln.strip() for ln in old_dedented_lines)
        and old_kind != "mixed"
        and new_kind != "mixed"
    ):
        n_win = len(old_dedented_lines)
        reindent_matches: list[tuple[int, str]] = []
        for i in range(len(current_lines) - n_win + 1):
            cand = current_lines[i:i + n_win]
            cand_kind = _indent_kind(cand)
            if cand_kind == "mixed":
                continue
            if old_kind in ("spaces", "tabs") and cand_kind in ("spaces", "tabs") and old_kind != cand_kind:
                continue
            cand_indent = _common_indent(cand)
            if _dedent_with_rstrip(cand, cand_indent) == old_dedented_lines:
                reindent_matches.append((i, cand_indent))
        if len(reindent_matches) > 1:
            raise ValueError(
                f"old matches {len(reindent_matches)} places (via reindent). "
                "Include more surrounding lines so it matches exactly one."
            )
        if len(reindent_matches) == 1:
            pos, cand_indent = reindent_matches[0]
            new_dedented = textwrap.dedent(new_norm).splitlines() if new_norm else []
            reindented_new = [(cand_indent + ln) if ln.strip() else "" for ln in new_dedented]
            if _indent_kind(reindented_new) != "mixed":
                working = list(current_lines)
                working[pos:pos + n_win] = reindented_new
                updated = (eol.join(working) + (eol if had_trailing_nl else "")) if working else ""
                return updated, (
                    f"replaced the text at line {pos + 1} (matched via reindent); "
                    f"the file now has {len(updated.splitlines())} lines"
                )

    hint = " Read the file again and copy the text exactly, including indentation."
    first = next((line.strip() for line in old.splitlines() if line.strip()), "")
    if first:
        where = [str(n) for n, line in enumerate(current.splitlines(), 1)
                 if first in line][:5]
        if where:
            hint = (f" Its first line appears at line {', '.join(where)}; read "
                    "there and copy the text exactly, including indentation.")
    raise ValueError("old was not found in the file." + hint)


def apply_unified_diff(current: str, diff_text) -> tuple[str, str]:
    """Apply a single-file unified diff to ``current`` using stdlib only.

    Supports one or more ``@@ -old_start,old_count +new_start,new_count @@``
    hunks with optional ``---`` / ``+++`` headers. Validates hunk line counts,
    preserves newline state (including ``\\ No newline at end of file``),
    and raises ValueError when the diff is malformed or a hunk does not match.
    """
    if not isinstance(diff_text, str) or not diff_text.strip():
        raise ValueError("diff is required: a unified diff with @@ hunk headers")
    had_trailing_nl = current.endswith("\n")
    eol = "\r\n" if "\r\n" in current else "\n"
    if not current:
        lines: list[str] = []
    else:
        lines = current.replace("\r\n", "\n").split("\n")
        if had_trailing_nl and lines and lines[-1] == "":
            lines.pop()

    raw_lines = diff_text.replace("\r\n", "\n").splitlines()
    # Each hunk: (old_start, old_count, new_count, old_block, new_block, new_no_nl)
    hunks: list[tuple[int, int, int, list[str], list[str], bool | None]] = []
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        if line.startswith(("--- ", "+++ ", "diff --git ", "index ")):
            idx += 1
            continue
        match = _HUNK_RE.match(line)
        if not match:
            if not line.strip() and not hunks:
                idx += 1
                continue
            raise ValueError(
                f"unexpected line outside a @@ hunk header: {line[:80]!r}")
        old_start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        new_count = int(match.group(4)) if match.group(4) is not None else 1
        idx += 1
        old_block: list[str] = []
        new_block: list[str] = []
        last_kind = ""
        new_no_nl: bool | None = None
        while idx < len(raw_lines) and not _HUNK_RE.match(raw_lines[idx]):
            hline = raw_lines[idx]
            if hline.startswith("\\ No newline at end of file"):
                if last_kind in ("+", " "):
                    new_no_nl = True
                idx += 1
                continue
            if hline.startswith(" "):
                old_block.append(hline[1:])
                new_block.append(hline[1:])
                last_kind = " "
            elif hline.startswith("-"):
                old_block.append(hline[1:])
                last_kind = "-"
            elif hline.startswith("+"):
                new_block.append(hline[1:])
                last_kind = "+"
            elif hline == "":
                old_block.append("")
                new_block.append("")
                last_kind = " "
            else:
                raise ValueError(
                    f"invalid hunk line (must start with ' ', '+', or '-'): {hline[:80]!r}")
            idx += 1
        if not old_block and not new_block:
            raise ValueError(f"empty hunk at @@ -{old_start} @@")
        if len(old_block) != old_count or len(new_block) != new_count:
            raise ValueError(
                f"hunk at @@ -{old_start},{old_count} +{match.group(3)},{new_count} @@ "
                f"has {len(old_block)} old line(s) and {len(new_block)} new line(s); "
                "counts must match the header."
            )
        hunks.append((old_start, old_count, new_count, old_block, new_block, new_no_nl))

    if not hunks:
        raise ValueError("diff contains no @@ hunk headers")

    working = list(lines)
    offset = 0
    added = 0
    removed = 0
    fallback_modes: set[str] = set()
    trailing_nl = had_trailing_nl if working else True
    for hunk_num, (old_start, _oc, _nc, old_block, new_block, new_no_nl) in enumerate(hunks, 1):
        old_len = len(old_block)
        replacement = new_block
        if old_len == 0:
            # Pure insertion at old_start (0 means beginning of file).
            pos = max(0, min(len(working), (old_start + offset) if old_start > 0 else 0))
        else:
            expected_pos = max(0, old_start - 1 + offset)
            if (expected_pos + old_len <= len(working)
                    and all(working[expected_pos + j] == old_block[j] for j in range(old_len))):
                pos = expected_pos
            else:
                # Tier 1: exact search across working lines, stopping at 2 matches.
                first = old_block[0]
                matches: list[int] = []
                limit = len(working) - old_len + 1
                for i in range(0, max(0, limit)):
                    if working[i] == first and all(
                        working[i + j] == old_block[j] for j in range(1, old_len)
                    ):
                        matches.append(i)
                        if len(matches) > 1:
                            break
                if len(matches) == 1:
                    pos = matches[0]
                    offset += pos - expected_pos
                elif len(matches) > 1:
                    raise ValueError(
                        f"hunk {hunk_num} (near line {old_start}) matched multiple "
                        "places; include more context lines or accurate line numbers.")
                else:
                    # Tier 2: trailing-whitespace normalization (rstrip).
                    old_rstrip = [ln.rstrip(" \t") for ln in old_block]
                    rstrip_matches: list[int] = []
                    for i in range(0, max(0, limit)):
                        if [ln.rstrip(" \t") for ln in working[i:i + old_len]] == old_rstrip:
                            rstrip_matches.append(i)
                            if len(rstrip_matches) > 1:
                                break
                    if len(rstrip_matches) == 1:
                        pos = rstrip_matches[0]
                        offset += pos - expected_pos
                        fallback_modes.add("rstrip")
                    elif len(rstrip_matches) > 1:
                        raise ValueError(
                            f"hunk {hunk_num} (near line {old_start}) matched multiple "
                            "places (via rstrip); include more context lines or accurate line numbers.")
                    else:
                        # Tier 3: deterministic unique re-indentation.
                        old_kind = _indent_kind(old_block)
                        new_kind = _indent_kind(new_block)
                        old_indent = _common_indent(old_block)
                        old_dedented = _dedent_with_rstrip(old_block, old_indent)
                        reindent_matches: list[tuple[int, str]] = []
                        if (
                            any(ln.strip() for ln in old_dedented)
                            and old_kind != "mixed"
                            and new_kind != "mixed"
                        ):
                            for i in range(0, max(0, limit)):
                                cand = working[i:i + old_len]
                                cand_kind = _indent_kind(cand)
                                if cand_kind == "mixed":
                                    continue
                                if (old_kind in ("spaces", "tabs")
                                        and cand_kind in ("spaces", "tabs")
                                        and old_kind != cand_kind):
                                    continue
                                cand_indent = _common_indent(cand)
                                if _dedent_with_rstrip(cand, cand_indent) == old_dedented:
                                    reindent_matches.append((i, cand_indent))
                                    if len(reindent_matches) > 1:
                                        break
                        if len(reindent_matches) == 1:
                            pos, cand_indent = reindent_matches[0]
                            candidate_repl = _reindent_diff_block(new_block, old_indent, cand_indent)
                            if _indent_kind(candidate_repl) == "mixed":
                                sample = old_block[0][:80] if old_block else ""
                                raise ValueError(
                                    f"hunk {hunk_num} (near line {old_start}) cannot safely reindent "
                                    f"mixed tabs and spaces (near {sample!r}).")
                            replacement = candidate_repl
                            offset += pos - expected_pos
                            fallback_modes.add("reindent")
                        elif len(reindent_matches) > 1:
                            raise ValueError(
                                f"hunk {hunk_num} (near line {old_start}) matched multiple "
                                "places (via reindent); include more context lines or accurate line numbers.")
                        else:
                            sample = old_block[0][:80] if old_block else ""
                            raise ValueError(
                                f"hunk {hunk_num} (near line {old_start}) did not match the file "
                                f"(expected {sample!r}). Read that line range again and retry.")
        touches_eof = (pos + old_len) == len(working)
        working[pos:pos + old_len] = replacement
        offset += len(replacement) - old_len
        added += sum(1 for x in replacement if x not in old_block) if old_len else len(replacement)
        removed += sum(1 for x in old_block if x not in replacement) if replacement else old_len
        if touches_eof and new_no_nl is True:
            trailing_nl = False
        elif touches_eof and replacement and new_no_nl is None and not had_trailing_nl:
            trailing_nl = True

    if not working:
        updated = ""
    else:
        updated = eol.join(working) + (eol if trailing_nl else "")
    fb_tag = ""
    if fallback_modes:
        ordered = [m for m in ("rstrip", "reindent") if m in fallback_modes]
        fb_tag = " " + " ".join(f"(matched via {m})" for m in ordered)
    return updated, (f"applied {len(hunks)} hunk(s) (+{added}/-{removed} lines){fb_tag}; "
                     f"the file now has {len(working)} lines")
