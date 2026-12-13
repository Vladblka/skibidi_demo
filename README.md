# Альфа Инсайты

Персональная лента бизнес-инсайтов для корпоративных клиентов Альфа-Банка. Парсер собирает
внешние новости, ML определяет контекст компании, отбирает значимые для неё события и объясняет
риски и возможности с опорой на аналитику Альфа-Банка. С каждой карточкой можно поговорить в чате:
ответ формируется только по контексту инсайта, клиента и аналитики банка.

> **Первый запуск — нужно подождать.** Сразу после `docker compose up` лента инсайтов ещё пустая,
> и это нормально: карточки появляются через несколько минут. Почему так:
> 1. `ml` индексирует текстовый слой 9 PDF аналитики — это секунды; при следующих запусках индекс берётся из тома `ml_models`;
> 2. воркер прогоняет сырые новости через цепочку «эмбеддинги → дедуп → классификация», превращая их в события;
> 3. анализатор считает ленту только после появления событий и на каждого пользователя тратит ~30–50 с (LLM-анализ): 6 демо-пользователей ≈ 2–4 минуты.
>
> Итого первые карточки обычно появляются через **~2–5 минут** после старта, дальше лента обновляется
> автоматически (`WORKER_INTERVAL`, `ANALYZER_INTERVAL`).

## Критерии успеха и как они закрываются

| # | Критерий из кейса | Где реализовано |
|---|---|---|
| 1 | Определение бизнес-контекста и отбор значимых событий | `build_client_context` + `/select` + реранкер |
| 2 | Аналитика и позиция банка, отдельно от AI-выводов | `bank_view` + `ai_interpretation`, RAG по PDF |
| 3 | Связь выводов с источниками, минимум факт-ошибок | `InsightSource`, цитаты, валидатор |
| 4 | Устойчивость на новых новостях, независимость от seed | живая новость из админки |
| 5 | Полный сценарий: вход → интерпретация → действие | фронт `/feed`, карточка, `possible_actions` |
| 6 | Содержательная интерпретация (не пересказ) | промпты анализа: риски/возможности/действия |
| 7 | Масштабируемость на отрасли/клиентов/источники | конфиг моделей и порогов, docker-компоненты |
| 8 | Заметная точка входа в сервис | «Альфа-Бизнес» → лента инсайтов |
| 9 | Уточняющий вопрос, другой разрез, первоисточник | `/ask`, источники в карточке и чате |
| 10 | Агентная логика (многошаговый процесс) | темы → косинус → реранкер → анализ → самопроверка |
| 11 | Трассируемость действий и происхождения выводов | `ToolCallLog`, `trace`, `LLMUsageLog` |
| 12 | Метрики и мониторинг качества | `docs/METRICS.md`, `/api/internal/llm-budget` |

## Быстрый старт

Требования: Docker Desktop (Windows/macOS) или Docker Engine + Docker Compose v2 (Linux).

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env   # впишите DEEPSEEK_API_KEY и ML_SERVICE_TOKEN
docker compose up -d --build
```

**Linux / macOS:**

```bash
cp .env.example .env          # впишите DEEPSEEK_API_KEY и ML_SERVICE_TOKEN
docker compose up -d --build
```

Первый запуск занимает несколько минут: `migrate` применяет миграции и создаёт демо-учётки и их
компании, `ml` строит RAG-индекс по текстовому слою 9 PDF (секунды, дальше — из тома `ml_models`),
парсер начинает опрашивать RSS, воркер обрабатывает новости, анализатор пересчитывает ленты.

Готовность:

```bash
docker compose ps                          # db/backend/embedder/ml — healthy
curl http://localhost:8000/api/health      # {"status":"ok"}
curl http://localhost:8001/health          # llm_mode: live, analytics.status: ready
```

`analytics.status=ready` и `chunks>0` означают, что у PDF есть текстовый слой и RAG работает.
Если у документов слоя нет, честное состояние — `analytics.status=empty`, `chunks=0`: анализ и
чат работают, но без «позиции банка» и цитат `[A1]…`.

Логи: `docker compose logs -f worker analyzer ml`. Фронтенд — `http://localhost` (проксирует `/api`
в `backend:8000`), Swagger — `http://localhost:8000/api/docs`.

### Обновление существующего стенда

Профиль `Company` переделан, старые таблицы клиентов удалены, поэтому миграции деструктивные.
Стенд пересоздаётся с нуля:

```bash
docker compose down -v && docker compose up -d --build
```

`down -v` удаляет тома `pgdata`, `ml_models` (вместе со старым индексом аналитики) и
`parser_state`. Демо-данные создаются заново: `seed_demo` делает 6 компаний и 6 учёток,
`load_data`/`recompute_features` больше нет.

## Регистрация и вход

Пользователь регистрируется сам на `/auth`: имя, фамилия, логин, пароль, роль и **профиль своей
компании**. Предзаготовленной базы клиентов нет. В форме спрашиваются: название (текст), отрасль,
форма организации и регион (селекторы), город (текст) и выручка (число). Справочники отдаёт
публичная ручка `GET /api/auth/reference`; обязательные поля: название, отрасль, форма, регион.

