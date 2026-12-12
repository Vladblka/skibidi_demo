# Фаза 1 — наблюдаемость, бюджет и активные пользователи

## 1. Коммит

`872d1b6 feat(audit): llm_report, real cost accounting, active-user filter`

| Файл | Что изменилось |
|---|---|
| `backend/apps/audit/pricing.py` | **новый**: расчёт стоимости по токенам (`LLM_PRICE_*_RUB_PER_1K`) |
| `backend/apps/audit/management/commands/llm_report.py` | **новый**: отчёт по дням/этапам + top-N инсайтов |
| `backend/apps/audit/tests.py` | **новый**: тесты цен, отчёта и активности |
| `backend/apps/audit/__init__.py`, `management/__init__.py`, `.../commands/__init__.py` | пакет стал обычным (нужно для команды и тестов) |
| `backend/config/settings.py` | `apps.audit` добавлен в `INSTALLED_APPS` |
| `backend/apps/accounts/models.py` + `migrations/0002_demouser_last_seen.py` | `DemoUser.last_seen` (nullable, `db_index`) |
| `backend/apps/accounts/management/commands/seed_demo.py` | демо-учётки создаются активными |
| `backend/apps/insights/api.py` | `GET /api/feed` штампует `last_seen` |
| `backend/apps/insights/management/commands/analyze_feed.py` | `--active-days` / `ANALYZER_ACTIVE_DAYS` |
| `backend/apps/insights/services.py`, `.../process_raw_items.py` | `usage_cost()` вместо `Decimal(str(u.cost_rub))`; расход не дублируется |
| `.env.example`, `docker-compose.yml` | `ANALYZER_ACTIVE_DAYS`, `LLM_PRICE_*_RUB_PER_1K` |

## 2. Главная находка: бюджет не работал в принципе

DeepSeek не возвращает `usage.cost` (это прямо написано в `news_pipeline/llm_client.py`).
`LLMUsageLog.cost_rub` записывался из `u.cost_rub`, то есть **всегда 0.00** — это видно в
baseline: `sum(cost_rub) = 0` при 2 169 вызовах за 55 минут. `get_budget_snapshot()` считал
`spent_rub = 0`, `exhausted` никогда не становился `True`, дневной лимит не останавливал цикл.

Исправлено в `apps/audit/pricing.py`:

```python
cost = prompt_tokens  * LLM_PRICE_PROMPT_RUB_PER_1K / 1000
     + completion     * LLM_PRICE_COMPLETION_RUB_PER_1K / 1000
```

* цены настраиваются в `.env` (`0.02` и `0.08` ₽ за 1k по умолчанию — калибровка под
  ориентир «≈ 0.12 ₽ за статью анализа» из `docs/METRICS.md`);
* если провайдер когда-нибудь вернёт `cost_rub > 0`, используется факт, а не оценка;
* одна точка расчёта на весь ledger: `save_insight`, `log_llm_usage`, `record_ask`,
  `process_raw_items._classify_records`.

Заодно убрано двойное списывание: `save_batch_results` писал в `llm_usage_logs` **весь**
`resp.llm_usage`, включая интерпретации, которые тут же писались повторно в `save_insight`.
Теперь батч пишет только overhead (`topics`, `rerank_batch`), а интерпретация — один раз:
либо строкой инсайта, либо, если статья не дошла до инсайта, отдельной строкой без `insight_id`.

## 3. `llm_report`

```
python manage.py llm_report --days 7 [--top 10] [--no-insights]
```

Вывод на текущих данных:

```
Расход LLM за 1 дн. (UTC, с 2026-12-11 17:51)
день        этап                      вызовов   токены in  токены out         ₽
2026-12-12  rerank_batch                   41     376 914      22 642      4.88
2026-12-12  generate_interpretation        82     174 530     114 798      1.30
2026-12-12  classify                      903     540 589     159 649      0.24
2026-12-12  ask                             1       1 902         296      0.06
-------------------------------------------------------------------------------
2026-12-12  итого за день               1 027   1 093 935     297 385      6.48
            ИТОГО                       1 027   1 093 935     297 385      6.48
бюджет сегодня (UTC): 6.48 ₽ из 500.0 ₽ (1%)
```

