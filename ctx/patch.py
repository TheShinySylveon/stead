"""Pure-stdlib exact text replacement and single-file unified diff patching.

Extracted from ``ctx/agent.py`` so both the build loop and review-address loop
share focused, testable file-editing helpers.
"""

from __future__ import annotations

import re

_HUNK_RE = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?:\s.*)?$"
)


def apply_edit(current: str, old, new) -> tuple[str, str]:
    """Replace exactly one occurrence of ``old`` with ``new``. Raises
    ValueError with a message the model can act on."""
    if not isinstance(old, str) or not old:
        raise ValueError("old is required: the exact existing text to replace")
    if not isinstance(new, str):
        raise ValueError("new is required: the replacement text (it may be empty)")
    count = current.count(old)
    if count == 0:
        hint = " Read the file again and copy the text exactly, including indentation."
        first = next((line.strip() for line in old.splitlines() if line.strip()), "")
        if first:
            where = [str(n) for n, line in enumerate(current.splitlines(), 1)
                     if first in line][:5]
            if where:
                hint = (f" Its first line appears at line {', '.join(where)}; read "
                        "there and copy the text exactly, including indentation.")
        raise ValueError("old was not found in the file." + hint)
    if count > 1:
        raise ValueError(f"old matches {count} places. Include more surrounding "
                         "lines so it matches exactly one.")
    line = current.count("\n", 0, current.index(old)) + 1
    updated = current.replace(old, new, 1)
    return updated, (f"replaced the text at line {line}; "
                     f"the file now has {len(updated.splitlines())} lines")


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
    trailing_nl = had_trailing_nl if working else True
    for hunk_num, (old_start, _oc, _nc, old_block, new_block, new_no_nl) in enumerate(hunks, 1):
        old_len = len(old_block)
        if old_len == 0:
            # Pure insertion at old_start (0 means beginning of file).
            pos = max(0, min(len(working), (old_start + offset) if old_start > 0 else 0))
        else:
            expected_pos = max(0, old_start - 1 + offset)
            if (expected_pos + old_len <= len(working)
                    and all(working[expected_pos + j] == old_block[j] for j in range(old_len))):
                pos = expected_pos
            else:
                # Non-copying search stopping as soon as 2 matches are found.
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
                    # Carry the matched displacement into subsequent hunks.
                    offset += pos - expected_pos
                elif len(matches) > 1:
                    raise ValueError(
                        f"hunk {hunk_num} (near line {old_start}) matched multiple "
                        "places; include more context lines or accurate line numbers.")
                else:
                    sample = old_block[0][:80] if old_block else ""
                    raise ValueError(
                        f"hunk {hunk_num} (near line {old_start}) did not match the file "
                        f"(expected {sample!r}). Read that line range again and retry.")
        touches_eof = (pos + old_len) == len(working)
        working[pos:pos + old_len] = new_block
        offset += len(new_block) - old_len
        added += sum(1 for x in new_block if x not in old_block) if old_len else len(new_block)
        removed += sum(1 for x in old_block if x not in new_block) if new_block else old_len
        if touches_eof and new_no_nl is True:
            trailing_nl = False
        elif touches_eof and new_block and new_no_nl is None and not had_trailing_nl:
            trailing_nl = True

    if not working:
        updated = ""
    else:
        updated = eol.join(working) + (eol if trailing_nl else "")
    return updated, (f"applied {len(hunks)} hunk(s) (+{added}/-{removed} lines); "
                     f"the file now has {len(working)} lines")
