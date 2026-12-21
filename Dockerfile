FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY siteproof siteproof
RUN uv sync --locked --no-dev --no-editable && useradd --create-home app && mkdir data && chown app data
USER app
EXPOSE 8080
CMD [".venv/bin/siteproof", "serve", "--host", "0.0.0.0", "--port", "8080"]
