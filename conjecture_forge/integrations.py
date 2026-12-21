"""One-click MCP & Skill integration generator for Official Gemini CLI, Claude Code, and Codex CLI."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import List


SHARED_AGENT_PLAYBOOK = """# ConjectureForge — Frugal Open-Conjecture & Zhi-Wei Sun Research Playbook

You are connected to the **ConjectureForge** MCP server (`conjecture-forge`) and Lean 4 (`v4.16.0`) formal kernel.
Your mission is to attack open mathematical problems (especially **Prof. Zhi-Wei Sun's conjectures** in number theory, combinatorics, congruences, determinants, and representations) with **minimal request/token consumption** and **100% mathematical honesty**.

## Mandatory 5-Stage Frugal Protocol

1. **Stage 1 — Faithful Specification**:
   - Check `list_sun_conjectures` first if the user names a Zhi-Wei Sun benchmark.
   - Always `import ConjectureForge.Prelude` and `open ConjectureForge`.
   - NEVER weaken bounds, add vacuous hypotheses, or declare custom `axiom`s.

2. **Stage 2 — CAS Counterexample & Clue Hunt FIRST (`cas_explore`)**:
   - Open conjectures can be FALSE! Before attempting ANY Lean proof, run `cas_explore` with Python + SymPy up to $N \\ge 1000$.
   - If a counterexample $n_0$ is found: immediately switch to proving the **negation** `¬ (∀ n, ...)` in Lean 4 using `existsLeBool_false_iff` + `decide`!
   - If no counterexample is found: extract algebraic identities, modular parity constraints, or WZ/recurrence certificates from CAS clues.

3. **Stage 3 — Modular Lemma DAG Sketch**:
   - Decompose hard goals into 2–4 clean `lemma` declarations with `sorry` placeholders.
   - Leave routine algebraic/arithmetic `sorry`s untouched — `lean_verify_and_audit` automatically sweeps all `sorry`s with L0 zero-cost tactics (`rfl`, `decide`, `omega`, `forge_ring`, `simp`) for **0 extra LLM calls**!

4. **Stage 4 — Kernel Verification & Zero-Cost Sweep (`lean_verify_and_audit`)**:
   - Pass your draft Lean code to `lean_verify_and_audit(lean_code=..., auto_fill_sorry=True, save_as=...)`.
   - Fix only the residual `sorry`s or errors that L0 did not close.

5. **Stage 5 — Axiom Audit & Bounded Certificates for Unsolved Conjectures**:
   - Verify `audit_passed == true` and `axioms_by_theorem` contains NO `sorryAx` or custom axioms.
   - If a conjecture is genuinely world-open (e.g. Bateman-Horn-hard prime conjectures like `arXiv:1211.1588`), prove unconditional structural reduction lemmas AND a machine-checked bounded horizon theorem (`forallSpanBool_true_iff` + `decide`) for $1 \\le n \\le B$, clearly separating what is unconditionally proved vs. empirically verified!
"""


def write_official_cli_integrations(project_dir: Path) -> List[Path]:
    """
    Writes configuration & skill files so users logged into:
    - Google Gemini Pro (`gemini` CLI)
    - Anthropic Claude Pro/Max (`claude` CLI)
    - OpenAI ChatGPT Plus/Pro (`codex` CLI)
    can run their official CLI inside `ConjectureForge/` with instant MCP tool access!
    """
    written: List[Path] = []
    cforge_script = str((project_dir / "cforge").resolve())
    py_exe = sys.executable

    mcp_entry = {
        "command": py_exe,
        "args": [cforge_script, "mcp"],
        "cwd": str(project_dir.resolve()),
    }

    # 1. Google Gemini CLI (`.gemini/settings.json` + `GEMINI.md`)
    gemini_dir = project_dir / ".gemini"
    gemini_dir.mkdir(parents=True, exist_ok=True)
    gemini_settings_path = gemini_dir / "settings.json"
    existing_gemini = {}
    if gemini_settings_path.exists():
        try:
            existing_gemini = json.loads(gemini_settings_path.read_text(encoding="utf-8"))
        except Exception:
            existing_gemini = {}
    existing_gemini.setdefault("mcpServers", {})["conjecture-forge"] = mcp_entry
    gemini_settings_path.write_text(json.dumps(existing_gemini, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    written.append(gemini_settings_path)

    gemini_md = project_dir / "GEMINI.md"
    gemini_md.write_text(SHARED_AGENT_PLAYBOOK, encoding="utf-8")
    written.append(gemini_md)

    # 2. Anthropic Claude Code CLI (`.mcp.json` + `CLAUDE.md`)
    claude_mcp_path = project_dir / ".mcp.json"
    claude_mcp_path.write_text(
        json.dumps({"mcpServers": {"conjecture-forge": mcp_entry}}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    written.append(claude_mcp_path)

    claude_md = project_dir / "CLAUDE.md"
    claude_md.write_text(SHARED_AGENT_PLAYBOOK, encoding="utf-8")
    written.append(claude_md)

    # 3. OpenAI Codex CLI (`AGENTS.md` + `.codex/config.toml`)
    agents_md = project_dir / "AGENTS.md"
    agents_md.write_text(SHARED_AGENT_PLAYBOOK, encoding="utf-8")
    written.append(agents_md)

    codex_dir = project_dir / ".codex"
    codex_dir.mkdir(parents=True, exist_ok=True)
    codex_toml = codex_dir / "config.toml"
    codex_toml.write_text(
        f'[mcp_servers.conjecture-forge]\ncommand = "{py_exe}"\nargs = ["{cforge_script}", "mcp"]\n',
        encoding="utf-8",
    )
    written.append(codex_toml)

    return written
