use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum BreakerState {
    Closed,
    Open,
    HalfOpen,
}

impl BreakerState {
    fn as_str(&self) -> &'static str {
        match self {
            BreakerState::Closed => "CLOSED",
            BreakerState::Open => "OPEN",
            BreakerState::HalfOpen => "HALF_OPEN",
        }
    }
}

#[derive(Clone, Debug)]
struct SpanRecord {
    trace_id: String,
    step: u32,
    model: String,
    tokens_in: u32,
    tokens_out: u32,
    latency_ms: u32,
    cost_micro_usd: u64,
    status: String,
    error_code: Option<String>,
}

struct ControlPlaneEngine {
    capacity: usize,
    max_steps_per_run: u32,
    max_run_micro_usd: u64,
    global_budget_micro_usd: u64,
    total_spans_recorded: u64,
    total_error_spans: u64,
    total_spent_micro_usd: u64,
    total_saved_micro_usd: u64,
    blocked_loops: u64,
    failure_threshold: u32,
    recovery_timeout_ms: u64,
    consecutive_failures: u32,
    breaker_state: BreakerState,
    opened_at_ms: u64,
    spans: VecDeque<SpanRecord>,
    error_counts: HashMap<String, u64>,
}

impl ControlPlaneEngine {
    fn new(
        capacity: usize,
        max_steps_per_run: u32,
        max_run_micro_usd: u64,
        global_budget_micro_usd: u64,
        failure_threshold: u32,
        recovery_timeout_ms: u64,
    ) -> Self {
        Self {
            capacity: capacity.max(16),
            max_steps_per_run: max_steps_per_run.max(1),
            max_run_micro_usd,
            global_budget_micro_usd,
            total_spans_recorded: 0,
            total_error_spans: 0,
            total_spent_micro_usd: 0,
            total_saved_micro_usd: 0,
            blocked_loops: 0,
            failure_threshold: failure_threshold.max(1),
            recovery_timeout_ms: recovery_timeout_ms.max(100),
            consecutive_failures: 0,
            breaker_state: BreakerState::Closed,
            opened_at_ms: 0,
            spans: VecDeque::with_capacity(capacity.max(16)),
            error_counts: HashMap::new(),
        }
    }

    fn estimate_cost_micro_usd(model: &str, tokens_in: u32, tokens_out: u32) -> u64 {
        let (in_rate, out_rate): (u64, u64) = match model {
            "gpt-4o" => (2_500, 10_000),
            "gpt-4o-mini" => (150, 600),
            "claude-3-5-sonnet" => (3_000, 15_000),
            "qwen2.5-coder-3b" => (0, 0),
            _ => (500, 1_500),
        };
        let in_cost = (tokens_in as u64).saturating_mul(in_rate) / 1_000_000;
        let out_cost = (tokens_out as u64).saturating_mul(out_rate) / 1_000_000;
        in_cost.saturating_add(out_cost).max(if in_rate > 0 { 1 } else { 0 })
    }

    fn sanitize_payload(input: &str, max_chars: usize) -> (String, usize) {
        let mut out = String::with_capacity(input.len().min(max_chars + 32));
        let mut chars_written = 0usize;
        let mut redacted_count = 0usize;
        let bytes = input.as_bytes();
        let mut i = 0usize;

        while i < bytes.len() && chars_written < max_chars {
            if bytes[i..].starts_with(b"sk-") || bytes[i..].starts_with(b"Bearer ") {
                redacted_count += 1;
                out.push_str("[REDACTED]");
                chars_written += 10;
                while i < bytes.len()
                    && !bytes[i].is_ascii_whitespace()
                    && bytes[i] != b'"'
                    && bytes[i] != b'\''
                {
                    i += 1;
                }
            } else if let Some(ch) = input[i..].chars().next() {
                out.push(ch);
                chars_written += 1;
                i += ch.len_utf8();
            } else {
                break;
            }
        }

        if i < bytes.len() {
            out.push_str("...[TRUNCATED]");
        }
        (out, redacted_count)
    }

