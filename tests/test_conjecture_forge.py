"""End-to-end test suite for ConjectureForge."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.core.pipeline import ConjecturePipeline
from conjecture_forge.core.store import ProofStore
from conjecture_forge.integrations import write_official_cli_integrations
from conjecture_forge.lean.auditor import SpecAuditor
from conjecture_forge.lean.verifier import LeanVerifier
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.mcp_server import ConjectureForgeMCPServer
from conjecture_forge.providers.registry import PROVIDERS, resolve_provider_name
from conjecture_forge.providers.router import BudgetExceededError, FrugalModelRouter


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_provider_registry_covers_us_cn_and_official_logins() -> None:
    # 3 official account logins
    for login_p in ("gemini-login", "chatgpt-login", "claude-login"):
        assert login_p in PROVIDERS
        assert PROVIDERS[login_p].auth_mode == "cli_login"

    # US Big 3 APIs
    for us_p in ("gemini", "openai", "anthropic"):
        assert us_p in PROVIDERS
        assert PROVIDERS[us_p].auth_mode == "api_key"

    # Chinese model APIs
    for cn_p in ("deepseek", "qwen", "kimi", "zhipu", "siliconflow", "doubao"):
        assert cn_p in PROVIDERS
        assert PROVIDERS[cn_p].region == "CN"

    assert resolve_provider_name("gemini-pro") == "gemini-login"
    assert resolve_provider_name("claude-code") == "claude-login"
    assert resolve_provider_name("chatgpt") == "chatgpt-login"
    assert resolve_provider_name("dashscope") == "qwen"


def test_official_cli_login_bridges_and_budget_guard(tmp_path: Path) -> None:
    # Create mock binaries simulating official `gemini`, `codex`, and `claude` headless CLIs
    fake_gemini = tmp_path / "gemini"
    fake_gemini.write_text(
        '#!/usr/bin/env python3\n'
        'import json, sys\n'
        '_ = sys.stdin.read()\n'
        'print(json.dumps({"response": "```lean\\ntheorem ok_g : 1 + 1 = 2 := by rfl\\n```", '
        '"stats": {"tokenUsage": {"promptTokens": 120, "candidatesTokens": 30, "cachedTokens": 80}}}))\n',
        encoding="utf-8",
    )
    os.chmod(fake_gemini, stat.S_IRWXU)

    fake_claude = tmp_path / "claude"
    fake_claude.write_text(
        '#!/usr/bin/env python3\n'
        'import json, sys\n'
        '_ = sys.stdin.read()\n'
        'print(json.dumps({"result": "claude proof ok", "is_error": False, '
        '"usage": {"input_tokens": 50, "cache_read_input_tokens": 100, "output_tokens": 25}}))\n',
        encoding="utf-8",
    )
    os.chmod(fake_claude, stat.S_IRWXU)

    fake_codex = tmp_path / "codex"
    fake_codex.write_text(
        '#!/usr/bin/env python3\n'
        'import sys\n'
        'args = sys.argv[1:]\n'
        '_ = sys.stdin.read()\n'
        'out_idx = args.index("-o") + 1\n'
        'open(args[out_idx], "w").write("codex proof ok")\n',
        encoding="utf-8",
    )
    os.chmod(fake_codex, stat.S_IRWXU)

    cfg = ForgeConfig(
        deep_provider="gemini-login",
        fast_provider="gemini-login",
        cli_paths={
            "gemini-login": str(fake_gemini),
            "claude-login": str(fake_claude),
            "chatgpt-login": str(fake_codex),
        },
        budget=BudgetPolicy(max_requests=2, max_tokens=10000, max_cost_usd=1.0),
    )
    store = ProofStore(tmp_path / "test.sqlite3")
    router = FrugalModelRouter(cfg=cfg, store=store, run_id="test_run")

    # Call 1: invokes mock Gemini Pro CLI
    r1 = router.complete("deep", "stage3", "SYS", "PROMPT_A")
    assert "theorem ok_g" in r1.text
    assert r1.cached_tokens == 80
    assert router.ledger.requests_used == 1

    # Identical call: served from SQLite response cache with 0 extra quota!
    r1_cached = router.complete("deep", "stage3", "SYS", "PROMPT_A")
    assert r1_cached.from_cache is True
    assert router.ledger.requests_used == 1
    assert router.ledger.cache_hits == 1

    # Call 2: distinct prompt consumes 2nd request
    r2 = router.complete("fast", "stage4", "SYS", "PROMPT_B")
    assert router.ledger.requests_used == 2

    # Call 3: exceeds max_requests=2 -> clean BudgetExceededError!
    with pytest.raises(BudgetExceededError):
        router.complete("fast", "stage4", "SYS", "PROMPT_C")

    # Verify Claude Code & Codex CLI bridges too
    r_claude = FrugalModelRouter(
        cfg=cfg, store=store, override_provider="claude-login", override_budget=BudgetPolicy(max_requests=3)
    ).complete("deep", "s", "SYS", "CLAUDE_P")
    assert r_claude.text == "claude proof ok"

    r_codex = FrugalModelRouter(
        cfg=cfg, store=store, override_provider="chatgpt-login", override_budget=BudgetPolicy(max_requests=3)
    ).complete("deep", "s", "SYS", "CODEX_P")
    assert r_codex.text == "codex proof ok"


def test_spec_auditor_rejects_cheating() -> None:
    ws = LeanWorkspace(PROJECT_ROOT / "lean_workspace")
    verifier = LeanVerifier(ws)
    auditor = SpecAuditor(verifier)

    cheat_axiom = "axiom fake_sun : ∀ n : Nat, n = n + 1\ntheorem bad (n : Nat) : n = n + 1 := fake_sun n\n"
    res_ax = auditor.static_audit(cheat_axiom)
    assert not res_ax.passed
    assert any("axiom" in issue.lower() for issue in res_ax.issues)

    cheat_trivial = "theorem trivialized (n : Nat) : True := by trivial\n"
    res_triv = auditor.static_audit(cheat_trivial)
    assert not res_triv.passed


@pytest.mark.parametrize(
    "bench_id,expected_verdict",
    [
        ("sun_det_quadratic_3x3", "PROVED_BY_LEAN_KERNEL"),
        ("sun_det_quadratic_rank_collapse", "PROVED_BY_LEAN_KERNEL"),
        ("sun_polygonal_odd_square", "PROVED_BY_LEAN_KERNEL"),
        ("sun_1211_1588_sqrt_variant", "DISPROVED_BY_LEAN_KERNEL"),
        ("sun_prime_pow2_odd_variant", "DISPROVED_BY_LEAN_KERNEL"),
        ("sun_1211_1588_conj1", "PARTIAL_PROGRESS_WITH_BOUNDED_CERTIFICATE"),
    ],
)
def test_end_to_end_zhi_wei_sun_suite(bench_id: str, expected_verdict: str) -> None:
    cfg = ForgeConfig.load(PROJECT_ROOT)
    cfg.bounded_certificate_n = 35
    pipe = ConjecturePipeline(cfg=cfg, workspace_root=PROJECT_ROOT, override_provider="offline")
    outcome = pipe.solve(bench_id)

    assert outcome.verdict == expected_verdict
    assert outcome.verification["ok"] is True
    assert outcome.verification["has_sorry"] is False
    assert outcome.verification["axiom_clean"] is True
    assert outcome.audit["passed"] is True
    assert len(outcome.natural_language_proof.strip()) > 80
    assert "自然语言数学证明与证伪" in outcome.report_markdown
    assert Path(outcome.lean_artifact_path).exists() or Path(PROJECT_ROOT / outcome.lean_artifact_path).exists()
    assert Path(outcome.report_path).exists() or Path(PROJECT_ROOT / outcome.report_path).exists()


def test_mcp_server_and_integrations() -> None:
    written = write_official_cli_integrations(PROJECT_ROOT)
    assert (PROJECT_ROOT / ".gemini" / "settings.json").exists()
    assert (PROJECT_ROOT / "GEMINI.md").exists()
    assert (PROJECT_ROOT / ".mcp.json").exists()
    assert (PROJECT_ROOT / "CLAUDE.md").exists()
    assert (PROJECT_ROOT / "AGENTS.md").exists()
    assert len(written) >= 5

    server = ConjectureForgeMCPServer(PROJECT_ROOT)
    init_resp = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp["result"]["serverInfo"]["name"] == "conjecture-forge"

    tools_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {"list_sun_conjectures", "cas_explore", "lean_verify_and_audit", "solve_conjecture", "quota_ledger"} <= tool_names

    verify_call = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "lean_verify_and_audit",
                "arguments": {
                    "lean_code": "import ConjectureForge.Prelude\nopen ConjectureForge\ntheorem mcp_p13 : PrimeNat 13 := by sorry\n",
                    "auto_fill_sorry": True,
                },
            },
        }
    )
    payload = json.loads(verify_call["result"]["content"][0]["text"])
    assert payload["fully_proved"] is True
    assert payload["zero_cost_sweep"]["holes_closed"] == 1
