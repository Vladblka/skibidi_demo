# ml_service — HTTP-фасад ML-пайплайна

Сервис реализует контракт Django-бэкенда (`backend/apps/ml_gateway/client.py`) и
использует ядро `news_pipeline`.

## Эндпоинты

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/health` | статус, модели, режим, RAG-индекс |
| POST | `/classify` | сырая новость → topics/industries/regions/event_type/importance |
| POST | `/select` | 10 тем клиента × косинус по events → кандидаты (без LLM-анализа) |
| POST | `/analyze` | один event (обратная совместимость) |
| POST | `/analyze_batch` | пачка кандидатов: батчевый реранкер → анализ → отсечка |
| POST | `/ask` | чат по инсайту: клиент + карточка + RAG аналитики |
| POST | `/analytics/rebuild` | пересобрать RAG-индекс (эмбеддинги по текстовому слою) |

## Как это стыкуется

```
backend ── /select ─────────────►  темы клиента → косинус по events.embedding_search
        ── /analyze_batch ──────►  реранкер (пачки по 4, порог 5/11)
                                    → анализ только прошедших
                                    → риски/возможности + «позиция банка» из RAG
        ◄── items[] + rejected[] ──
        ── /ask ─────────────────►  контекст клиента + карточка + история + RAG
        ◄── answer + sources ─────
```

Маппинг ответа анализа:

| Поле контракта | Откуда берётся |
|---|---|
| `relevance.score` | балл реранкера / 11 |
| `relevance.reasons` | сработавшие критерии c1–c5 + балл |
| `what_happened` | `event.summary` (факт из новости) |
| `why_for_this_company` | `ai_opinion.summary` |
| `risks` / `opportunities` | факторы `risk` / `growth`; гарантированно непустые |
| `possible_actions` | `ai_opinion.actions` |
| `confidence` | high/medium/low → 0.85/0.6/0.35, ×0.6 без подтверждённых цитат |
| `bank_view` | верхний фрагмент RAG аналитики (документ + страница) |
| `sources` | новость + подтверждённые цитаты + фрагменты аналитики |
| `llm_usage` | модель, токены, `cost_rub` из `usage.cost` шлюза |

## Конфиг

`ml_service/config.yaml` — надстройка над базовым `news_pipeline/config.yaml`:

* `embed.prefix: "search_document: "`, `query_prefix: "search_query: "` — совместимость
  с векторами events, которые считает embedder-сервис;
* `retrieval.min_similarity: 0.15` — «пол» полноты для косинуса; решение за реранкером;
* `reranker.batch_size: 4`, `min_score: 5`, `freshness_days: 14`;
* `analysis.require_risk_and_opportunity: true`, `strict_retry: true`;
* задачи `reranker/topics/analysis/ask/digest` и разрешённые модели.

`LLMClient` создаётся с настройками именно сервиса (`ML_CONFIG`), поэтому набор задач
не зависит от базового конфига.

## RAG по аналитике банка

`app/analytics.py`:

1. `pypdf` читает текстовый слой каждой страницы; страницы без текста пропускаются;
2. чистка вёрстки: футеры-дисклеймеры, точные дубли, слишком короткие фрагменты
   и обрывки таблиц/графиков;
3. чанки ~900 символов, эмбеддинги rubert-mini-frida;
4. кэш `index.json` + `vectors.npy` в `/models/analytics`.

OCR нет. Если у PDF нет текстового слоя, индекс пуст (`analytics.status="empty"`,
`chunks=0`) — это валидное состояние: карточка и чат работают без «позиции банка».
Текущий корпус — 9 PDF / 64 страницы без текстового слоя, поэтому фрагментов 0.
Сборка по готовому слою — секунды, повторная из кэша — ≈ 4 секунды.
Порог фрагмента — `ML_ANALYTICS_MIN_SIMILARITY=0.30`.

## Запуск

```bash
# Docker (как в compose)
docker compose up -d ml

# локально
..\.venv\Scripts\python -m uvicorn ml_service.app.main:app --port 8001
..\.venv\Scripts\python -m ml_service.serve_stdlib --port 8011   # dev-фолбэк без FastAPI
..\.venv\Scripts\python -m ml_service.scripts.smoke_http          # живой LLM
$env:ML_MOCK="1"; ..\.venv\Scripts\python -m ml_service.scripts.smoke_http
..\.venv\Scripts\python -m ml_service.scripts.build_analytics_index --force
```

Переменные: `ML_CONFIG`, `ML_DATABASE_URL`, `ML_MIN_SIMILARITY`, `ML_PER_TOPIC_K`,
`ML_MAX_HITS`, `ML_ANALYZE_LOW_RELEVANCE`, `ML_MOCK`, `ML_SERVICE_TOKEN`, `DEEPSEEK_API_KEY`,
`ML_ANALYTICS_DIR`, `ML_ANALYTICS_INDEX`, `ML_ANALYTICS_MIN_SIMILARITY`,
`ML_ANALYTICS_ENABLED`.

## Ограничения

* `/classify` и анализ — промптовые, без дообучения.
* Кэш тем живёт в памяти процесса; после рестарта темы генерируются заново.
* RAG не восстанавливает текст из картинок: у PDF без текстового слоя фрагментов нет.
* При недоступной LLM `/analyze_batch` возвращает пустой список прошедших статей,
  а не мусорные карточки.
