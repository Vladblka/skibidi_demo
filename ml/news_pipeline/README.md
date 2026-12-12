# Новостная аналитика для бизнес-решений: темы → эмбеддинги → поиск → реранкер → анализ → валидация

Пайплайн поверх готового хранилища новостей: из трёх CSV клиента строится профиль, LLM генерирует
**10 смежных тем под конкретного клиента**, темы кодируются эмбеддингами, по косинусу выбираются новости
(у каждой новости вектор уже есть в БД), дальше работают реранкер, LLM-анализ и валидация.
Вход — CSV клиента + БД новостей, выход — `output/result.json` по схеме `schemas/result.schema.json`.

## Что где лежит

| Файл | Назначение |
|---|---|
| `config.yaml`, `config.mock.yaml`, `config.py` | параметры: модели, эмбеддер, пороги поиска, веса, лимиты, таймауты |
| `user_tables.py` | три CSV → `UserProfile` (компания, филиалы, агрегаты платежей), текст для LLM |
| `company_profile.py` | `CompanyProfile`, `build_summary`, версии, кэш тем, генерация 10 тем |
| `embedder.py` | `SentenceTransformerEmbedder` (rubert-mini-frida) и `StubEmbedder` (офлайн) |
| `news_store.py` | БД новостей, инвариант векторов, `InMemoryNewsRepository`, скелет pgvector |
| `retrieval.py` | косинусный поиск по темам, слияние по `id` |
| `reranker.py` | 5 критериев, c4 кодом, кэш, фолбэк на порядок косинуса |
| `analyzer.py` | 1 статья = 1 вызов, `Semaphore`, повторы |
| `validator.py` | формат, цитаты, согласованность, URL, политика показа |
| `pipeline.py` | оркестрация и сборка контракта |
| `llm_client.py` | `AsyncOpenAI`, `call_llm`, ретраи, фолбэк моделей, JSON-режим |
| `schemas.py`, `schemas/result.schema.json` | pydantic-модели и JSON Schema для backend/frontend |
| `mock_llm.py` | детерминированный LLM для офлайн-режима |
| `demo.py`, `benchmark_models.py` | демо с трассировкой этапов и бенчмарк моделей |
| `data/` | примеры входа: `user/*.csv`, `news_db.json` (точки stub-эмбеддера), `news_db_live.json` (боевая модель), `eval_labels.json` |
| `scripts/precompute_news_embeddings.py` | разовый пересчёт векторов новостей боевой моделью |
| `scripts/build_fixtures.py` | dev-утилита: пересобрать `data/news_db.json` с векторами `StubEmbedder` |
| `scripts/calibrate_threshold.py` | dev-утилита: матрица косинусов «тема × новость» на боевой модели |

Модуль профиля назван `company_profile.py`, а не `profile.py`, потому что `profile` есть в стандартной
библиотеке: одноимённый файл перекрывал его и ломал импорт `transformers`/`torch`.

## Установка

Готовое окружение лежит в корне проекта: `.venv/`. Активировать и запускать:

```
.venv\Scripts\activate          # Windows; Linux/macOS: source .venv/bin/activate
python demo.py --mock
```

Создать заново (из корня проекта):

```
python -m venv .venv
.venv\Scripts\python -m pip install -r news_pipeline/requirements.txt
```

`news_pipeline/requirements.lock.txt` — точные версии, на которых проект проверялся
(Python 3.12, torch 2.14.1+cpu, transformers 5.20.2, sentence-transformers 6.2.0, numpy 2.5.1).

* Ключ читается только из окружения (`DEEPSEEK_API_KEY`), `.env` в `.gitignore`, в логи не попадает.
* Путь к `.env`: `ENV_PATH`, иначе `./.env` — рядом с пакетом или в корне проекта.
  Другой конфиг: `CONFIG_PATH` или `--config`.
* Модель эмбеддингов `sergeyzh/rubert-mini-frida` (~129 МБ) берётся из `models/`; если её там нет,
  скачается при первом обращении.

## Входные данные

### Три CSV клиента (`data/user/`)

```
company.csv    SYNTHETIC_U;ORG_TYPE;OKFS_NAME;...;REVENUE_COMPANY;GROUP_ID;CITY;REGION
branches.csv   SYNTHETIC_F;CITY_NAME;RC_NAME;SYNTHETIC_U       (1:N; кавычки удвоены: "Мск ""Юг""")
payments.csv   BENEFICIARY;PAYER;PAY_AMT;PAY_CNT               (PAYER — наш клиент)
```

