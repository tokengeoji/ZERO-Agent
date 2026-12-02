FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-kor tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.13.9
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev \
    && groupadd --gid 10001 zero && useradd --uid 10001 --gid zero --create-home zero \
    && mkdir -p /app/data && chown -R zero:zero /app/data
USER zero
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/app/data
EXPOSE 8001
CMD ["zero-mcp", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8001"]