    fn preflight_check(
        &mut self,
        step: u32,
        run_spent_micro_usd: u64,
        estimated_cost_micro_usd: u64,
        now: u64,
    ) -> (bool, String) {
        if step > self.max_steps_per_run {
            self.blocked_loops += 1;
            self.total_saved_micro_usd = self
                .total_saved_micro_usd
                .saturating_add(estimated_cost_micro_usd.max(250));
            self.record_error("GUARD:MAX_STEPS_EXCEEDED");
            return (
                false,
                format!("BLOCKED: step {} exceeds max_steps ({})", step, self.max_steps_per_run),
            );
        }

        if run_spent_micro_usd.saturating_add(estimated_cost_micro_usd) > self.max_run_micro_usd {
            self.total_saved_micro_usd = self
                .total_saved_micro_usd
                .saturating_add(estimated_cost_micro_usd);
            self.record_error("GUARD:RUN_BUDGET_CAP");
            return (false, "BLOCKED: per-run micro-USD budget cap reached".to_string());
        }

        if self.total_spent_micro_usd.saturating_add(estimated_cost_micro_usd)
            > self.global_budget_micro_usd
        {
            self.total_saved_micro_usd = self
                .total_saved_micro_usd
                .saturating_add(estimated_cost_micro_usd);
            self.record_error("GUARD:GLOBAL_BUDGET_CAP");
            return (false, "BLOCKED: global micro-USD budget cap reached".to_string());
        }

        match self.breaker_state {
            BreakerState::Closed => (true, "ALLOW".to_string()),
            BreakerState::HalfOpen => (true, "ALLOW_PROBE".to_string()),
            BreakerState::Open => {
                if now.saturating_sub(self.opened_at_ms) >= self.recovery_timeout_ms {
                    self.breaker_state = BreakerState::HalfOpen;
                    (true, "ALLOW_PROBE".to_string())
                } else {
                    self.total_saved_micro_usd = self
                        .total_saved_micro_usd
                        .saturating_add(estimated_cost_micro_usd);
                    self.record_error("BREAKER:CIRCUIT_OPEN");
                    (false, "BLOCKED: circuit breaker OPEN".to_string())
                }
            }
        }
    }

    fn record_error(&mut self, key: &str) {
        let count = self.error_counts.entry(key.to_string()).or_insert(0);
        *count += 1;
    }

    fn record_span(&mut self, span: SpanRecord, now: u64) {
        self.total_spans_recorded += 1;
        self.total_spent_micro_usd = self
            .total_spent_micro_usd
            .saturating_add(span.cost_micro_usd);

        if span.status == "OK" {
            self.consecutive_failures = 0;
            if self.breaker_state == BreakerState::HalfOpen {
                self.breaker_state = BreakerState::Closed;
            }
        } else {
            self.total_error_spans += 1;
            self.consecutive_failures += 1;
            let err_tag = format!(
                "{}:{}",
                span.model,
                span.error_code.as_deref().unwrap_or("UNKNOWN_ERR")
            );
            self.record_error(&err_tag);

            if self.consecutive_failures >= self.failure_threshold {
                self.breaker_state = BreakerState::Open;
                self.opened_at_ms = now;
            }
        }

        if self.spans.len() == self.capacity {
            self.spans.pop_front();
        }
        self.spans.push_back(span);
    }

    fn latency_stats(&self) -> (f64, u32, u32, u32) {
        if self.spans.is_empty() {
            return (0.0, 0, 0, 0);
        }
        let mut latencies: Vec<u32> = self.spans.iter().map(|s| s.latency_ms).collect();
        let sum: u64 = latencies.iter().map(|&x| x as u64).sum();
        let mean = (sum as f64) / (latencies.len() as f64);
        latencies.sort_unstable();
        let n = latencies.len();
        let p50 = latencies[(n * 50) / 100];
        let p95 = latencies[((n * 95) / 100).min(n - 1)];
        let p99 = latencies[((n * 99) / 100).min(n - 1)];
        (mean, p50, p95, p99)
    }

    fn top_root_causes(&self) -> Vec<(String, u64)> {
        let mut items: Vec<(String, u64)> = self
            .error_counts
            .iter()
            .map(|(k, v)| (k.clone(), *v))
            .collect();
        items.sort_by(|a, b| b.1.cmp(&a.1));
        items.truncate(5);
        items
    }
}

#[pyclass]
pub struct RustControlPlane {
    inner: Mutex<ControlPlaneEngine>,
}

