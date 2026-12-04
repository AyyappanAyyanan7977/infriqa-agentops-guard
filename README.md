# Infriqa AgentOps & Cost-Guard Control Plane (Python + Rust)

An enterprise AI runtime governance and reliability control plane built for the **Infriqa Design. Build. Operate. Challenge**. It pairs a **Python (`asyncio` + FastAPI)** workflow orchestrator with a **Rust (`PyO3` `abi3`)** native hot-path engine (`agentops_core`) to enforce execution step limits, micro-USD budgets, secret redaction, automatic fallback routing, circuit-breaker recovery, and sub-millisecond telemetry.

## Problem Statement & Operational Value

Production AI agents frequently fail in ways simple LLM wrappers ignore:
- **Runaway agent loops:** Recursive tool or planning steps can multiply token spend and latency before a workflow finishes.
- **Unbounded token & API costs:** Floating-point approximations and missing per-run or global budget caps expose teams to cost spikes.
- **Upstream rate limits & cascading outages (`HTTP 429`):** Repeated calls against a throttled primary model waste retries and degrade user experience.
- **Secret leakage in logs & prompts:** Bearer tokens and API keys (`sk-...`, `Bearer ...`) can leak into traces or diagnostics if not sanitized inline.
- **Missing Day-2 observability:** Operators need percentile latency (`P50`, `P95`, `P99`), error rates, cost-saved metrics, and root-cause failure signatures—not raw unaggregated logs.

## Lifecycle Alignment: Design → Build → Operate

### 1. Design
- **Hybrid Control-Plane Boundary:** Keep async I/O, LLM provider calls, and fallback orchestration in Python (`app/orchestrator.py`) and HTTP/operator endpoints in FastAPI (`app/main.py`), while moving stateful guardrails, secret sanitization, circuit breaking, and quantile latency math into a mutex-protected Rust core (`src/lib.rs`).
- **Integer Micro-USD Accounting:** Track costs in `µUSD` (`1 USD = 1,000,000 µUSD`) using saturating integer arithmetic to prevent rounding drift and overflow.
- **Day-1 to Day-2 Operator Console:** Serve a daylight white and sky-blue operator UI at `/` with live KPI cards, root-cause diagnostics, loop/chaos controls, and a collapsible raw telemetry inspector.

```mermaid
flowchart LR
    Client[Operator Console / API Client] --> API[FastAPI Edge: app/main.py]
    API --> Orch[Async Orchestrator: app/orchestrator.py]
    Orch <-->|PyO3 FFI| Core[Rust Control Plane: agentops_core]
    Core --> Guard[Step Ceiling & Micro-USD Budget Guard]
    Core --> Breaker[Circuit Breaker: CLOSED / OPEN / HALF_OPEN]
    Core --> Redact[Single-Pass Secret Sanitizer & Truncator]
    Core --> Ring[2,048-Span Ring Buffer & Quantile Stats]
    Orch --> LLM[Primary Model + Fallback Model]