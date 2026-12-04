from fastapi.testclient import TestClient
from agentops_core import RustControlPlane
from app.main import app


def test_rust_sanitizer_and_budget():
    cp = RustControlPlane(capacity=32, max_steps_per_run=3, max_run_micro_usd=500)
    clean, count = cp.sanitize("Using key sk-live-9988776655 for deploy", 100)
    assert count == 1
    assert "[REDACTED]" in clean
    assert "sk-live" not in clean

    ok, _ = cp.preflight(1, 0, 200)
    assert ok is True

    blocked, reason = cp.preflight(4, 200, 100)
    assert blocked is False
    assert "max_steps" in reason


def test_api_run_loop_guard_and_chaos_recovery():
    client = TestClient(app)

    # 1. Normal execution with secret redaction
    r1 = client.post("/v1/agent/run", json={"task": "Deploy with Bearer abcdef12345", "steps": 2})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["status"] == "COMPLETED"
    assert body1["redacted_secrets"] == 1

    # 2. Runaway loop blocked at step 6 (max_steps_per_run=5)
    r2 = client.post("/v1/agent/run", json={"task": "Infinite tool loop", "steps": 8})
    assert r2.status_code == 200
    assert r2.json()["status"] == "GUARD_STOPPED"

    # 3. Chaos fault injection -> automatic model fallback + circuit breaker trip
    client.post("/v1/chaos/inject", json={"mode": "rate_limit"})
    r3 = client.post("/v1/agent/run", json={"task": "Analyze incident logs", "steps": 2})
    assert r3.status_code == 200
    assert r3.json()["status"] == "COMPLETED"

    tel = client.get("/v1/ops/telemetry").json()
    assert tel["breaker_state"] == "OPEN"
    assert tel["blocked_loops"] >= 1
    assert tel["total_saved_micro_usd"] > 0

    # 4. Reset fault and verify recovery
    client.post("/v1/chaos/inject", json={"mode": None})
    assert client.get("/v1/ops/telemetry").json()["breaker_state"] == "CLOSED"