# Build with the repository root as the context.
FROM python:3.13-slim
WORKDIR /app

RUN pip install --no-cache-dir uv
COPY requirements.lock ./
RUN uv pip install --system --no-cache --require-hashes -r requirements.lock

COPY pyproject.toml ./
COPY backend/ ./backend/
COPY agent/ ./agent/
COPY wsgi.py task_runner.py gunicorn.conf.py ./
RUN uv pip install --system --no-cache --no-deps . && uv pip check --system

CMD ["gunicorn", "--bind", "0.0.0.0:5001", "wsgi:app"]
