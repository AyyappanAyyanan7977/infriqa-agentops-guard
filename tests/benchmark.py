import time
from collections import deque
from agentops_core import RustControlPlane

N = 20_000
SAMPLE_PAYLOAD = "Authorization: Bearer tok_9876543210abcdef | api_key=sk-prod-11223344556677889900 " * 4


def py_sanitize_and_record(buf: deque, payload: str, lat: int) -> None:
    parts = [
        "[REDACTED]" if (w.startswith("sk-") or w.startswith("Bearer")) else w
        for w in payload.split()
    ]
    _ = " ".join(parts)[:256]
    if len(buf) == 2048:
        buf.popleft()
    buf.append(lat)
    sorted_vals = sorted(buf)
    _ = sorted_vals[int(len(sorted_vals) * 0.95)]


def main() -> None:
    py_buf = deque(maxlen=2048)
    t0 = time.perf_counter()
    for i in range(N):
        py_sanitize_and_record(py_buf, SAMPLE_PAYLOAD, 10 + (i % 90))
    py_ms = (time.perf_counter() - t0) * 1000

    cp = RustControlPlane(capacity=2048)
    t1 = time.perf_counter()
    for i in range(N):
        cp.sanitize(SAMPLE_PAYLOAD, 256)
        cp.record_span("bench", 1, "gpt-4o-mini", 120, 60, 10 + (i % 90), "OK", None)
    _ = cp.snapshot()
    rust_ms = (time.perf_counter() - t1) * 1000

    speedup = py_ms / max(rust_ms, 0.001)
    print(f"Events Processed : {N}")
    print(f"Pure Python Time : {py_ms:.2f} ms")
    print(f"Rust PyO3 Time   : {rust_ms:.2f} ms")
    print(f"Speedup          : {speedup:.2f}x faster")


if __name__ == "__main__":
    main()