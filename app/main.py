from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from agentops_core import RustControlPlane
from app.orchestrator import AgentOrchestrator

app = FastAPI(title="Infriqa AgentOps & Cost-Guard Control Plane", version="1.0.0")
control_plane = RustControlPlane(
    capacity=2048,
    max_steps_per_run=5,
    max_run_micro_usd=25_000,
    global_budget_micro_usd=5_000_000,
    failure_threshold=2,
    recovery_timeout_ms=4_000,
)
orchestrator = AgentOrchestrator(control_plane)


class AgentRunRequest(BaseModel):
    task: str = Field(..., min_length=3, max_length=4000)
    steps: int = Field(default=2, ge=1, le=20)


class ChaosRequest(BaseModel):
    mode: str | None = Field(default=None, description="rate_limit or None to clear")


@app.get("/health")
async def health() -> dict:
    return {"status": "healthy", "engine": "rust-pyo3-abi3"}


@app.post("/v1/agent/run")
async def run_agent(req: AgentRunRequest) -> dict:
    return await orchestrator.run_workflow(req.task, req.steps)


@app.post("/v1/chaos/inject")
async def inject_chaos(req: ChaosRequest) -> dict:
    orchestrator.inject_fault_mode = req.mode
    if req.mode is None:
        control_plane.reset_breaker()
    return {"inject_fault_mode": orchestrator.inject_fault_mode, "telemetry": control_plane.snapshot()}


@app.get("/v1/ops/telemetry")
async def get_telemetry() -> dict:
    return control_plane.snapshot()
from datetime import datetime, timezone
from fastapi.responses import PlainTextResponse


class DriftAuditRequest(BaseModel):
    max_recursion_depth: int = Field(default=12, ge=1, le=100)
    timeout_seconds: int = Field(default=45, ge=1, le=300)
    egress_hosts: list[str] = Field(default=["https://api.openai.com", "http://internal-tool.local"])
    has_fallback_model: bool = Field(default=True)


@app.post("/v1/ops/drift-audit")
async def audit_drift(req: DriftAuditRequest) -> dict:
    return control_plane.audit_config_drift(
        req.max_recursion_depth,
        req.timeout_seconds,
        req.egress_hosts,
        req.has_fallback_model,
    )


@app.get("/v1/ops/export-report", response_class=PlainTextResponse)
async def export_operational_report() -> str:
    snap = control_plane.snapshot()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    causes = "\n".join(f"- `{k}`: {v} occurrence(s)" for k, v in snap["top_root_causes"]) or "- None"
    return (
        f"# Infriqa AgentOps & Cost-Guard — Live Operational Evidence\n"
        f"Generated: {ts}\n\n"
        f"## Runtime Health & SLA Metrics\n"
        f"- **Circuit Breaker State:** {snap['breaker_state']}\n"
        f"- **Total Spans Recorded:** {snap['total_spans_recorded']} (Ring Buffer: {snap['buffered_spans']}/{snap['ring_capacity']})\n"
        f"- **Latency Percentiles:** Mean={snap['mean_latency_ms']}ms | P50={snap['p50_latency_ms']}ms | P95={snap['p95_latency_ms']}ms | P99={snap['p99_latency_ms']}ms\n"
        f"- **Error Rate:** {snap['error_rate_pct']}%\n\n"
        f"## FinOps & Guardrail Savings\n"
        f"- **Total Spent:** {snap['total_spent_micro_usd']} uUSD\n"
        f"- **Total Saved (Prevented Loops & Open-Circuit Blocks):** {snap['total_saved_micro_usd']} uUSD\n"
        f"- **Unit Cost Rate:** {snap['cost_per_1k_spans_micro_usd']} uUSD / 1,000 spans\n"
        f"- **Blocked Runaway Loops:** {snap['blocked_loops']}\n\n"
        f"## Root-Cause Failure Signatures\n{causes}\n"
    )

