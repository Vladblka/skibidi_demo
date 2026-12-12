FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DEFAULT_TIMEOUT=300 \
    PIP_RETRIES=10 \
    HF_HOME=/models/hf

# Модель эмбеддингов, которую кладём в образ. Должна совпадать с embed.model
# в ml/ml_service/config.yaml, иначе сервис полезет в сеть за другой моделью при старте.
ARG ML_EMBED_MODEL=sergeyzh/rubert-mini-frida

WORKDIR /app

# libgomp нужен torch, curl — healthcheck. OCR не нужен: RAG читает текстовый слой PDF через pypdf.
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# контекст сборки — корень проекта (compose: build.context: ..), поэтому пути от него
COPY ml/ml_service/requirements.txt /app/ml_service/requirements.txt

# CPU-колесо torch вместо CUDA-сборки с PyPI (~180 МБ против ~900 МБ).
# Ставим отдельным шагом: в requirements.txt версия без суффикса +cpu, и pip иначе
# возьмёт сборку с PyPI. Зависит от железа: этот образ всегда работает на CPU.
RUN pip install --no-cache-dir \
        --index-url https://download.pytorch.org/whl/cpu \
        --extra-index-url https://mirrors.aliyun.com/pypi/simple/ \
        --trusted-host mirrors.aliyun.com \
        "torch==2.14.1+cpu"

# CPU-колесо удовлетворяет требованию torch==2.14.1 из requirements.txt, поэтому здесь
# оно уже не перекачивается.
RUN pip install --no-cache-dir \
        --index-url https://mirrors.aliyun.com/pypi/simple/ \
        --trusted-host mirrors.aliyun.com \
        --extra-index-url https://download.pytorch.org/whl/cpu \
        -r /app/ml_service/requirements.txt

# Модель эмбеддингов заранее: embed.cache_dir в config.yaml задан как "models/" относительно
# пакета news_pipeline, то есть /app/news_pipeline/models. Без этого шага контейнер качал бы
# веса при каждом старте, а без сети не поднялся бы вовсе.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('${ML_EMBED_MODEL}', cache_folder='/app/news_pipeline/models', device='cpu')"

# пакет пайплайна и сам сервис (COPY поверх уже скачанной модели не затирает её)
COPY ml/news_pipeline /app/news_pipeline
COPY ml/ml_service /app/ml_service
# PDF аналитики Альфа-Банка — источник для RAG (индекс строится при старте и кэшируется в /models)
COPY data/analytics /app/analytics

ENV PYTHONPATH=/app \
    ML_CONFIG=/app/ml_service/config.yaml \
    ML_LOG_LEVEL=INFO

EXPOSE 8001

HEALTHCHECK --interval=15s --timeout=5s --start-period=180s --retries=10 \
    CMD curl -fsS http://127.0.0.1:8001/health || exit 1

CMD ["uvicorn", "ml_service.app.main:app", "--host", "0.0.0.0", "--port", "8001"]
