---
description: Architect-first delegation and Pro-plan token optimization rules, plus repository guardrails.
---

# Antigravity Workspace Rules (`AGENTS.md`)

## 1. Architect Role & Pro-Plan Quota Optimization

To conserve Pro-plan AI quota and keep the main conversation context lean, the primary agent acts **strictly as the Architect & Coordinator**:

- **Stay at the Architectural Level**: Focus the main agent turn budget on high-level planning, system/interface design, reviewing diffs/summaries, and communicating concisely with the user. Do **not** perform multi-file grep/read sweeps, bulk code authoring, or long build/test loops directly in the main context.
- **Delegate Work by Complexity Tier (`invoke_subagent` / `run_workflow`)**:
  - `Model: "flash_lite"` — Trivial file lookups, status checks, formatting (`python -m ruff format tools`), and `python tools/guard.py` runs.
  - `Model: "flash"` *(Hydrogen-class, default executor)* — Codebase exploration, targeted C/Python implementation, mod scripts, unit tests, and build/test verification commands.
  - `Model: "pro"` *(Neon-class)* — Complex multi-module `runtime/` or PPC hook architecture, guest-memory/ABI debugging, byte-matching decompilation in `src/`, and cross-subsystem refactors.
  - `Model: "inherit"` — Reserved strictly for problems where `pro` is insufficient.
- **Context & Turn Hygiene**:
  - Batch independent subagent tasks **in parallel** on a single turn whenever they do not conflict on files or `soa.exe` runs (remember: **only one `soa.exe` process may run at a time**).
  - Require subagents to return **compact, structured summaries** (file paths, line numbers, root causes, verification output) rather than raw logs or full file dumps.
  - Reuse an existing subagent via `send_message` when continuing work in the same area instead of cold-starting a new subagent.

## 2. Repository Guardrails & Workflow

All agents and subagents operating in this repository must enforce every rule in `@[CLAUDE.md](CLAUDE.md)`:

- **Zero Game Data**: Never write or stage game assets, binaries, or non-text files in mod folders; always verify with `python tools/guard.py`.
- **Clean-Room Licensing**: `ogdanimal/SkiesOfArcadiaLegends-Recomp` is GPL-3.0 while this repository's original code is MIT — never copy GPL-3.0 code into this repository (CC0 notes/symbols from `SkiesOfArcadiaLegends-Decomp` are already documented in `docs/research/ogdanimal-decomp/`).
- **Single Instance Rule**: Never run two `soa.exe` instances concurrently across parallel subagents (`build/frames/`, `build/cards/slotA.raw`, and log paths collide).