Плюс таблица «Самые дорогие инсайты (топ-10)» — `id`, пользователь, число вызовов, ₽, заголовок
(обрезан до 50 символов; полные тексты в отчёт не попадают).

Стоимость теперь видна по каждому этапу — именно этого не хватало, чтобы мерить фазы 2–3.

## 4. Активные пользователи

* `DemoUser.last_seen` (nullable, `db_index=True`), миграция `accounts/0002`;
* `GET /api/feed` делает `DemoUser.objects.filter(pk=...).update(last_seen=now())`;
* `analyze_feed --active-days N` (`ANALYZER_ACTIVE_DAYS`, по умолчанию 7, `0` — все):

```python
Q(last_seen__gte=cutoff) | Q(last_seen__isnull=True, date_joined__gte=cutoff)
```

Второе условие нужно, чтобы только что зарегистрированный пользователь (ещё ни разу не
открывавший ленту) получил инсайты к первому входу — иначе регистрация → пустая лента.

Демо-учётки `seed_demo` создаются с `last_seen=now()`, поэтому демо не деградирует.

## 5. Тесты

```
docker compose exec backend python manage.py test   → Ran 36 tests, OK
```

Новые:
* `PricingTests` — формула, приоритет факта над оценкой, ненулевая стоимость при `cost_rub=0`;
* `LLMReportTests` — разбивка по этапам, ИТОГО, top-инсайты, ненулевой дневной расход в бюджете;
* `ActiveUsersTests` — `GET /api/feed` ставит `last_seen`; неактивный пользователь = 0 вызовов
  LLM; активный — обрабатывается;
* `test_saved_card_usage_is_logged_once` / `test_weak_card_usage_is_logged_without_insight` —
  нет двойного учёта.

## 6. Сверка бюджета с провайдером (±10 %)

Локальный ledger теперь ненулевой, но **сверка с биллингом провайдера в этом окружении не
выполнена**: у DeepSeek нет API отчёта по тратам за период (только `GET /user/balance` с
текущим остатком), а ключ в отчётах и логах фигурировать не должен.

Процедура для проверки на реальном кабинете:

1. `python manage.py llm_report --days 1` → сумма ₽ и токены по этапам;
2. в кабинете провайдера взять расход за те же сутки (UTC);
3. расхождение = `(кабинет − ledger) / кабинет`; допустимо ≤ 10 %.

Что может дать расхождение:
* цена в `LLM_PRICE_*` — гипотеза (0.02 / 0.08 ₽ за 1k). Если провайдер считает иначе,
  правится одной переменной без пересборки образов;
* кэш промптов (DeepSeek даёт скидку на cache hit) — ledger её не моделирует и **завышает**
  расход, то есть бюджет сработает раньше реального лимита (безопасная сторона);
* вызовы, упавшие с 4xx/таймаутом после частичного биллинга, в ledger не попадают.

## 7. Что осталось рискованным

1. `ANALYZER_ACTIVE_DAYS` не обновляет `last_seen` при логине — только при открытии ленты.
   Пользователь, который заходит на сайт, но не доходит до `/api/feed`, через 7 дней
   перестанет получать инсайты. Для демо не критично, для прода — обновлять в `POST /login`.
2. `budget.py` считает «сегодня» по UTC (`TIME_ZONE="UTC"` в settings), а пользователи —
   в локальных зонах. Для лимита это не важно, для отчёта — стоит помнить.
3. `last_seen` пишется `UPDATE`-ом на каждый `GET /api/feed` (дешёво, но это запись в БД на
   чтение). При росте нагрузки — не чаще раза в минуту.
4. Оценка стоимости не учитывает cache-hit скидки и «рассуждения» отдельным тарифом.
