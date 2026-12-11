FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim AS build
# gcc builds psutil, which kserve pins to a version without arm64 Linux wheels.
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra serve

FROM python:3.12-slim-bookworm
RUN useradd --uid 1000 --create-home app
WORKDIR /app
COPY --from=build /app /app
COPY tinyllm ./tinyllm
COPY serve/predictor.py ./
COPY artifacts/model /mnt/models
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER 1000
ENTRYPOINT ["python", "predictor.py", "--model_name", "tinyllm"]
