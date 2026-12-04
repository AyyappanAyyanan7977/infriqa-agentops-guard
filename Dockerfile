FROM python:3.12-slim AS builder
RUN apt-get update && apt-get install -y --no-install-recommends curl build-essential && rm -rf /var/lib/apt/lists/*
RUN curl https://sh.rustup.rs -sSf | sh -s -- -y
ENV PATH="/root/.cargo/bin:${PATH}"
WORKDIR /build
COPY pyproject.toml Cargo.toml ./
COPY src ./src
RUN pip install --no-cache-dir maturin && maturin build --release --out /wheels

FROM python:3.12-slim
WORKDIR /app
COPY --from=builder /wheels/*.whl /wheels/
COPY app ./app
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]