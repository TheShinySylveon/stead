# Documentation

Human docs for Stead. The command is `stead`. The README is the front door.
This folder is the rest of the house. Agent rules live in `AGENTS.md`. The
file format lives in `CONVENTIONS.md`.

Stead is licensed under the Apache License, Version 2.0. See `LICENSE`.
Copyright 2026 Tyler Rathbone. That license allows commercial use. You keep
the copyright in code you write.

## Start here

1. [Getting started](getting-started.md) — macOS, Linux, and Windows install (PyPI, wheel, Homebrew, or git clone), optional capability extras, and first command.
2. [First run](first-run.md) — the welcome screen, and what it does not do.
3. [Issue-to-merge walkthrough](walkthrough.md) — a real build, what it took, and where a person stepped in.
4. [MVP](mvp.md) — the one loop that must work; the focus filter for all other work.
5. [Concepts](concepts.md) — files, the index, and our twist on Notion's model.
6. [Several people and agents](multi-actor.md) — git shares the files. SQLite stays local.
7. [Deploy](deploy.md) — this computer, or a Docker shared server.
8. [Trust](trust.md) — what is trusted, what merge requires, what leaves the machine.

The long-range design is [Vision](vision.md): the autonomy slider, opt-in
repo context, and one context graph across repos.

## Use it

- [Cockpit](cockpit.md) — the local browser UI.
- [CLI](cli.md) — every `stead` command.
- [MCP Server](mcp.md) — MCP 2.0 stdio and Streamable HTTP server (`python -m stead mcp`), ACP server (`python -m stead acp`), and universal agent instruction exports (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, Cursor, Copilot, Windsurf).
- [Factories](factories.md) — the four workflows, scheduling, and why a draft is not a merge.
- [Models](models.md) — OpenAI, Anthropic, Gemini, Grok, OpenRouter, Ollama, LM Studio, multi-turn prompt caching, profiles, bench, and evals.
- [Spec Kit](spec-kit-workflow.md) — planning before code, and `stead onboard`.
- [Review guide](review.md) — what to verify before merging a PR.

## Not in this folder

- `examples/context/` — sample objects. Not loaded into a fresh checkout.
- `PLAN.md` — design record and the autonomy roadmap. Do not treat it as a user guide.

## Keep local artifacts out of commits

Use `.worktrees/` for local Git worktrees and `.venv/` for an optional development
environment. Git and Docker exclude these, tool caches, local secrets, and generated
factory runs. Keep authored Markdown under `context/` or `inbox/` in your own
context repository; don't put your working data in the public Stead repo.
