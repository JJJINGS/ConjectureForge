"""Multi-tenant security penetration tests & end-to-end Web Studio verification."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest
import requests

from conjecture_forge.cas.explorer import CASExplorer
from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.providers.router import BudgetExceededError, FrugalModelRouter
from conjecture_forge.web.server import create_http_server


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def multi_tenant_env(tmp_path: Path):
    test_db = tmp_path / "multi_tenant_test.sqlite3"
    srv = create_http_server(host="127.0.0.1", port=0, project_dir=PROJECT_ROOT, db_path=test_db)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}", test_db
    finally:
        srv.shutdown()
        srv.server_close()


def test_ui_themes_bilingual_and_security_headers(multi_tenant_env) -> None:
    base_url, _ = multi_tenant_env
    r = requests.get(f"{base_url}/", timeout=5)
    assert r.status_code == 200
    html = r.text

    # Verify 4 color themes & instant bilingual zh/en dictionary exist
    for theme in ('data-theme="paper"', '[data-theme="obsidian"]', '[data-theme="cambridge"]', '[data-theme="nordic"]'):
        assert theme in html
    assert "setLang('zh')" in html and "setLang('en')" in html

    # Verify HTTP hardening headers
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("Referrer-Policy") == "no-referrer"
    assert "frame-ancestors 'none'" in (r.headers.get("Content-Security-Policy") or "")


def test_unauthenticated_lockdown_and_csrf_protection(multi_tenant_env) -> None:
    base_url, _ = multi_tenant_env

    # Unauthenticated visitors CANNOT access workspace data, jobs, or vault
    assert requests.get(f"{base_url}/api/bootstrap", timeout=5).status_code == 401
    assert requests.get(f"{base_url}/api/ledger", timeout=5).status_code == 401
    assert requests.post(f"{base_url}/api/solve/start", json={"target": "sun_det_quadratic_3x3"}, timeout=5).status_code == 401

    # Register Alice
    alice = requests.Session()
    reg = alice.post(
        f"{base_url}/api/auth/register",
        json={"username": "alice_math", "password": "AliceSecretPassword!2026"},
        timeout=5,
    )
    assert reg.status_code == 200
    csrf = reg.json()["csrf_token"]
    assert "HttpOnly" in (reg.headers.get("Set-Cookie") or "")
    assert "SameSite=Strict" in (reg.headers.get("Set-Cookie") or "")

    # Missing or forged X-CSRF-Token on state-changing POST MUST be rejected with 403!
    no_csrf = alice.post(
        f"{base_url}/api/vault/save",
        json={"provider": "deepseek", "api_key": "sk-alice-123456789012345"},
        timeout=5,
    )
    assert no_csrf.status_code == 403

    bad_csrf = alice.post(
        f"{base_url}/api/vault/save",
        headers={"X-CSRF-Token": "forged-token"},
        json={"provider": "deepseek", "api_key": "sk-alice-123456789012345"},
        timeout=5,
    )
    assert bad_csrf.status_code == 403

    # Valid CSRF succeeds
    ok_csrf = alice.post(
        f"{base_url}/api/vault/save",
        headers={"X-CSRF-Token": csrf},
        json={"provider": "deepseek", "api_key": "sk-alice-123456789012345"},
        timeout=5,
    )
    assert ok_csrf.status_code == 200


def test_cross_tenant_isolation_and_aes_gcm_zero_leak(multi_tenant_env) -> None:
    base_url, db_path = multi_tenant_env
    alice_secret_key = "sk-alice-ultra-private-key-987654321"

    # 1. Alice creates an account, saves an encrypted key, and runs a proof
    alice = requests.Session()
    r_alice = alice.post(
        f"{base_url}/api/auth/register",
        json={"username": "alice_sun", "password": "AliceVaultPassword!99"},
        timeout=5,
    )
    assert r_alice.status_code == 200
    alice_csrf = r_alice.json()["csrf_token"]

    sv = alice.post(
        f"{base_url}/api/vault/save",
        headers={"X-CSRF-Token": alice_csrf},
        json={"provider": "deepseek", "api_key": alice_secret_key, "persist_to_vault": True},
        timeout=5,
    )
    assert sv.status_code == 200
    assert alice_secret_key not in sv.text

    # Verify raw SQLite file on disk NEVER contains Alice's plaintext API key!
    raw_db_bytes = db_path.read_bytes()
    assert alice_secret_key.encode("utf-8") not in raw_db_bytes
    with sqlite3.connect(str(db_path)) as conn:
        enc_val = conn.execute("SELECT encrypted_key FROM user_vault").fetchone()[0]
        assert alice_secret_key not in enc_val

    # Verify even Alice's own `/api/bootstrap` only returns a mask, never the raw secret
    boot_alice = alice.get(f"{base_url}/api/bootstrap", timeout=5)
    assert alice_secret_key not in boot_alice.text

    # Alice runs a Zhi-Wei Sun disproof job via SSE
    start_resp = alice.post(
        f"{base_url}/api/solve/start",
        headers={"X-CSRF-Token": alice_csrf},
        json={
            "target": "sun_1211_1588_sqrt_variant",
            "provider": "offline",
            "max_cost_usd": 0.20,
            "max_time_sec": 60,
            "max_requests": 5,
            "cas_bound": 300,
        },
        timeout=10,
    )
    assert start_resp.status_code == 200
    alice_job_id = start_resp.json()["job_id"]

    done_payload = None
    with alice.get(f"{base_url}/api/solve/stream/{alice_job_id}", stream=True, timeout=45) as resp:
        assert resp.status_code == 200
        cur_ev = ""
        for line in resp.iter_lines(decode_unicode=True):
            if not line:
                continue
            if line.startswith("event:"):
                cur_ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and cur_ev == "done":
                done_payload = json.loads(line.split(":", 1)[1].strip())
                break

    assert done_payload is not None
    alice_outcome = done_payload["outcome"]
    alice_run_id = alice_outcome["run_id"]
    assert alice_outcome["verdict"] == "DISPROVED_BY_LEAN_KERNEL"
    assert "sun_1211_1588_sqrt_variant_disproved" in alice_outcome["final_lean_code"]
    assert "3 \\times 7" in alice_outcome["natural_language_proof"]
    assert "\\blacksquare" in alice_outcome["natural_language_proof"]
    assert "自然语言数学证明与证伪" in alice_outcome["report_markdown"]

    # 2. Bob registers a completely separate account on the same public server
    bob = requests.Session()
    r_bob = bob.post(
        f"{base_url}/api/auth/register",
        json={"username": "bob_intruder", "password": "BobOwnPassword!88"},
        timeout=5,
    )
    assert r_bob.status_code == 200
    bob_csrf = r_bob.json()["csrf_token"]

    # Bob's bootstrap & ledger MUST NOT reveal Alice's saved key mask or Alice's run records!
    bob_boot = bob.get(f"{base_url}/api/bootstrap", timeout=5).json()
    ds_entry = next(p for p in bob_boot["providers"] if p["id"] == "deepseek")
    assert ds_entry["has_saved_key"] is False
    assert ds_entry["key_mask"] == ""
    assert len(bob_boot["ledger"]["recent_runs"]) == 0

    # Bob attempts direct IDOR attacks on Alice's run_id and job_id -> ALL MUST FAIL (404)!
    assert bob.get(f"{base_url}/api/runs/{alice_run_id}", timeout=5).status_code == 404
    assert bob.delete(f"{base_url}/api/runs/{alice_run_id}", headers={"X-CSRF-Token": bob_csrf}, timeout=5).status_code == 404
    assert bob.get(f"{base_url}/api/solve/job/{alice_job_id}", timeout=5).status_code == 404
    assert bob.get(f"{base_url}/api/solve/stream/{alice_job_id}", timeout=5).status_code == 404
    assert bob.post(f"{base_url}/api/solve/cancel/{alice_job_id}", headers={"X-CSRF-Token": bob_csrf}, timeout=5).status_code == 404

    # 3. Alice wipes her data -> 0 runs & 0 saved keys left for Alice
    wipe_r = alice.post(f"{base_url}/api/user/wipe", headers={"X-CSRF-Token": alice_csrf}, timeout=5)
    assert wipe_r.status_code == 200
    alice_after = alice.get(f"{base_url}/api/bootstrap", timeout=5).json()
    assert len(alice_after["ledger"]["recent_runs"]) == 0
    assert next(p for p in alice_after["providers"] if p["id"] == "deepseek")["has_saved_key"] is False


def test_guest_auto_wipe_and_cas_ast_sandbox(multi_tenant_env) -> None:
    base_url, _ = multi_tenant_env

    guest = requests.Session()
    g_res = guest.post(f"{base_url}/api/auth/guest", json={}, timeout=5)
    assert g_res.status_code == 200
    assert g_res.json()["user"]["is_guest"] is True
    g_csrf = g_res.json()["csrf_token"]
    assert guest.get(f"{base_url}/api/bootstrap", timeout=5).status_code == 200

    # Guest logs out -> session invalidated immediately
    lo = guest.post(f"{base_url}/api/auth/logout", headers={"X-CSRF-Token": g_csrf}, json={}, timeout=5)
    assert lo.status_code == 200
    assert guest.get(f"{base_url}/api/bootstrap", timeout=5).status_code == 401

    # CAS AST security gate blocks file read, OS import, and dunder reflection escape
    cas = CASExplorer(timeout_sec=5)
    for exploit in (
        "import subprocess\nsubprocess.run(['id'])",
        "data = open('/etc/passwd').read()",
        "x = ().__class__.__base__.__subclasses__()",
    ):
        rep = cas.run_script(exploit)
        assert rep.status == "error"
        assert "Blocked by CAS security sandbox" in rep.summary

    # Time-limit guard check
    cancel_ev = threading.Event()
    cancel_ev.set()
    router = FrugalModelRouter(cfg=ForgeConfig(budget=BudgetPolicy(max_time_sec=10)), cancel_event=cancel_ev)
    with pytest.raises(BudgetExceededError):
        router.check_time_and_cancel()


def test_big_three_one_click_web_oauth_urls_and_ssrf_guard(multi_tenant_env) -> None:
    base_url, _ = multi_tenant_env

    u1 = requests.Session()
    r1 = u1.post(f"{base_url}/api/auth/guest", json={}, timeout=5)
    csrf1 = r1.json()["csrf_token"]

    u2 = requests.Session()
    r2 = u2.post(f"{base_url}/api/auth/guest", json={}, timeout=5)
    csrf2 = r2.json()["csrf_token"]

    expected_hosts = {
        "gemini": "https://accounts.google.com/o/oauth2/",
        "chatgpt": "https://auth.openai.com/oauth/authorize",
        "claude": "https://claude.ai/oauth/authorize",
    }

    chatgpt_sid = ""
    for svc, prefix in expected_hosts.items():
        res = u1.post(
            f"{base_url}/api/auth/cli-login/start",
            headers={"X-CSRF-Token": csrf1},
            json={"service": svc},
            timeout=12,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["auth_url"].startswith(prefix), f"Unexpected OAuth URL for {svc}: {body}"
        sid = body["session_id"]
        if svc == "chatgpt":
            chatgpt_sid = sid
            assert body["expected_callback_port"] == 1455

        # Cross-tenant OAuth session hijacking MUST be blocked (404 / 400)!
        assert u2.get(f"{base_url}/api/auth/cli-login/poll/{sid}", timeout=5).status_code == 404
        hijack = u2.post(
            f"{base_url}/api/auth/cli-login/input/{sid}",
            headers={"X-CSRF-Token": csrf2},
            json={"code": "fake"},
            timeout=5,
        )
        assert hijack.status_code == 400

    # SSRF port guard: relaying a callback to any port other than 1455 MUST be rejected!
    ssrf_try = u1.post(
        f"{base_url}/api/auth/cli-login/input/{chatgpt_sid}",
        headers={"X-CSRF-Token": csrf1},
        json={"code": "http://localhost:9999/auth/callback?code=abc&state=xyz"},
        timeout=5,
    )
    assert ssrf_try.status_code == 400

    u1.post(f"{base_url}/api/auth/logout", headers={"X-CSRF-Token": csrf1}, json={}, timeout=5)
    u2.post(f"{base_url}/api/auth/logout", headers={"X-CSRF-Token": csrf2}, json={}, timeout=5)