#[pymethods]
impl RustControlPlane {
    #[new]
    #[pyo3(signature = (
        capacity = 2048,
        max_steps_per_run = 6,
        max_run_micro_usd = 50_000,
        global_budget_micro_usd = 5_000_000,
        failure_threshold = 3,
        recovery_timeout_ms = 5_000
    ))]
    fn new(
        capacity: usize,
        max_steps_per_run: u32,
        max_run_micro_usd: u64,
        global_budget_micro_usd: u64,
        failure_threshold: u32,
        recovery_timeout_ms: u64,
    ) -> Self {
        Self {
            inner: Mutex::new(ControlPlaneEngine::new(
                capacity,
                max_steps_per_run,
                max_run_micro_usd,
                global_budget_micro_usd,
                failure_threshold,
                recovery_timeout_ms,
            )),
        }
    }

    fn estimate_cost(&self, model: &str, tokens_in: u32, tokens_out: u32) -> u64 {
        ControlPlaneEngine::estimate_cost_micro_usd(model, tokens_in, tokens_out)
    }

    fn sanitize(&self, payload: &str, max_chars: usize) -> (String, usize) {
        ControlPlaneEngine::sanitize_payload(payload, max_chars)
    }

    fn preflight(
        &self,
        step: u32,
        run_spent_micro_usd: u64,
        estimated_cost_micro_usd: u64,
    ) -> PyResult<(bool, String)> {
        let mut engine = self
            .inner
            .lock()
            .map_err(|_| PyValueError::new_err("Control plane lock poisoned"))?;
        Ok(engine.preflight_check(step, run_spent_micro_usd, estimated_cost_micro_usd, now_ms()))
    }

    #[pyo3(signature = (trace_id, step, model, tokens_in, tokens_out, latency_ms, status, error_code=None))]
    fn record_span(
        &self,
        trace_id: String,
        step: u32,
        model: String,
        tokens_in: u32,
        tokens_out: u32,
        latency_ms: u32,
        status: String,
        error_code: Option<String>,
    ) -> PyResult<u64> {
        let cost = ControlPlaneEngine::estimate_cost_micro_usd(&model, tokens_in, tokens_out);
        let span = SpanRecord {
            trace_id,
            step,
            model,
            tokens_in,
            tokens_out,
            latency_ms,
            cost_micro_usd: cost,
            status,
            error_code,
        };
        let mut engine = self
            .inner
            .lock()
            .map_err(|_| PyValueError::new_err("Control plane lock poisoned"))?;
        engine.record_span(span, now_ms());
        Ok(cost)
    }

    fn reset_breaker(&self) -> PyResult<()> {
        let mut engine = self
            .inner
            .lock()
            .map_err(|_| PyValueError::new_err("Control plane lock poisoned"))?;
        engine.breaker_state = BreakerState::Closed;
        engine.consecutive_failures = 0;
        Ok(())
    }
    /// Audits an agent configuration JSON/YAML snippet for operational drift & security risks
    fn audit_config_drift<'py>(
        &self,
        py: Python<'py>,
        max_recursion_depth: u32,
        timeout_seconds: u32,
        egress_hosts: Vec<String>,
        has_fallback_model: bool,
    ) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
        let mut findings: Vec<String> = Vec::new();
        let mut risk_score: u32 = 0;

        if max_recursion_depth > self.inner.lock().map_err(|_| PyValueError::new_err("lock"))?.max_steps_per_run {
            findings.push(format!(
                "DRIFT_HIGH: Configured recursion depth ({}) exceeds control-plane ceiling",
                max_recursion_depth
            ));
            risk_score += 40;
        }
        if timeout_seconds > 30 || timeout_seconds == 0 {
            findings.push(format!(
                "DRIFT_MEDIUM: Upstream timeout ({}s) risks serverless/gateway worker starvation (recommended <= 30s)",
                timeout_seconds
            ));
            risk_score += 25;
        }
        if !has_fallback_model {
            findings.push("RESILIENCE_WARN: No secondary fallback model configured for HTTP 429 recovery".to_string());
            risk_score += 20;
        }
        for host in &egress_hosts {
            if host.starts_with("http://") {
                findings.push(format!("SECURITY_HIGH: Unencrypted HTTP egress detected ({})", host));
                risk_score += 35;
            }
        }

        let status = if risk_score >= 40 {
            "BLOCK_DEPLOY"
        } else if risk_score > 0 {
            "WARN_REVIEW"
        } else {
            "PASS_READY"
        };

        let dict = pyo3::types::PyDict::new(py);
        dict.set_item("deployment_gate", status)?;
        dict.set_item("risk_score", risk_score.min(100))?;
        dict.set_item("findings", findings)?;
        Ok(dict)
    }

    fn snapshot<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, pyo3::types::PyDict>> {
        let engine = self
            .inner
            .lock()
            .map_err(|_| PyValueError::new_err("Control plane lock poisoned"))?;
        let (mean, p50, p95, p99) = engine.latency_stats();
        let error_rate_pct = if engine.total_spans_recorded == 0 {
            0.0
        } else {
            (engine.total_error_spans as f64 / engine.total_spans_recorded as f64) * 100.0
        };
        let cost_per_1k_spans_micro_usd = if engine.total_spans_recorded == 0 {
            0
        } else {
            (engine.total_spent_micro_usd.saturating_mul(1000)) / engine.total_spans_recorded
        };

        let dict = pyo3::types::PyDict::new(py);
        dict.set_item("breaker_state", engine.breaker_state.as_str())?;
        dict.set_item("consecutive_failures", engine.consecutive_failures)?;
        dict.set_item("total_spans_recorded", engine.total_spans_recorded)?;
        dict.set_item("buffered_spans", engine.spans.len())?;
        dict.set_item("ring_capacity", engine.capacity)?;
        dict.set_item("error_rate_pct", (error_rate_pct * 100.0).round() / 100.0)?;
        dict.set_item("total_spent_micro_usd", engine.total_spent_micro_usd)?;
        dict.set_item("total_saved_micro_usd", engine.total_saved_micro_usd)?;
        dict.set_item("cost_per_1k_spans_micro_usd", cost_per_1k_spans_micro_usd)?;
        dict.set_item("blocked_loops", engine.blocked_loops)?;
        dict.set_item("mean_latency_ms", (mean * 100.0).round() / 100.0)?;
        dict.set_item("p50_latency_ms", p50)?;
        dict.set_item("p95_latency_ms", p95)?;
        dict.set_item("p99_latency_ms", p99)?;
        dict.set_item("top_root_causes", engine.top_root_causes())?;
        Ok(dict)
    }
}

