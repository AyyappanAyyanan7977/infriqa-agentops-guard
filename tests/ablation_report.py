import asyncio
from agentops_core import RustControlPlane
from app.orchestrator import AgentOrchestrator

async def run_regime(name: str, steps_per_run: int, runs: int, fault_mode: str | None) -> dict:
    cp = RustControlPlane(capacity=2048, max_steps_per_run=5, max_run_micro_usd=25_000, global_budget_micro_usd=5_000_000, failure_threshold=2, recovery_timeout_ms=4_000)
    orch = AgentOrchestrator(cp)
    orch.inject_fault_mode = fault_mode
    completed = 0
    guard_stopped = 0
    for i in range(runs):
        res = await orch.run_workflow(f"Experiment {name} run #{i}", requested_steps=steps_per_run)
        if res["status"] == "COMPLETED":
            completed += 1
        else:
            guard_stopped += 1
    snap = cp.snapshot()
    return {
        "regime": name,
        "completed": completed,
        "guard_stopped": guard_stopped,
        "p50_ms": snap["p50_latency_ms"],
        "p95_ms": snap["p95_latency_ms"],
        "p99_ms": snap["p99_latency_ms"],
        "error_rate_pct": snap["error_rate_pct"],
        "spent_uusd": snap["total_spent_micro_usd"],
        "saved_uusd": snap["total_saved_micro_usd"],
        "blocked_loops": snap["blocked_loops"],
        "breaker": snap["breaker_state"],
    }

async def main() -> None:
    results = [
        await run_regime("1_Baseline_2Steps", steps_per_run=2, runs=10, fault_mode=None),
        await run_regime("2_LoopGuard_9Steps", steps_per_run=9, runs=5, fault_mode=None),
        await run_regime("3_Fault429_Fallback", steps_per_run=2, runs=8, fault_mode="rate_limit"),
    ]
    print("\n=== OPERATE ABLATION & FAULT EXPERIMENT REPORT ===")
    for r in results:
        print(f"{r['regime']:22s} ^| ok={r['completed']:2d} stopped={r['guard_stopped']:2d} ^| p50={r['p50_ms']:3d}ms p95={r['p95_ms']:3d}ms p99={r['p99_ms']:3d}ms ^| err={r['error_rate_pct']:5.1f}%% ^| spent={r['spent_uusd']:6d}u$ saved={r['saved_uusd']:6d}u$ ^| loops={r['blocked_loops']} breaker={r['breaker']}")

if __name__ == "__main__":
    asyncio.run(main())
