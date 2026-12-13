# Модель данных

## Схема

```
Company 1──* DemoUser 1──* Insight *──1 Event *──1 RawItem *──1 Source
   │                          │              │
   │                          ├──* InsightSource
   │                          ├──* ToolCallLog
   │                          └──* LLMUsageLog
Event *──* RawItem   (все источники события после дедупа)
Event *──* Company   (M2M сохранён, но больше не заполняется)
```

## Таблицы

### `companies`

Профиль компании, который пользователь заполняет при регистрации. Предзаготовленной
выгрузки клиентов банка больше нет; справочники значений — `apps/clients/reference.py`.

Форма регистрации собирает только `name`, `industry`, `org_type`, `region`, `city` и
`revenue_company`. Остальные поля необязательные: при регистрации остаются дефолтными,
заполняются `seed_demo` и доступны через админку/`client_context`.

| Поле | Тип | Правила |
|---|---|---|
| `name` | CharField(200) | 2–200 символов, обязательное |
| `industry` | CharField(64) | значение из `INDUSTRIES` |
| `industry_code` | CharField(12) | ОКВЭД, 2–12 символов, может быть пустым |
| `org_type` | CharField(128) | значение из `ORG_TYPES` (ООО/АО/ПАО/ИП/ГУП-МУП/НКО/другое) |
| `region` | CharField(128) | значение из `REGIONS` (85 субъектов РФ) |
| `city` | CharField(128) | свободный текст, может быть пустым |
| `revenue_company` | Decimal(20,2) | ≥ 0, ≤ 1e15, может быть `NULL` |
| `workers_band` | CharField(32) | `WORKERS_BANDS` или пусто |
| `age_band` | CharField(32) | `AGE_BANDS` или пусто |
| `products` | JSONField(list) | подмножество `PRODUCTS` (`rko`, `guarantees`, `loans`, `leasing`, `deposits`, `payroll`, `factoring`) |
| `fts_flag` | Boolean | ВЭД |
| `fts_country` | CharField(64) | значение из `COUNTRIES` или свободный текст 2–64; заполняется при `fts_flag=true` |
| `cl_type` | CharField(64) | `active` / `potential` (по умолчанию `potential`) |
| `created_at` | DateTime | |

Удалены: `synthetic_u`, `group_id`, `okfs_name`, `eco_mark_label`, `company_age_graduation`,
`workers_fns_graduation`, `workers_spark_graduation`, `negative_mark`, все `product_*`,
`mainokved_code`, `mainokved_name`, а также таблицы `persons`, `person_company`, `payments`,
`client_features`.

### `demo_users`

Пользователь-ЛПР: `username`, `role` (`owner/ceo/cfo/treasurer/accountant/c_level`),
`company_id`. Создаётся самостоятельной регистрацией (`POST /api/auth/register`) в одной
транзакции с `Company` или служебным `seed_demo`. `auth_tokens` — Bearer-токены.

### `raw_items`

Сырая новость от парсера: `source_id`, `url`, `title`, `body`, `published_at`,
`content_hash` (уникальный, защита от дублей), `raw_meta`, `status`
(`new/processing/processed/duplicate/rejected`), `error`.

### `events`

Событие после дедупа и классификации: `primary_raw_item_id`, `title`, `summary`,
`topics[]`, `industries[]`, `regions[]`, `event_type`, `importance`,
`embedding_dedup vector(312)`, `embedding_search vector(312)`, `embedding_model`,
`embedded_at`. M2M `raw_items` (все источники), `companies`.

M2M `companies` оставлен ради совместимости, но воркер его не заполняет: справочника
компаний банка больше нет, а профили создаются регистрацией.

### `insights`

Персональная карточка: `user_id`, `company_id`, `event_id`, `status`
(`pending/ready/failed/deferred/dismissed`), `relevance_score` (0..1), `relevance_reasons[]`,
`analysis_key` (хеш профиля/окна/порогов для B3-retry), `event_data`, `bank_view`,
`ai_interpretation`, `feedback` (`1` — понравился, `-1` — «не интересует»,
`null` — без оценки). Уникально по `(user, event)`.
`deferred` — статья была, но текущий отбор её не подтвердил (не показывается).
`dismissed` — пользователь нажал «Не интересует»: карточка убрана из ленты и не
возвращается пересчётом.

`ai_interpretation`:
```json
{"what_happened": "...", "why_for_this_company": "...",
 "risks": ["..."], "opportunities": ["..."],
 "possible_actions": ["..."], "confidence": 0.6}
```

`bank_view`:
```json
{"text": "...", "label": "Позиция Альфа-Банка · <документ>, стр. N",
 "sources": ["<документ> (стр. N)"], "quotes": [{"doc": "...", "page": 1, "score": 0.42}]}
```

### `insight_sources`

Источник карточки: `source_type` (`news/analytics`; значение `client_feature` осталось
в choices, но больше не создаётся), `ref_id`, `title`, `url`, `quote`.
Новости — `raw_<id>` / `event id`, аналитика — `doc#pN#cM`.

### `tool_call_logs`

Трассировка: `insight_id`, `user_id`, `step_order`, `tool_name`
(`llm_rerank/analytics_rag/llm_generate/validator/ask`), `step_name`, `ok`,
`duration_ms`, `input_data`, `output_data`. Для чата: `tool_name=ask`,
`input_data.user_msg`, `output_data.answer` — это история диалога.

### `llm_usage_logs`

Расход: `insight_id` (nullable для классификации), `user_id`, `model`, `stage`
(`classify/rerank/rerank_batch/generate_interpretation/ask`), `prompt_tokens`,
`completion_tokens`, `cost_rub`, `created_at`. Используется для дневного бюджета.

## Инварианты

* `insights` уникален по `(user, event)`; пересчёт — `get_or_create` + обновление полей.
* Пересчёт инсайта не удаляет `ask`-записи (история чата) и их расход.
* В ленту попадают только `status='ready'`; всё, что ниже порога — `deferred`.
* `dismissed` ставится по `feedback=-1` («Не интересует») и пересчётом не сбрасывается;
  `feedback` 0/1 возвращает карточку в ленту.
* `Event.embedding_search` обязателен для отбора (`embedding_search IS NOT NULL`).
* `RawItem.content_hash` уникален; повторный приём новости пропускается.
* Регистрация атомарна: `Company` и `DemoUser` создаются в одной транзакции; при ошибке
  валидации/сохранения не остаётся компании без пользователя.
* `Company.products` — только значения из `PRODUCTS`, без дублей (валидация в модели).
* `Company.fts_country` у демо-компаний заполнен при `fts_flag=true`; API регистрации эти
  поля больше не принимает, поэтому у новых компаний значения остаются дефолтными.

## Миграции

`apps/clients/migrations/0002_*.py` — деструктивная: удаляет `persons`, `person_company`,
`payments`, `client_features` и старые поля `companies`, добавляет профиль из формы.
Порядок операций внутри миграции поправлен вручную: Django 5.2 ставит
`AlterUniqueTogether` после `RemoveField` и миграция падала на свежей БД.
`events.embedding_*` добавлены в `news/migrations/0002_event_embeddings.py`.
`insights.analysis_key` (B3-retry) добавлен в
`insights/migrations/0004_insight_analysis_key.py`.

Обновление стенда — только через пересоздание томов:
`docker compose down -v && docker compose up -d --build`.
