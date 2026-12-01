"""Deterministic check-output transcript compression for model feedback loops.

Preserves headers, failure/error sections and their stacktraces, and final
summary counts while stripping noisy passing-test and progress lines so the
model's context window is never flooded by 600+ passing lines.
"""

from __future__ import annotations

import re

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
_SPINNER_ONLY_RE = re.compile(r"^[\s|/\\\-⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⣾⣽⣻⢿⡿⣟⣯⣷]+$")

_NOISE_PATTERNS = (
    re.compile(r"^test_.*\.\.\.\s*ok$"),
    re.compile(r"^.*\s+PASSED\s*(?:\[\s*\d+%\])?$"),
    re.compile(r"^\s*Compiling\s+\S+\s+v\d"),
    re.compile(r"^\s*ok\s+\S+\s+\d+\.\d+s"),
)

_FAILURE_START_TOKENS = (
    "FAIL:",
    "ERROR:",
    "Traceback (most recent call last):",
    "AssertionError",
    "=== FAILURES ===",
    "=== ERRORS ===",
    "--- FAIL:",
    "panicked at",
    "not ok ",
)

_FAILURE_CONT_TOKENS = (
    "Traceback (most recent call last):",
    "AssertionError",
    "Error:",
    "Exception:",
    "File \"",
    "E   ",
    ">   ",
    "note:",
    "Caused by:",
)

_HEAD_LINES = 20
_TAIL_LINES = 30


def _strip_ansi(line: str) -> str:
    return _ANSI_RE.sub("", line).rstrip("\r")


def _is_noisy_line(raw_line: str) -> bool:
    cleaned = _strip_ansi(raw_line)
    # ANSI escape / spinner-only progress lines (do not treat plain blank lines as noise).
    if cleaned != raw_line.rstrip("\r") or any(ch in raw_line for ch in "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⣾⣽⣻⢿⡿⣟⣯⣷"):
        if not cleaned.strip() or _SPINNER_ONLY_RE.match(cleaned):
            return True
    if "\r" in raw_line and _SPINNER_ONLY_RE.match(cleaned):
        return True
    stripped = cleaned.strip()
    if not stripped:
        return False
    return any(pat.match(cleaned) or pat.match(stripped) for pat in _NOISE_PATTERNS)


def _is_failure_start(line: str) -> bool:
    cleaned = _strip_ansi(line)
    return any(tok in cleaned for tok in _FAILURE_START_TOKENS)


def _is_rule_line(line: str) -> bool:
    s = _strip_ansi(line).strip()
    return len(s) >= 5 and (set(s) <= {"="} or set(s) <= {"-"})


def _is_failure_continuation(line: str) -> bool:
    cleaned = _strip_ansi(line)
    if not cleaned.strip():
        return False
    if cleaned.startswith((" ", "\t")):
        return True
    if _is_rule_line(cleaned):
        return True
    if any(tok in cleaned for tok in _FAILURE_CONT_TOKENS):
        return True
    if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Failure)\b", cleaned.strip()):
        return True
    if re.match(r"^[^\s:]+:\d+:", cleaned.strip()):
        return True
    return False


def compress_check_output(raw: str, *, max_chars: int = 8000) -> str:
    """Compress verbose check/CI logs for model transcripts while keeping all failures."""
    text = str(raw or "")
    if len(text) <= max_chars:
        return text

    lines = text.splitlines()
    n = len(lines)
    keep = [False] * n

    for i in range(min(_HEAD_LINES, n)):
        keep[i] = True
    for i in range(max(0, n - _TAIL_LINES), n):
        keep[i] = True

    in_pytest_failures = False
    in_failure = False
    for i, line in enumerate(lines):
        cleaned = _strip_ansi(line)
        if "=== FAILURES ===" in cleaned or "=== ERRORS ===" in cleaned:
            in_pytest_failures = True
            in_failure = True
            keep[i] = True
            continue

        if in_pytest_failures:
            if cleaned.strip().startswith("===") and (
                "short test summary" in cleaned or "failed" in cleaned or "passed" in cleaned
            ):
                in_pytest_failures = False
                in_failure = False
                keep[i] = True
            else:
                keep[i] = True
            continue

        if _is_failure_start(line):
            if i > 0 and _is_rule_line(lines[i - 1]):
                keep[i - 1] = True
            keep[i] = True
            in_failure = True
            continue

        if in_failure:
            if _is_noisy_line(line):
                in_failure = False
                continue
            if _is_failure_continuation(line):
                keep[i] = True
                continue
            # Preserve a single blank line inside a traceback if followed by continuation.
            if not cleaned.strip() and i + 1 < n and _is_failure_continuation(lines[i + 1]):
                keep[i] = True
                continue
            in_failure = False

    # Keep any non-noisy diagnostic lines outside head/tail/failure; strip noisy lines.
    out_lines: list[str] = []
    omitted_run = 0
    for i, line in enumerate(lines):
        if keep[i] or not _is_noisy_line(line):
            if omitted_run:
                out_lines.append(
                    f"[... omitted {omitted_run} passing/progress lines; full log saved in run artifacts ...]"
                )
                omitted_run = 0
            out_lines.append(line)
        else:
            omitted_run += 1
    if omitted_run:
        out_lines.append(
            f"[... omitted {omitted_run} passing/progress lines; full log saved in run artifacts ...]"
        )

    compressed = "\n".join(out_lines)
    if len(compressed) <= max_chars:
        return compressed

    omitted_chars = max(1, len(compressed) - max_chars)
    marker = f"\n[... omitted {omitted_chars} chars; full log saved in run artifacts ...]\n"
    if max_chars <= len(marker):
        return compressed[-max_chars:] if max_chars > 0 else ""
    budget = max_chars - len(marker)
    head_len = budget // 3
    tail_len = budget - head_len
    return compressed[:head_len] + marker + (compressed[-tail_len:] if tail_len else "")
