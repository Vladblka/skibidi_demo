# Демонстрация для жюри

## 1. Поднять стенд

```bash
cd alfa-meganews
docker compose up -d --build
docker compose ps          # db/backend/embedder/ml — healthy
curl http://localhost:8001/health
```

Ожидаемо: `llm_mode=live`, `analytics.status=ready`, `analytics.chunks > 0` — если у PDF есть
текстовый слой. Индекс строится по текстовому слою за секунды, дальше берётся из тома.
У текущего корпуса текстового слоя нет (`status=empty`, `chunks=0`) — RAG тогда не отдаёт
фрагменты, и «позиция банка» в карточке не появляется.

## 2. Регистрация и вход в ленту

Открыть `http://localhost/auth`: две вкладки — «Вход» и «Регистрация». Готовых профилей
в интерфейсе нет: пользователь сам указывает имя, логин, пароль, роль и заполняет профиль
своей компании — название, город и выручку, а отрасль, форму организации и регион выбирает
из селекторов. Справочники приходят из `GET /api/auth/reference`.

```bash
# регистрация: компания создаётся из формы вместе с пользователем
curl -s -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"owner_ivanov","password":"StrongPass1!","first_name":"Иван","last_name":"Иванов","role":"owner","company":{"name":"ООО «Иванов и партнёры»","industry":"manufacturing","org_type":"ooo","region":"moscow","city":"Москва","revenue_company":1200000000}}'
# взять token из ответа

# альтернатива — служебные demo-учётки (seed_demo создаёт их вместе с 6 компаниями)
curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"ceo_demo","password":"demo1234"}'

curl -s http://localhost:8000/api/feed -H "Authorization: Bearer <token>"
```

Пересчитать ленту вручную:

```bash
docker compose exec backend python manage.py analyze_feed --once
docker compose exec backend python manage.py show_insight --user ceo_demo
```

Переключить пользователя (`cfo_demo`, `treasurer_demo`, `owner_demo`,
`accountant_demo`) — лента меняется, потому что аналитика считалась под другую
компанию и роль.

## 3. Живая новость из админки

1. Открыть `http://localhost:8000/admin`, войти `admin_demo / admin1234`.
2. `Raw items` → выбрать любую строку → действие **«Создать demo-новость»**.
3. Подождать ≤30 секунд: воркер сделает эмбеддинги, дедуп и `/classify`.
4. Запустить цикл ленты (или подождать `ANALYZER_INTERVAL`, по умолчанию 5 минут):

```bash
docker compose exec backend python manage.py analyze_feed --once
```

5. Обновить `/api/feed` — появилась карточка со свежей новостью, рисками,
   возможностями и «позицией Альфа-Банка» (документ + страница из PDF).

Это доказывает, что решение не зависит от заранее подготовленных сценариев:
путь «админка → RawItem → Event → реранкер → Insight» проходит целиком.

## 4. Карточка и чат

```bash
# карточка (без LLM)
curl -s http://localhost:8000/api/insights/<id> -H "Authorization: Bearer <token>"

# чат (онлайн-LLM, 6–8 секунд)
curl -s -X POST http://localhost:8000/api/insights/<id>/ask \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"question":"Что говорит аналитика банка о ставке и инфляции и какие риски это создаёт для компании?"}'
```

Ожидаемо: ответ опирается на фрагменты `[A1]…[A6]` и новость `[NEWS]`, в источниках —
конкретные PDF и страницы; если данных нет, модель прямо говорит, чего не хватает.

Проверить, что чат не выдумывает, можно вопросом вне контекста:

```json
{"question": "Какой прогноз курса биткоина на завтра?"}
```

Модель должна ответить, что в предоставленном контексте этого нет.

Кнопка **«Не интересует»** в карточке убирает новость из подборки пользователя:
`POST /api/insights/<id>/feedback {"value": -1}` → `{"removed": true}`, после чего
карточки нет в `/api/feed`. Пересчёт ленты её не возвращает.

![Карточка убрана из подборки](screenshots/feed-dismissed.png)

## 5. Порог и отсечка

```bash
# посмотреть, кого выбрал косинус и что решил реранкер
docker compose exec backend python manage.py analyze_feed --user ceo_demo \
  --window 200 --select 20 --min-similarity 0.15 --print
```

В логе: `косинус 20 → реранкер 20 → инсайтов N (отклонено 20-N)`.
Статьи ниже 5/11 не создают Insight и не показываются.

## 6. Что смотреть в БД/админке

* `Insight` → источники (новость, цитаты, аналитика), шаги `rerank → analytics → generate → self_check`,
  модели и токены;
* `Tool call logs` — трассировка и история чата;
* `LLM usage` — стоимость каждого вызова; дневной лимит 500 ₽.

## Тайминги (реальные замеры)

| Шаг | Время |
|---|---|
| классификация одной новости | 1–3 с |
| `/select` на 200 событиях | 0.1–0.5 с (после генерации тем) |
| батчевый реранкер 20 статей | ≈25 с (5 вызовов LLM) |
| анализ одной статьи | 5–10 с |
| цикл ленты на 6 пользователей | 1.5–3 мин |
| чат | 6–8 с |
| первый индекс по текстовому слою PDF | секунды (0 фрагментов при текущих PDF) |
| повторная сборка индекса из кэша | ≈4 с |
