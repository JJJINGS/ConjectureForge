"""End-to-end automated tests for ConjectureForge Web Studio (`cforge web`)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
import requests

from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.providers.router import BudgetExceededError, FrugalModelRouter
from conjecture_forge.web.server import create_http_server


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def live_web_url():
    srv = create_http_server(host="127.0.0.1", port=0, project_dir=PROJECT_ROOT)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_web_index_and_bootstrap(live_web_url: str) -> None:
    r_html = requests.get(f"{live_web_url}/", timeout=5)
    assert r_html.status_code == 200
    assert "ConjectureForge Web Studio" in r_html.text

    r_boot = requests.get(f"{live_web_url}/api/bootstrap", timeout=10)
    assert r_boot.status_code == 200
    data = r_boot.json()
    assert data["health"]["lean_available"] is True
    prov_ids = {p["id"] for p in data["providers"]}
    assert {"gemini-login", "chatgpt-login", "claude-login", "gemini", "openai", "anthropic", "deepseek", "qwen"} <= prov_ids
    bench_ids = {b["id"] for b in data["benchmarks"]}
    assert "sun_1211_1588_conj1" in bench_ids


def test_web_one_click_solve_and_sse_stream(live_web_url: str) -> None:
    start_resp = requests.post(
        f"{live_web_url}/api/solve/start",
        json={
            "target": "sun_1211_1588_sqrt_variant",
            "provider": "offline",
            "max_cost_usd": 0.25,
            "max_time_sec": 60,
            "max_requests": 6,
            "cas_bound": 500,
        },
        timeout=10,
    )
    assert start_resp.status_code == 200
    job_id = start_resp.json()["job_id"]

    stages_seen = []
    done_payload = None
    with requests.get(f"{live_web_url}/api/solve/stream/{job_id}", stream=True, timeout=45) as resp:
        assert resp.status_code == 200
        cur_event = ""
        for raw_line in resp.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            if raw_line.startswith("event:"):
                cur_event = raw_line.split(":", 1)[1].strip()
            elif raw_line.startswith("data:"):
                payload = json.loads(raw_line.split(":", 1)[1].strip())
                if cur_event == "stage":
                    stages_seen.append(payload["stage"])
                elif cur_event == "done":
                    done_payload = payload
                    break

    assert done_payload is not None
    assert done_payload["status"] == "completed"
    outcome = done_payload["outcome"]
    assert outcome["verdict"] == "DISPROVED_BY_LEAN_KERNEL"
    assert "theorem sun_1211_1588_sqrt_variant_disproved" in outcome["final_lean_code"]
    assert "ConjectureForge Formal Research Report" in outcome["report_markdown"]
    assert len(stages_seen) >= 3

    # Verify artifact reload endpoint
    art_resp = requests.get(
        f"{live_web_url}/api/artifact",
        params={"conjecture_id": "sun_1211_1588_sqrt_variant"},
        timeout=5,
    )
    assert art_resp.status_code == 200
    assert "sun_1211_1588_sqrt_variant_disproved" in art_resp.json()["lean_code"]


def test_web_account_login_endpoint_and_wallclock_guard(live_web_url: str) -> None:
    # Account login endpoint returns clean structured guidance or active session
    r_login = requests.post(
        f"{live_web_url}/api/auth/cli-login/start",
        json={"service": "gemini"},
        timeout=5,
    )
    assert r_login.status_code == 200
    assert r_login.json()["provider_id"] == "gemini-login"

    # Wall-clock time limit & cancel_event enforcement
    cancel_ev = threading.Event()
    cancel_ev.set()
    cfg = ForgeConfig(budget=BudgetPolicy(max_time_sec=10))
    router = FrugalModelRouter(cfg=cfg, cancel_event=cancel_ev)
    with pytest.raises(BudgetExceededError):
        router.check_time_and_cancel()