Остальные поля модели компании (ОКВЭД, численность, возраст, продукты банка, тип клиента, ВЭД)
в форме не спрашиваются: они необязательные, остаются дефолтными при регистрации и заполнены
у демо-компаний из `seed_demo`.

После регистрации сразу выдаётся токен и открывается персональная лента; первые карточки
появляются после ближайшего цикла анализатора (`ANALYZER_INTERVAL`, по умолчанию 60 с).

Служебные учётки создаются командой `seed_demo` — она же создаёт 6 демо-компаний в коде;
учётки нужны для админки и E2E-проверок:

| Логин | Пароль | Роль |
|---|---|---|
| `admin_demo` | `admin1234` | c_level (суперпользователь) |
| `ceo_demo` | `demo1234` | CEO |
| `cfo_demo` | `demo1234` | CFO |
| `treasurer_demo` | `demo1234` | казначей |
| `owner_demo` | `demo1234` | собственник |
| `accountant_demo` | `demo1234` | главный бухгалтер |

## Сценарии проверки (E2E)

Получение токена (далее `<token>`):

```bash
curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"ceo_demo","password":"demo1234"}'
```

### Здоровье стенда

```bash
docker compose ps
curl http://localhost:8000/api/health
curl http://localhost:8001/health
```

Ожидаемо: `status=ok`, `llm_mode=live`, `analytics.status=ready`, `chunks > 0` — при условии, что
у PDF есть текстовый слой. Пустой индекс (`status=empty`, `chunks=0`) — валидное состояние:
RAG просто не отдаёт фрагменты.

### Регистрация и вход

```bash
# справочники для формы (публичная ручка)
curl -s http://localhost:8000/api/auth/reference

# регистрация: компания создаётся из формы вместе с пользователем
curl -s -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"owner_ivanov","password":"StrongPass1!","first_name":"Иван","last_name":"Иванов","role":"owner","company":{"name":"ООО «Иванов и партнёры»","industry":"manufacturing","org_type":"ooo","region":"moscow","city":"Москва","revenue_company":1200000000}}'
```

Ответ — `token` и `user`: регистрация сразу авторизует, форма на `/auth` после этого
открывает ленту. Неверная отрасль/регион или неизвестная форма организации дают `422`
и полный откат: «сиротской» компании в БД не остаётся.
Первые карточки появляются после ближайшего цикла анализатора.

### «Не интересует» убирает новость из подборки

```bash
curl -s -X POST http://localhost:8000/api/insights/<id>/feedback \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"value":-1}'
# {"insight_id": <id>, "feedback": -1, "removed": true}

curl -s http://localhost:8000/api/feed -H "Authorization: Bearer <token>"   # карточки больше нет
```

`value: 0` (сброс) возвращает карточку в ленту. Пересчёт ленты анализатором скрытие не отменяет.

### Лента меняется под клиента

```bash
curl -s http://localhost:8000/api/feed -H "Authorization: Bearer <token>"
```

Войти под разными пользователями (`ceo_demo`, `cfo_demo`, `treasurer_demo`, `owner_demo`,
`accountant_demo`) — у каждого своя лента: отбор и интерпретация считались под его компанию и роль.
В каждой карточке — `relevance_score` и `relevance_reasons`.

### Карточка инсайта

```bash
curl -s http://localhost:8000/api/insights/<id> -H "Authorization: Bearer <token>"
```

Ожидаемо 6 блоков: `what_happened`, `why_for_this_company`, `risks`, `opportunities`,
`possible_actions`, `bank_view` («Мнение Альфа-Банка» с документом/страницей) — и `sources`,
`trace`, `llm_usage`. Блок `bank_view` отделён от AI-вывода: видно, что вывод банка, а что — модель.
Если в RAG-индексе нет фрагментов (у PDF нет текстового слоя), `bank_view` формируется с честной
пометкой «прямых упоминаний нет», без документа и страницы, а analytics-источники пустые.

### Чат

```bash
curl -s -X POST http://localhost:8000/api/insights/<id>/ask \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"question":"Какие риски это создаёт для компании и что говорит аналитика банка?"}'
```

Ответ опирается на фрагменты `[A1]…[A6]` и новость `[NEWS]`, в `sources` — конкретные PDF и страницы.
Если RAG-индекс пуст, модель отвечает по карточке и новости и прямо говорит, что аналитики банка
в контексте нет. Проверка «не выдумывает»:

```bash
curl -s -X POST http://localhost:8000/api/insights/<id>/ask \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"question":"Какой прогноз курса биткоина на завтра?"}'
```

Модель честно ответит, что в контексте этого нет.

### Живая новость из админки

Доказывает, что решение не зависит от заранее подготовленных сценариев.

1. Откройте `http://localhost:8000/admin`, войдите `admin_demo / admin1234`.
2. `Raw items` → действие **«Создать demo-новость»** → выполнить.
3. Воркер (≤30 с) сделает эмбеддинги → дедуп → `/classify` и создаст `Event`.
4. Пересчитайте ленту (или дождитесь `ANALYZER_INTERVAL`):

