# Замеры `perf/llm-cost`

Каталог с артефактами замеров «до/после». Данные в CSV — агрегаты из `llm_usage_logs`,
без текстов новостей и персональных данных.

| Файл | Что внутри |
|---|---|
| `baseline_llm_usage.csv` | расход старого кода по этапам за весь прогон (55 мин, 11 пользователей) |
| `baseline_last24h.csv` | то же с фильтром «последние 24 часа» |
| `baseline_per_minute.csv` | расход по минутам и этапам — из него считается длительность прогона |
| `PHASE_0.md` | отчёт фазы 0: идемпотентность анализа |
| `PHASE_1.md` | отчёт фазы 1: `llm_report`, учёт стоимости, активные пользователи |

## Как воспроизвести замер

```powershell
# расход по этапам за последние сутки
docker compose exec backend python manage.py llm_report --days 1

# сколько анализов пришлось на час (должно быть ≈ числу новых пар, а не 5 × число циклов)
docker compose exec db psql -U alfa -d alfa_insights -c `
  "SELECT count(*) FROM llm_usage_logs WHERE stage='generate_interpretation' AND created_at > now() - interval '1 hour'"
```

## Важная оговорка про ₽

В baseline `cost_rub` в БД был **0** — DeepSeek не отдаёт `usage.cost`. Стоимость в baseline
посчитана задним числом по токенам и прайсу `LLM_PRICE_*_RUB_PER_1K` (0.02 / 0.08 ₽ за 1k),
который появился только в фазе 1. Все цифры «до» и «после» — по одной методике, но это
**оценка**, а не данные биллинга провайдера (см. раздел про сверку в `PHASE_1.md`).
