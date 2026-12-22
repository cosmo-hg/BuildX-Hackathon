FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
ENV UV_PYTHON_PREFERENCE=only-system
RUN uv sync --locked --no-dev --no-install-project
COPY siteproof siteproof
RUN uv sync --locked --no-dev --no-editable \
 && .venv/bin/siteproof build /app/data/shop.duckdb \
 && useradd --create-home app && mkdir -p /run/siteproof && chown app /run/siteproof
ENV PATH=/app/.venv/bin:$PATH SITEPROOF_DB=/app/data/shop.duckdb
USER app
EXPOSE 8080
CMD ["siteproof", "serve", "--host", "0.0.0.0", "--port", "8080"]