```bash
docker compose exec backend python manage.py analyze_feed --once
```

5. Проверьте ленту — появилась свежая карточка с рисками/возможностями и «позицией банка»:

```bash
curl -s http://localhost:8000/api/feed -H "Authorization: Bearer <token>"
```

Путь «админка → RawItem → Event → реранкер → Insight» проходит целиком. Программная альтернатива —
`POST /api/internal/raw-items` с заголовком `X-Service-Token`.

### Трассируемость и агентная логика

В `GET /api/insights/<id>` видны шаги пайплайна (`rerank → analytics_lookup → generate → self_check`),
источники и расход по моделям. В админке: `Insight` → источники/шаги, `Tool call logs` — трассировка и
история чата, `LLM usage` — стоимость каждого вызова.

Бюджет (внутренняя ручка, `X-Service-Token`):

```bash
curl -s http://localhost:8000/api/internal/llm-budget \
  -H "X-Service-Token: <ML_SERVICE_TOKEN>"
```

### Воспроизводимость и мониторинг

```bash
docker compose restart ml
curl http://localhost:8001/health   # analytics.status: ready (индекс из кэша, без пересборки)
```

Метрики качества и процесс мониторинга — `docs/METRICS.md`.

## Архитектура

```
parser → raw_items → worker (эмбеддинги, дедуп, /classify) → events
                                                              │
analyzer: /select (косинус) → /analyze_batch (реранкер → анализ) → Insight
                                                              │
GET /api/feed, /api/insights/{id}  — только БД, без LLM
POST /api/insights/{id}/feedback   — оценка карточки; «не интересует» убирает её из ленты, без LLM
POST /api/insights/{id}/ask        — онлайн: контекст + карточка + RAG аналитики
```

Компоненты: `db`, `backend` (Django + Ninja), `worker` (`process_raw_items`), `analyzer`
(`analyze_feed`), `parser`, `embedder`, `ml` (FastAPI: `/classify`, `/select`, `/analyze_batch`, `/ask`),
`frontend` (Angular + nginx).

Регистрация (`POST /api/auth/register`) в одной транзакции создаёт `Company` из формы и `DemoUser`
с этой компанией; справочники селекторов отдаёт `GET /api/auth/reference`. Предзаготовленной базы
компаний нет — `client_context` для ML собирается из полей, которые ввёл пользователь.

## Ручки

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/auth/login` | вход |
| POST | `/api/auth/register` | регистрация + создание компании + токен |
| GET | `/api/auth/reference` | публичные справочники для формы регистрации |
| GET | `/api/clients/me/context` | бизнес-контекст текущего клиента |
| GET | `/api/feed` | персональная лента `ready`-инсайтов |
| GET | `/api/insights/{id}` | карточка + источники + трассировка + расход |
| POST | `/api/insights/{id}/feedback` | оценка: 1 — полезен, -1 — «не интересует» (удаляет из ленты), 0 — сброс |
| POST | `/api/insights/{id}/ask` | чат по инсайту |
| POST | `/api/internal/raw-items` | приём новостей от парсера (`X-Service-Token`) |
| GET | `/api/internal/llm-budget` | дневной бюджет LLM |

## Админка

`http://localhost:8000/admin` (админ — выше). У `Raw items` — действие «Создать demo-новость»;
у `Insight` — «Пересчитать инсайты (через ML)».

## Ключевые переменные окружения (`.env`)

| Переменная | Смысл |
|---|---|
| `DEEPSEEK_API_KEY` | ключ DeepSeek API (`https://api.deepseek.com`) |
| `ML_SERVICE_TOKEN` | общий токен для backend/parser/ml |
| `LLM_DAILY_BUDGET_RUB` | дневной лимит расходов (500 ₽) |
| `WORKER_MAX_AGE_HOURS` | окно свежести новостей (6 ч) |
| `WORKER_INTERVAL`, `WORKER_BATCH_SIZE` | частота/размер цикла воркера |
| `ANALYZER_INTERVAL` | период пересчёта ленты |
| `ML_ANALYTICS_ENABLED` | `0` — отключить RAG по аналитике |

Полный список — в `README_ML.md` и `docs/*.md`.

## Полезные команды

```bash
docker compose exec backend python manage.py analyze_feed --once              # один цикл ленты
docker compose exec backend python manage.py analyze_feed --user ceo_demo --print  # один пользователь
docker compose exec backend python manage.py show_insight --user ceo_demo     # карточка
docker compose exec backend python manage.py list_demo                        # пользователи и события
docker compose exec backend python manage.py analyze_pending --user ceo_demo --event 9
```

## Документация

* [README_ML.md](README_ML.md) — ML-пайплайн, модели, пороги, замеры;
* `docs/ARCHITECTURE.md` — компоненты и потоки;
* `docs/DEMO.md` — сценарий демонстрации;
* `docs/METRICS.md` — метрики и мониторинг;
* `docs/SECURITY.md` — токены, данные, бюджет;
* `docs/DATA_MODEL.md` — модель данных;
* `docs/PROBLEMS_AND_SOLUTIONS.md` — проблемы ленты, A + B3 + B4 и стресс-тесты.