#[pymodule]
fn agentops_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<RustControlPlane>()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_circuit_breaker_trips_and_recovers() {
        let mut engine = ControlPlaneEngine::new(32, 5, 10_000, 100_000, 2, 500);
        assert_eq!(engine.breaker_state, BreakerState::Closed);

        for i in 1..=2 {
            engine.record_span(
                SpanRecord {
                    trace_id: "t1".into(),
                    step: i,
                    model: "gpt-4o".into(),
                    tokens_in: 100,
                    tokens_out: 20,
                    latency_ms: 120,
                    cost_micro_usd: 450,
                    status: "ERROR".into(),
                    error_code: Some("HTTP_429".into()),
                },
                1_000,
            );
        }

        assert_eq!(engine.breaker_state, BreakerState::Open);
        let (allowed, reason) = engine.preflight_check(1, 0, 450, 1_200);
        assert!(!allowed);
        assert!(reason.contains("OPEN"));

        let (allowed_after, _) = engine.preflight_check(1, 0, 450, 1_600);
        assert!(allowed_after);
        assert_eq!(engine.breaker_state, BreakerState::HalfOpen);
    }

    #[test]
    fn test_sanitize_redacts_secrets_and_truncates() {
        let raw = "auth=Bearer eyJhbGciOiJIUzI1NiJ9 key=sk-proj-1234567890abcdef payload=hello";
        let (clean, count) = ControlPlaneEngine::sanitize_payload(raw, 45);
        assert_eq!(count, 2);
        assert!(clean.contains("[REDACTED]"));
        assert!(!clean.contains("sk-proj"));
        assert!(clean.ends_with("...[TRUNCATED]"));
    }

    #[test]
    fn test_bounded_ring_buffer_eviction() {
        let mut engine = ControlPlaneEngine::new(16, 10, 100_000, 1_000_000, 5, 1000);
        for i in 0..50 {
            engine.record_span(
                SpanRecord {
                    trace_id: format!("t-{i}"),
                    step: 1,
                    model: "gpt-4o-mini".into(),
                    tokens_in: 50,
                    tokens_out: 50,
                    latency_ms: 10 + i,
                    cost_micro_usd: 37,
                    status: "OK".into(),
                    error_code: None,
                },
                2_000 + i as u64,
            );
        }
        assert_eq!(engine.spans.len(), 16);
        assert_eq!(engine.total_spans_recorded, 50);
    }
}