Разбор через `csv` (BOM, кавычки, переводы строк внутри значений), ошибки с файлом, строкой и полем.
Платежи сворачиваются в агрегаты: роль (поставщик/клиент), доля оборота, число платежей.
Идентификаторы клиента и контрагентов в промпты не передаются.

### БД новостей (`data/news_db.json`)

```json
{"articles": [{
  "id": 1650, "source_id": 12,
  "title": "Правительство ввело пошлины на ввоз ноутбуков и серверов",
  "body": "...",
  "published_at": "2026-10-21T09:00:00+03:00",
  "status": "processed",
  "raw_meta": {"guid": "...", "tags": ["Экономика"], "author": "", "fetched_at": "...", "source_name": "Интерфакс — лента"},
  "embedding": [0.012, -0.3, ...]
}]}
```

**Вектор есть всегда.** Пайплайн новости не кодирует: он проверяет, что у всех новостей есть `embedding`
и что его длина равна размерности модели. Иначе — `NewsEmbeddingError` с подсказкой пересчитать:

```
python scripts/precompute_news_embeddings.py --out data/news_db_live.json
```

Перед поиском отбрасываются новости со `status != processed` и старше `retrieval.recency_days`.

## Как работает поиск

1. LLM генерирует **10 тем** под клиента (ОКВЭД, регион и филиалы, размер, платёжный профиль, импорт).
   Темы кэшируются по отпечатку профиля: изменился профиль — темы перегенерируются и версия растёт.
2. 10 тем кодируются одним батчем; матрица векторов новостей загружается один раз.
3. Для каждой темы считается косинус со всей матрицей новостей (`matrix @ topic_vec`), берутся top
   `retrieval.per_topic_k` выше `retrieval.min_similarity`.
4. Слияние по `id`: `score = Σ косинусов`, `matched_topics` — какие темы совпали, ограничение
   `retrieval.max_candidates`.
5. Кандидаты уходят в реранкер; в итоговый JSON добавляется блок `retrieval {matched_to, best_topic, top_cosine}`.

Других методов поиска нет: ни ключевых слов, ни BM25, ни регулярных выражений.
Косинус считается по нормированным векторам, то есть как скалярное произведение.

### Калибровка порога

`min_similarity` зависит от модели. В логе после каждого поиска есть `cosine min/med/max` и сколько пар
отсеклось. Фактические числа с `rubert-mini-frida` на примерах: релевантные пары **0.41–0.80**,
нерелевантные (спорт) **≤ 0.34**. В `config.yaml` стоит **0.35**; в `config.mock.yaml` — `0.22`,
потому что у `StubEmbedder` шкала ниже. После смены модели порог нужно откалибровать заново.

## Запуск

Пакет лежит в каталоге `news_pipeline/`. Команды ниже выполняются **из корня проекта**; если вы внутри
каталога пакета, уберите префикс `news_pipeline/`.

```
python news_pipeline/demo.py --mock            # офлайн: StubEmbedder + мок-LLM, без сети и ключа
python news_pipeline/demo.py --live            # реальные модели и API
python news_pipeline/demo.py --mock --trace    # + сохранить каждый этап в output/trace/
python news_pipeline/benchmark_models.py --mock   # проверка скрипта бенчмарка
python news_pipeline/benchmark_models.py --live   # качество/задержка/токены по всем моделям
```

`demo.py` печатает вход, цепочку этапов, таблицу по статьям и `meta`, пишет `news_pipeline/output/result.json`
и схему. `--live` берёт векторы из `data/news_db_live.json` (боевая модель, 312), `--mock` —
из `data/news_db.json` (stub, 256). Пути в `data/`, `output/`, `schemas/` считаются от каталога пакета,
поэтому запускать можно из любого места.

### Как посмотреть, что происходит внутри

`--trace` сохраняет этапы отдельными JSON в `output/trace/`:

| Файл | Что внутри |
|---|---|
| `00_input.json` | распарсенные компания, филиалы, платежи; состав БД и первые числа вектора |
| `01_profile.json` | профиль и текст, который уйдёт в LLM |
| `02_topics.json` | 10 сгенерированных тем + трассировка вызова |
| `03_retrieval.json` | найденные новости: score, `matched_to` с косинусами, статистика отсева |
| `04_rerank.json` | критерии c1–c5, балл, прошла/нет, причина отбраковки |
| `05_analysis.json` | сырой ответ модели по каждой статье |
| `06_validation.json` | формат, доля подтверждённых цитат, `needs_review`, причины скрытия |
| `07_recommendation.json` | итоговый контракт для backend/frontend |

