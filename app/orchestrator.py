import asyncio
import os
import time
import uuid
import httpx
from agentops_core import RustControlPlane


class AgentOrchestrator:
    def __init__(self, control_plane: RustControlPlane) -> None:
        self.cp = control_plane
        self.primary_model = os.getenv("PRIMARY_MODEL", "gpt-4o")
        self.fallback_model = os.getenv("FALLBACK_MODEL", "gpt-4o-mini")
        self.api_key = os.getenv("OPENAI_API_KEY", "")
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        self.inject_fault_mode: str | None = None

    async def _invoke_llm(self, model: str, prompt: str) -> tuple[str, int, int, int]:
        t0 = time.perf_counter()

        if self.inject_fault_mode == "rate_limit" and model == self.primary_model:
            await asyncio.sleep(0.012)
            raise RuntimeError("HTTP_429_RATE_LIMIT")

        if self.api_key:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 256,
                    },
                )
                if resp.status_code == 429:
                    raise RuntimeError("HTTP_429_RATE_LIMIT")
                resp.raise_for_status()
                data = resp.json()
                text = data["choices"][0]["message"]["content"]
                usage = data.get("usage", {})
                tokens_in = int(usage.get("prompt_tokens", max(1, len(prompt) // 4)))
                tokens_out = int(usage.get("completion_tokens", max(1, len(text) // 4)))
                latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
                return text, tokens_in, tokens_out, latency_ms

        await asyncio.sleep(0.006 if model == self.fallback_model else 0.014)
        tokens_in = max(12, len(prompt) // 4)
        tokens_out = 48
        latency_ms = max(1, int((time.perf_counter() - t0) * 1000))
        reply = f"[{model}] Synthesized operational plan for: {prompt[:96]}"
        return reply, tokens_in, tokens_out, latency_ms

    async def run_workflow(self, task: str, requested_steps: int = 2) -> dict:
        trace_id = f"tr-{uuid.uuid4().hex[:10]}"
        clean_task, redacted_secrets = self.cp.sanitize(task, 1024)
        run_spent = 0
        steps_executed = []
        final_output = ""

        for step in range(1, requested_steps + 1):
            est_cost = self.cp.estimate_cost(self.primary_model, len(clean_task) // 4 + 20, 64)
            allowed, reason = self.cp.preflight(step, run_spent, est_cost)

            if not allowed:
                if "OPEN" in reason:
                    fb_cost = self.cp.estimate_cost(
                        self.fallback_model, len(clean_task) // 4 + 20, 48
                    )
                    text, t_in, t_out, lat = await self._invoke_llm(
                        self.fallback_model, f"Step {step}: {clean_task}"
                    )
                    cost = self.cp.record_span(
                        trace_id, step, self.fallback_model, t_in, t_out, lat, "OK", None
                    )
                    run_spent += cost
                    final_output = text
                    steps_executed.append(
                        {
                            "step": step,
                            "model": self.fallback_model,
                            "status": "CIRCUIT_OPEN_FALLBACK_OK",
                            "cost_micro_usd": cost,
                        }
                    )
                    continue

                return {
                    "trace_id": trace_id,
                    "status": "GUARD_STOPPED",
                    "reason": reason,
                    "redacted_secrets": redacted_secrets,
                    "run_spent_micro_usd": run_spent,
                    "steps": steps_executed,
                }

            try:
                text, t_in, t_out, lat = await self._invoke_llm(
                    self.primary_model, f"Step {step}: {clean_task}"
                )
                cost = self.cp.record_span(
                    trace_id, step, self.primary_model, t_in, t_out, lat, "OK", None
                )
                run_spent += cost
                final_output = text
                steps_executed.append(
                    {"step": step, "model": self.primary_model, "status": "OK", "cost_micro_usd": cost}
                )
            except Exception as exc:
                err_code = str(exc) or "UPSTREAM_ERROR"
                # Record primary failure; if failure_threshold is hit, breaker transitions to OPEN
                self.cp.record_span(
                    trace_id, step, self.primary_model, 40, 0, 15, "ERROR", err_code
                )
                snap_after_err = self.cp.snapshot()
                if snap_after_err["breaker_state"] != "OPEN":
                    self.cp.record_span(
                        trace_id, step, self.primary_model, 40, 0, 15, "ERROR", err_code
                    )

                text, t_in, t_out, lat = await self._invoke_llm(
                    self.fallback_model, f"Fallback Step {step}: {clean_task}"
                )
                fb_cost = self.cp.estimate_cost(self.fallback_model, t_in, t_out)
                run_spent += fb_cost
                final_output = text
                steps_executed.append(
                    {
                        "step": step,
                        "model": self.fallback_model,
                        "status": f"RECOVERED_FROM_{err_code}",
                        "cost_micro_usd": fb_cost,
                    }
                )

        return {
            "trace_id": trace_id,
            "status": "COMPLETED",
            "redacted_secrets": redacted_secrets,
            "run_spent_micro_usd": run_spent,
            "output": final_output,
            "steps": steps_executed,
        }