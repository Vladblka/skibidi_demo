FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    PARSER_SOURCES=/app/config/sources.toml \
    PARSER_STATE_PATH=/state/state.db

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir \
        --index-url https://mirrors.aliyun.com/pypi/simple/ \
        --trusted-host mirrors.aliyun.com \
        -r requirements.lock

COPY src ./src
COPY config ./config

RUN mkdir -p /state \
    && useradd --create-home --uid 10001 app \
    && chown -R app:app /app /state

USER app

CMD ["python", "-m", "alfa_parser", "--loop"]