## Подключение из другого сервиса

Пайплайн не привязан к CLI: на вход подаются `UserProfile` и `NewsRepository`, на выходе — pydantic-модель.

```python
from news_pipeline.config import load_config
from news_pipeline.embedder import build_embedder
from news_pipeline.news_store import InMemoryNewsRepository
from news_pipeline.pipeline import Pipeline
from news_pipeline.user_tables import load_user

settings = load_config("news_pipeline/config.yaml")
embedder = build_embedder(settings.embed)
repo = InMemoryNewsRepository.from_json("news_pipeline/data/news_db_live.json", embedder.dim)
user = load_user("news_pipeline/data/user", settings)

result = await Pipeline(settings, embedder=embedder).run(user, repo)   # PipelineResult
payload = result.model_dump(mode="json")                                # готово для JSON-ответа
```

Пакет `news_pipeline/__init__.py` добавляет свой каталог в `sys.path`, поэтому «плоские» импорты внутри
(`from config import ...`) работают и при запуске скриптом, и при импорте извне. Если удобнее запускать
как модуль: `python -m news_pipeline.demo --mock`.

`Pipeline` сам берёт клиент LLM из `llm_client.get_client()`; для офлайна/тестов его можно подменить
вторым аргументом `call`. Вместо `InMemoryNewsRepository` подключите свою реализацию `NewsRepository`
(например, `PgVectorNewsRepository`, скелет с SQL — в `news_store.py`).

## Модели LLM

Провайдер — DeepSeek, модель `deepseek-flash` для всех задач; запасной модели нет.
Рассуждения разрешены только задаче `analysis` (`reasoning_effort: high`), для остальных
задач `thinking` явно выключен.

Разрешённые модели перечислены в `config.yaml → allowed_models` (проверяется при загрузке конфига).
Смена модели — правка `allowed_models`, `models` и `tasks`, после этого стоит прогнать
`benchmark_models.py --live`.

Включение/отключение рассуждений — `models.<имя>.extra_body` / `no_reasoning_extra_body`.
Если провайдер параметр не принимает, клиент запоминает это и повторяет запрос без него; если
игнорирует — видно по `reasoning_tokens` и предупреждению в логе. Если рассуждения съели весь
`max_tokens`, клиент помечает ответ `empty_content_reasoning` и при повторе растит лимит от
фактического расхода.

## Эмбеддер

`sergeyzh/rubert-mini-frida`: 32,3 млн параметров, ~129 МБ, обучена на русских новостях (gazeta, lenta-ru,
fineweb) и дообучена на семантическую близость. Размерность берётся из модели (`embed.dim: null`), векторы
L2-нормированы.

Следующая ступень по качеству — `ai-forever/ru-en-RoSBERTa` (сильнее, но ~1,4 ГБ): поменять `embed.model`,
откалибровать `min_similarity` и пересчитать векторы новостей.

## Конфиг (основное)

```yaml
profile: {topics_count: 10, topics_max_tokens: 900}
embed:   {backend: sentence-transformers, model: sergeyzh/rubert-mini-frida, dim: null, normalize: true,
          device: cpu, cache_dir: models/, batch_size: 32, max_chars: 2000}
retrieval: {per_topic_k: 8, min_similarity: 0.35, max_candidates: 40, recency_days: 30,
            status_filter: processed, concurrency: 10}
payments: {top_n: 5, min_payments: 1, share_round: 2}
reranker: {weights: {c1: 3, c2: 2, c3: 2, c4: 1, c5: 3}, min_score: 4, top_n: 10, freshness_days: 14}
```

## Допущения

* Единицы `REVENUE_COMPANY` в выгрузке не указаны; `profile.revenue_unit` по умолчанию «тыс. руб.».
* Даты без часового пояса трактуются как UTC+3 (`naive_datetime_utc_offset_hours`).
* Векторы в `data/news_db.json` посчитаны `StubEmbedder` (dim 256) — это офлайн-пример; для боевого
  запуска пересчитайте `data/news_db_live.json` своей моделью.
* `PgVectorNewsRepository` — скелет со SQL в docstring; для продакшена реализуйте его в backend.
* Назначения моделей предварительные: окончательный выбор — по `benchmark_models.py --live`.