@app.get("/", response_class=HTMLResponse)
async def operator_console() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Infriqa AgentOps Control Plane — Enterprise Cloud Console</title>
  <style>
    :root {
      --bg-canvas: #F8FBFF;
      --bg-surface: #FFFFFF;
      --bg-subtle: #F0F7FF;
      --sky-50: #F0F9FF;
      --sky-100: #E0F2FE;
      --sky-500: #0EA5E9;
      --sky-600: #0284C7;
      --sky-700: #0369A1;
      --text-primary: #0F172A;
      --text-secondary: #475569;
      --text-muted: #64748B;
      --border-light: #DBEAFE;
      --border-slate: #E2E8F0;
      --ok-bg: #ECFDF5;
      --ok-text: #047857;
      --ok-border: #A7F3D0;
      --warn-bg: #FEF2F2;
      --warn-text: #B91C1C;
      --warn-border: #FECACA;
      --amber-bg: #FFFBEB;
      --amber-text: #B45309;
      --amber-border: #FDE68A;
      --shadow-sm: 0 1px 2px rgba(2, 132, 199, 0.06);
      --shadow-md: 0 8px 24px -6px rgba(15, 23, 42, 0.08);
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
      background: linear-gradient(180deg, #EFF8FF 0%, var(--bg-canvas) 240px);
      color: var(--text-primary);
      line-height: 1.5;
    }

    .topbar {
      background: var(--bg-surface);
      border-bottom: 1px solid var(--border-light);
      position: sticky;
      top: 0;
      z-index: 20;
      box-shadow: var(--shadow-sm);
    }

    .topbar-inner {
      max-width: 1280px;
      margin: 0 auto;
      padding: 0.9rem 1.5rem;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 0.85rem;
    }

    .brand-mark {
      width: 40px;
      height: 40px;
      border-radius: 10px;
      background: linear-gradient(135deg, var(--sky-500), var(--sky-700));
      color: #FFFFFF;
      display: grid;
      place-items: center;
      font-weight: 800;
      font-size: 1rem;
      letter-spacing: -0.02em;
      box-shadow: 0 4px 12px rgba(2, 132, 199, 0.25);
    }

    .brand-title {
      font-size: 1.12rem;
      font-weight: 700;
      color: var(--text-primary);
      margin: 0;
    }

    .brand-sub {
      font-size: 0.82rem;
      color: var(--text-secondary);
      margin: 0.1rem 0 0;
    }

    .lifecycle-pills {
      display: flex;
      align-items: center;
      gap: 0.45rem;
      flex-wrap: wrap;
    }

    .pill {
      font-size: 0.75rem;
      font-weight: 600;
      padding: 0.32rem 0.7rem;
      border-radius: 999px;
      background: var(--sky-50);
      color: var(--sky-700);
      border: 1px solid var(--sky-100);
    }

    .container {
      max-width: 1280px;
      margin: 0 auto;
      padding: 1.5rem;
    }

    .hero-banner {
      background: var(--bg-surface);
      border: 1px solid var(--border-light);
      border-radius: 14px;
      padding: 1.25rem 1.5rem;
      box-shadow: var(--shadow-md);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 1.25rem;
      margin-bottom: 1.25rem;
    }

    .hero-copy h2 {
      margin: 0;
      font-size: 1.05rem;
      font-weight: 700;
      color: var(--sky-700);
    }

    .hero-copy p {
      margin: 0.25rem 0 0;
      font-size: 0.88rem;
      color: var(--text-secondary);
      max-width: 680px;
    }

    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
    }

    button {
      font-family: inherit;
      font-size: 0.84rem;
      font-weight: 600;
      padding: 0.58rem 0.95rem;
      border-radius: 9px;
      border: 1px solid transparent;
      cursor: pointer;
      transition: transform 0.08s ease, background-color 0.15s ease, box-shadow 0.15s ease;
    }

    button:active { transform: translateY(1px); }

    .btn-primary {
      background: var(--sky-600);
      color: #FFFFFF;
      box-shadow: 0 2px 8px rgba(2, 132, 199, 0.22);
    }
    .btn-primary:hover { background: var(--sky-700); }

    .btn-sky-outline {
      background: var(--sky-50);
      color: var(--sky-700);
      border-color: #BAE6FD;
    }
    .btn-sky-outline:hover { background: var(--sky-100); }

    .btn-danger {
      background: var(--warn-bg);
      color: var(--warn-text);
      border-color: var(--warn-border);
    }
    .btn-danger:hover { background: #FEE2E2; }

    .btn-recover {
      background: var(--ok-bg);
      color: var(--ok-text);
      border-color: var(--ok-border);
    }
    .btn-recover:hover { background: #D1FAE5; }

    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      gap: 0.95rem;
      margin-bottom: 1.25rem;
    }

    @media (max-width: 1080px) {
      .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
    @media (max-width: 560px) {
      .kpi-grid { grid-template-columns: 1fr; }
    }

    .kpi-card {
      background: var(--bg-surface);
      border: 1px solid var(--border-slate);
      border-top: 3px solid var(--sky-500);
      border-radius: 12px;
      padding: 1rem 1.1rem;
      box-shadow: var(--shadow-sm);
    }

    .kpi-label {
      font-size: 0.76rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-muted);
    }

    .kpi-value {
      font-size: 1.55rem;
      font-weight: 800;
      color: var(--text-primary);
      margin: 0.3rem 0 0.2rem;
      font-variant-numeric: tabular-nums;
    }

    .kpi-meta {
      font-size: 0.78rem;
      color: var(--text-secondary);
    }

    .badge {
      display: inline-block;
      padding: 0.22rem 0.6rem;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 700;
      margin-top: 0.25rem;
    }

    .badge-closed { background: var(--ok-bg); color: var(--ok-text); border: 1px solid var(--ok-border); }
    .badge-open { background: var(--warn-bg); color: var(--warn-text); border: 1px solid var(--warn-border); }
    .badge-half { background: var(--amber-bg); color: var(--amber-text); border: 1px solid var(--amber-border); }

    .main-grid {
      display: grid;
      grid-template-columns: 1.25fr 1fr;
      gap: 1.15rem;
      margin-bottom: 1.25rem;
    }

    @media (max-width: 960px) {
      .main-grid { grid-template-columns: 1fr; }
    }

    .panel {
      background: var(--bg-surface);
      border: 1px solid var(--border-slate);
      border-radius: 12px;
      padding: 1.2rem 1.3rem;
      box-shadow: var(--shadow-sm);
    }

    .panel-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 0.9rem;
      padding-bottom: 0.65rem;
      border-bottom: 1px solid var(--border-slate);
    }

    .panel-title {
      margin: 0;
      font-size: 0.96rem;
      font-weight: 700;
      color: var(--text-primary);
    }

    .panel-tag {
      font-size: 0.74rem;
      font-weight: 600;
      color: var(--sky-700);
      background: var(--sky-50);
      padding: 0.2rem 0.55rem;
      border-radius: 6px;
    }

    .metrics-row {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 0.7rem;
      margin-bottom: 1rem;
    }

    @media (max-width: 600px) {
      .metrics-row { grid-template-columns: repeat(2, 1fr); }
    }

    .mini-stat {
      background: var(--bg-subtle);
      border: 1px solid var(--border-light);
      border-radius: 9px;
      padding: 0.65rem 0.75rem;
    }

    .mini-stat .k { font-size: 0.72rem; color: var(--text-muted); font-weight: 600; }
    .mini-stat .v { font-size: 1.05rem; font-weight: 700; color: var(--sky-700); margin-top: 0.15rem; }

    .arch-flow {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 0.65rem;
      margin-top: 0.5rem;
    }

    @media (max-width: 700px) {
      .arch-flow { grid-template-columns: 1fr; }
    }

    .arch-node {
      background: var(--sky-50);
      border: 1px solid #BAE6FD;
      border-radius: 10px;
      padding: 0.75rem 0.85rem;
    }

    .arch-node strong {
      display: block;
      font-size: 0.82rem;
      color: var(--sky-700);
      margin-bottom: 0.2rem;
    }

    .arch-node span {
      font-size: 0.77rem;
      color: var(--text-secondary);
      display: block;
    }

    .cause-list {
      list-style: none;
      padding: 0;
      margin: 0;
    }

    .cause-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0.6rem 0.75rem;
      border-radius: 8px;
      background: var(--bg-canvas);
      border: 1px solid var(--border-slate);
      margin-bottom: 0.5rem;
      font-size: 0.84rem;
    }

    .cause-code {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-weight: 600;
      color: var(--text-primary);
    }

    .cause-count {
      background: var(--sky-100);
      color: var(--sky-700);
      font-weight: 700;
      font-size: 0.76rem;
      padding: 0.15rem 0.55rem;
      border-radius: 999px;
    }

    .event-box {
      background: var(--bg-subtle);
      border: 1px solid var(--border-light);
      border-radius: 9px;
      padding: 0.8rem 0.9rem;
      font-size: 0.82rem;
      color: var(--text-secondary);
      margin-top: 0.75rem;
    }

    details summary {
      cursor: pointer;
      font-size: 0.84rem;
      font-weight: 600;
      color: var(--sky-700);
      user-select: none;
    }

    pre {
      margin: 0.75rem 0 0;
      background: #0F172A;
      color: #E0F2FE;
      padding: 1rem;
      border-radius: 10px;
      font-size: 0.78rem;
      overflow-x: auto;
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <div class="brand-mark">IQ</div>
        <div>
          <h1 class="brand-title">Infriqa AgentOps & Cost-Guard Control Plane</h1>
          <p class="brand-sub">Enterprise AI Runtime Governance • Python Async Orchestrator + Rust PyO3 Hot Path</p>
        </div>
      </div>
      <div class="lifecycle-pills">
        <span class="pill">1. Design</span>
        <span class="pill">2. Build</span>
        <span class="pill">3. Operate</span>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="hero-banner">
      <div class="hero-copy">
        <h2>Production Reliability, Loop Protection & Micro-USD Cost Control</h2>
        <p>
          Enforces step ceilings, budget caps, automatic fallback routing, and circuit breaking in Rust while streaming
          real-time latency percentiles and root-cause diagnostics for live operational verification.
        </p>
      </div>
      <div class="actions">
        <button class="btn-primary" onclick="runTask()">Run Normal Agent (2 Steps)</button>
        <button class="btn-sky-outline" onclick="runLoop()">Test Loop Guard (9 Steps)</button>
        <button class="btn-danger" onclick="setChaos('rate_limit')">Inject HTTP 429 Fault</button>
        <button class="btn-recover" onclick="setChaos(null)">Recover & Reset Breaker</button>
      </div>
    </section>

    <section class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Circuit Breaker</div>
        <div id="breakerBadge" class="badge badge-closed">CLOSED</div>
        <div class="kpi-meta" id="breakerMeta">0 consecutive failures</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">P95 Latency</div>
        <div id="p95Val" class="kpi-value">0 ms</div>
        <div class="kpi-meta" id="p50p99Meta">P50: 0 ms • P99: 0 ms</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Total Spent</div>
        <div id="spentVal" class="kpi-value">0 μUSD</div>
        <div class="kpi-meta" id="costPer1kMeta">0 μUSD / 1k spans</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Cost Saved</div>
        <div id="savedVal" class="kpi-value">0 μUSD</div>
        <div class="kpi-meta">Prevented overruns & trips</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Blocked Loops</div>
        <div id="loopsVal" class="kpi-value">0</div>
        <div class="kpi-meta" id="spansMeta">0 spans recorded</div>
      </div>
    </section>

    <section class="main-grid">
      <div class="panel">
        <div class="panel-header">
          <h3 class="panel-title">Latency & Reliability Distribution</h3>
          <span class="panel-tag">Rust Ring Buffer (2,048 Spans)</span>
        </div>
        <div class="metrics-row">
          <div class="mini-stat">
            <div class="k">Mean Latency</div>
            <div id="meanVal" class="v">0.0 ms</div>
          </div>
          <div class="mini-stat">
            <div class="k">Error Rate</div>
            <div id="errRateVal" class="v">0.0%</div>
          </div>
          <div class="mini-stat">
            <div class="k">Buffer Usage</div>
            <div id="bufVal" class="v">0 / 2048</div>
          </div>
          <div class="mini-stat">
            <div class="k">Total Spans</div>
            <div id="totalSpansVal" class="v">0</div>
          </div>
        </div>

        <div class="panel-header" style="margin-top: 0.5rem;">
          <h3 class="panel-title">Hybrid System Architecture</h3>
          <span class="panel-tag">Low-Overhead FFI</span>
        </div>
        <div class="arch-flow">
          <div class="arch-node">
            <strong>FastAPI Edge</strong>
            <span>REST endpoints, chaos triggers & operator console</span>
          </div>
          <div class="arch-node">
            <strong>Python Orchestrator</strong>
            <span>Async workflows, secret hygiene & model fallback</span>
          </div>
          <div class="arch-node">
            <strong>Rust Control Plane</strong>
            <span>Circuit breaker, micro-USD caps & quantile telemetry</span>
          </div>
        </div>

        <div class="event-box" id="lastActionBox">
          <strong>Latest Action:</strong> Ready — trigger a workflow run or chaos fault to inspect live behavior.
        </div>
      </div>

      <div class="panel">
        <div class="panel-header">
          <h3 class="panel-title">Root-Cause Diagnostics</h3>
          <span class="panel-tag">Top Failure Signatures</span>
        </div>
        <ul id="rootCausesList" class="cause-list">
          <li class="cause-item">
            <span class="cause-code">No anomalies detected</span>
            <span class="cause-count">0</span>
          </li>
        </ul>
      </div>
    </section>

    <section class="panel">
      <details>
        <summary>Inspect Raw Rust Telemetry JSON Payload</summary>
        <pre id="rawJson">Loading...</pre>
      </details>
    </section>
  </main>

  <script>
    function setActionStatus(text) {
      document.getElementById('lastActionBox').innerHTML = '<strong>Latest Action:</strong> ' + text;
    }

    function renderBreaker(state, failures) {
      const badge = document.getElementById('breakerBadge');
      badge.textContent = state;
      badge.className = 'badge ' + (
        state === 'OPEN' ? 'badge-open' : state === 'HALF_OPEN' ? 'badge-half' : 'badge-closed'
      );
      document.getElementById('breakerMeta').textContent = failures + ' consecutive failure(s)';
    }

    function renderRootCauses(causes) {
      const list = document.getElementById('rootCausesList');
      if (!causes || causes.length === 0) {
        list.innerHTML = '<li class="cause-item"><span class="cause-code">No anomalies detected</span><span class="cause-count">0</span></li>';
        return;
      }
      list.innerHTML = causes.map(([code, count]) =>
        '<li class="cause-item"><span class="cause-code">' + code + '</span><span class="cause-count">' + count + '</span></li>'
      ).join('');
    }

    async function refresh() {
      const res = await fetch('/v1/ops/telemetry');
      const d = await res.json();
      renderBreaker(d.breaker_state, d.consecutive_failures);
      document.getElementById('p95Val').textContent = d.p95_latency_ms + ' ms';
      document.getElementById('p50p99Meta').textContent = 'P50: ' + d.p50_latency_ms + ' ms \u2022 P99: ' + d.p99_latency_ms + ' ms';
      document.getElementById('spentVal').textContent = d.total_spent_micro_usd + ' \u03bcUSD';
      document.getElementById('costPer1kMeta').textContent = d.cost_per_1k_spans_micro_usd + ' \u03bcUSD / 1k spans';
      document.getElementById('savedVal').textContent = d.total_saved_micro_usd + ' \u03bcUSD';
      document.getElementById('loopsVal').textContent = d.blocked_loops;
      document.getElementById('spansMeta').textContent = d.total_spans_recorded + ' spans recorded';
      document.getElementById('meanVal').textContent = d.mean_latency_ms + ' ms';
      document.getElementById('errRateVal').textContent = d.error_rate_pct + '%';
      document.getElementById('bufVal').textContent = d.buffered_spans + ' / ' + d.ring_capacity;
      document.getElementById('totalSpansVal').textContent = d.total_spans_recorded;
      renderRootCauses(d.top_root_causes);
      document.getElementById('rawJson').textContent = JSON.stringify(d, null, 2);
    }

    async function runTask() {
      const res = await fetch('/v1/agent/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task: 'Audit cloud cluster health with token sk-secret123', steps: 2 })
      });
      const out = await res.json();
      setActionStatus('Normal workflow (' + out.trace_id + ') finished with status <strong>' + out.status + '</strong>, redacted ' + out.redacted_secrets + ' secret(s).');
      refresh();
    }

    async function runLoop() {
      const res = await fetch('/v1/agent/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task: 'Recursive tool call simulation', steps: 9 })
      });
      const out = await res.json();
      setActionStatus('Loop test (' + out.trace_id + ') returned <strong>' + out.status + '</strong> (' + (out.reason || 'completed') + ').');
      refresh();
    }

    async function setChaos(mode) {
      await fetch('/v1/chaos/inject', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode })
      });
      setActionStatus(mode ? 'Injected <strong>' + mode + '</strong> fault on primary model.' : 'Cleared fault injection and reset circuit breaker to <strong>CLOSED</strong>.');
      refresh();
    }

    refresh();
    setInterval(refresh, 2500);
  </script>
</body>
</html>"""