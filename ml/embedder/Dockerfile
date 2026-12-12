FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10

# Модель задаётся при сборке: compose пробрасывает сюда EMBEDDER_MODEL/EMBEDDER_DIM
# из .env, чтобы образ и переменные запуска не разъезжались.
ARG EMBEDDER_MODEL=sergeyzh/rubert-mini-frida
ARG EMBEDDER_DIM=312

WORKDIR /app

COPY requirements.lock .
RUN pip install --no-cache-dir \
        --index-url https://mirrors.aliyun.com/pypi/simple/ \
        --trusted-host mirrors.aliyun.com \
        --extra-index-url https://download.pytorch.org/whl/cpu \
        -r requirements.lock

# Скачиваем модель на этапе сборки, чтобы контейнер не зависел от сети при старте.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('${EMBEDDER_MODEL}', device='cpu')"

COPY app ./app

# Значения по умолчанию для запуска: без них приложение возьмёт модель из кода
# (может не совпасть с той, что скачана при сборке).
ENV EMBEDDER_MODEL=${EMBEDDER_MODEL} \
    EMBEDDER_DIM=${EMBEDDER_DIM}

EXPOSE 8002

HEALTHCHECK --interval=15s --timeout=5s --start-period=90s --retries=6 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8002/health', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002"]
