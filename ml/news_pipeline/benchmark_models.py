"""Бенчмарк моделей на размеченном eval-наборе (data/eval_labels.json).

  python benchmark_models.py --mock                     # проверка скрипта офлайн (цифры не про модели)
  python benchmark_models.py --live                     # все разрешённые модели, задачи reranker и analysis
  python benchmark_models.py --live --models deepseek-flash --tasks reranker
  python benchmark_models.py --live --write-config      # записать рекомендации в config.yaml

Кандидаты берутся тем же путём, что в проде: темы → эмбеддинги → косинусный поиск по БД новостей.
Темы фиксированы (config.mock.yaml + mock_llm.TOPICS_REPLY), чтобы бенчмарк не зависел
от качества генерации тем. Для --live векторы новостей должны быть пересчитаны боевой моделью:
  python scripts/precompute_news_embeddings.py
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from analyzer import Analyzer
from common import ensure_aware
from config import NOT_RECOMMENDED_MODELS, ROOT, Settings, load_config
from embedder import build_embedder
from mock_llm import TOPICS_REPLY
from news_store import InMemoryNewsRepository
from company_profile import build_profile, make_scrubber
from reranker import Reranker
from retrieval import search_topics
from schemas import Topic
from user_tables import load_user
from validator import validate_opinion

DATA = ROOT / "data"
TOPICS = [Topic(**t) for t in TOPICS_REPLY["topics"]]


@dataclass
class Row:
    task: str
    model: str
    n: int = 0
    failed: int = 0
    avg_latency_ms: float = 0.0
    avg_tokens_in: float = 0.0
    avg_tokens_out: float = 0.0
    avg_reasoning_tokens: float = 0.0
    metrics: dict[str, float] = field(default_factory=dict)
    quality: float = 0.0
    note: str = ""


def precision_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    top = ranked[:k]
    return sum(i in relevant for i in top) / k if k and top else 0.0


def _fill_costs(row: Row, traces: list) -> None:
    if not traces:
        return
    row.avg_latency_ms = sum(t.latency_ms / max(1, t.attempts) for t in traces) / len(traces)
    row.avg_tokens_in = sum(t.tokens_in for t in traces) / len(traces)
    row.avg_tokens_out = sum(t.tokens_out for t in traces) / len(traces)
    row.avg_reasoning_tokens = sum(t.reasoning_tokens for t in traces) / len(traces)
    if any(t.warnings for t in traces):
        row.note = "рассуждения не отключены/скрыты"


async def bench_reranker(model: str, make_call, cands, profile, now, labels, settings) -> Row:
    s = settings.model_copy(deep=True)
    s.reranker.top_n = len(cands)          # не режем по top_n: оцениваем сам отбор
    rr = Reranker(s, make_call(model))
    items = (await rr.rerank(cands, profile, now, make_scrubber(None))).all_items
    ok = [i for i in items if i.status != "failed"]
    relevant = {a for a, l in labels.items() if l["should_pass"]}
    ids = [i.candidate.article_id for i in items]
    pred = {i.candidate.article_id: i.score >= s.reranker.min_score and i.status != "failed" for i in items}
    agree = sum(pred[a] == labels[a]["should_pass"] for a in ids if a in labels) / max(1, len(ids))
    ranked = [i.candidate.article_id for i in sorted(items, key=lambda i: (i.score, i.candidate.rrf_score),
                                                    reverse=True) if i.status != "failed"]
    k = min(s.benchmark.k, max(1, len(relevant)))
    row = Row("reranker", model, n=len(items), failed=len(items) - len(ok))
    row.metrics = {f"precision@{k}": precision_at_k(ranked, relevant, k), "agreement": agree}
    row.quality = 0.5 * row.metrics[f"precision@{k}"] + 0.5 * agree
    _fill_costs(row, [i.trace for i in items if i.trace])
    return row


async def bench_analysis(model: str, make_call, cands, profile, labels, settings) -> Row:
    an = Analyzer(settings, make_call(model))
    res = await an.analyze(cands, profile, make_scrubber(None))
    n = len(res)
    valid = [r for r in res if r.status == "ok" and r.opinion]
    fac_total = fac_ok = dir_ok = 0
    for r in res:
        if r.opinion is None:
            continue
        v = validate_opinion(r.opinion, r.candidate.text, settings.validation,
                             article_title=r.candidate.title, article_url=r.candidate.url)
        fac_total += len(v.opinion.factors)
        fac_ok += sum(f.quote_verified for f in v.opinion.factors)
        dir_ok += r.opinion.impact == labels[r.candidate.article_id]["expected_impact"]
    row = Row("analysis", model, n=n, failed=n - len(valid))
    row.metrics = {"valid_json": len(valid) / n if n else 0.0,
                   "quotes_verified": fac_ok / fac_total if fac_total else 0.0,
                   "impact_direction": dir_ok / n if n else 0.0}
    w = settings.benchmark.analysis_weights
    row.quality = sum(w[x] * row.metrics[x] for x in w)
    _fill_costs(row, [r.trace for r in res if r.trace])
    return row


TASK_FUNCS = {"reranker": bench_reranker, "analysis": bench_analysis}


async def run_one(task, model, make_call, cands, profile, now, labels, settings) -> Row:
    try:
        if task == "analysis":
            return await bench_analysis(model, make_call, cands, profile, labels, settings)
        return await bench_reranker(model, make_call, cands, profile, now, labels, settings)
    except Exception as e:  # noqa: BLE001
        return Row(task, model, n=len(cands), failed=len(cands), note=f"ошибка: {str(e)[:80]}")


def recommend(rows: list[Row]) -> dict[str, list[str]]:
    rec: dict[str, list[str]] = {}
    for task in {r.task for r in rows}:
        cand = [r for r in rows if r.task == task and r.model not in NOT_RECOMMENDED_MODELS and r.failed < r.n]
        cand.sort(key=lambda r: (-round(r.quality, 3), r.avg_latency_ms))
        rec[task] = [r.model for r in cand[:2]]
    return rec


def format_table(rows: list[Row]) -> str:
    out: list[str] = []
    for task in ("reranker", "analysis"):
        rs = [r for r in rows if r.task == task]
        if not rs:
            continue
        mkeys = list(rs[0].metrics) or []
        hdr = ["модель", *mkeys, "качество", "сбои", "задержка, мс", "токены вх", "токены вых",
               "из них рассужд.", "примечание"]
        body = []
        for r in sorted(rs, key=lambda r: -r.quality):
            body.append([r.model + (" *" if r.model in NOT_RECOMMENDED_MODELS else ""),
                         *[f"{r.metrics.get(k, 0):.2f}" for k in mkeys], f"{r.quality:.2f}",
                         f"{r.failed}/{r.n}", f"{r.avg_latency_ms:.0f}", f"{r.avg_tokens_in:.0f}",
                         f"{r.avg_tokens_out:.0f}", f"{r.avg_reasoning_tokens:.0f}", r.note])
        widths = [max(len(str(x)) for x in col) for col in zip(hdr, *body)]
        fmt = lambda r: "  ".join(str(v).ljust(w) for v, w in zip(r, widths))
        out += [f"\n=== {task} ===", fmt(hdr), "  ".join("-" * w for w in widths), *map(fmt, body)]
    out.append("\n* — VL-модель: не рекомендуется (в пайплайне нет изображений), в рекомендации не попадает.")
    return "\n".join(out)


def write_csv(rows: list[Row], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = sorted({k for r in rows for k in r.metrics})
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["task", "model", "n", "failed", *keys, "quality", "avg_latency_ms", "avg_tokens_in",
                    "avg_tokens_out", "avg_reasoning_tokens", "note"])
        for r in rows:
            w.writerow([r.task, r.model, r.n, r.failed, *[f"{r.metrics.get(k, ''):.4f}" if k in r.metrics else ""
                                                         for k in keys], f"{r.quality:.4f}",
                        f"{r.avg_latency_ms:.1f}", f"{r.avg_tokens_in:.1f}", f"{r.avg_tokens_out:.1f}",
                        f"{r.avg_reasoning_tokens:.1f}", r.note])


def update_config_text(text: str, rec: dict[str, list[str]]) -> str:
    """Правит primary/fallback в блоке tasks: config.yaml, сохраняя комментарии и остальной текст."""
    lines = text.splitlines()
    in_tasks, cur = False, None
    for i, line in enumerate(lines):
        if re.match(r"^tasks:\s*$", line):
            in_tasks = True
            continue
        if in_tasks and re.match(r"^\S", line):
            in_tasks = False
        if not in_tasks:
            continue
        m = re.match(r"^  (\w+):\s*$", line)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"^(    )(primary|fallback):\s*\S+", line)
        if m and cur in rec:
            idx = 0 if m.group(2) == "primary" else 1
            if idx < len(rec[cur]):
                lines[i] = f"{m.group(1)}{m.group(2)}: {rec[cur][idx]}"
    return "\n".join(lines) + "\n"


async def main_async(args) -> int:
    settings: Settings = load_config(args.config or (ROOT / "config.mock.yaml" if args.mock else ROOT / "config.yaml"))
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    labels = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    lab, now_raw = labels["labels"], labels["now"]
    now = ensure_aware(datetime.fromisoformat(now_raw))
    embedder = build_embedder(settings.embed)
    try:
        repo = InMemoryNewsRepository.from_json(args.news, embedder.dim)
    except Exception as e:  # noqa: BLE001
        print(f"Ошибка загрузки БД новостей: {e}", file=sys.stderr)
        return 2
    user = load_user(DATA / "user", settings)
    profile = build_profile(user.company, TOPICS, revenue_unit=settings.profile.revenue_unit,
                            branch_cities=[b.city for b in user.branches if b.city])
    ro = await search_topics(TOPICS, repo, embedder, settings, now)
    cands = ro.candidates
    missing = [c.article_id for c in cands if c.article_id not in lab]
    if missing:
        print(f"В eval_labels.json нет разметки для: {missing}", file=sys.stderr)
        return 2
    print(f"Кандидатов из поиска: {len(cands)} (эмбеддер: {type(embedder).__name__}, dim={embedder.dim})")

    models = args.models or list(settings.allowed_models)
    bad = [m for m in models if m not in settings.allowed_models]
    if bad:
        print(f"Модели не входят в список разрешённых: {bad}", file=sys.stderr)
        return 2
    if args.mock:
        from mock_llm import MockLLM
        mock = MockLLM(repo.all())
        make_call = lambda m: (lambda *a, **kw: mock.call(*a, model=m, **kw))
        print("Режим: MOCK (проверка скрипта; цифры не отражают реальные модели)")
    else:
        from llm_client import LLMClient
        client = LLMClient(settings)
        if settings.llm.probe_json_mode:
            await client.detect_json_mode(models)
        make_call = lambda m: (lambda task, s, u, mt, rf=None: client.call(task, s, u, mt, rf, model=m,
                                                                          fallback=False))
        print("Режим: LIVE")

    tasks = args.tasks or ["reranker", "analysis"]
    sem = asyncio.Semaphore(args.parallel_models)

    async def guarded(t, m):
        async with sem:
            r = await run_one(t, m, make_call, cands, profile, now, lab, settings)
            print(f"  готово: {t} / {m}", file=sys.stderr)
            return r

    rows = list(await asyncio.gather(*(guarded(t, m) for t in tasks for m in models)))
    print(format_table(rows))
    rec = recommend(rows)
    print("\nРекомендация (основная -> запасная):")
    for t, ms in sorted(rec.items()):
        print(f"  {t}: {' -> '.join(ms) if ms else 'нет данных'}")
    out = Path(args.csv)
    if not out.is_absolute():
        out = ROOT / out
    write_csv(rows, out)
    print(f"\nCSV: {out}")
    if args.write_config:
        if args.mock:
            print("--write-config с --mock игнорируется: результаты мока не отражают реальных моделей")
        else:
            p = Path(args.config or ROOT / "config.yaml")
            p.write_text(update_config_text(p.read_text(encoding="utf-8"),
                                            {k: v for k, v in rec.items() if v}), encoding="utf-8")
            print(f"Рекомендации записаны в {p}")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--mock", action="store_true")
    g.add_argument("--live", action="store_true")
    ap.add_argument("--config", default=None)
    ap.add_argument("--labels", default=str(DATA / "eval_labels.json"))
    ap.add_argument("--news", default=None, help="JSON БД новостей (по умолчанию под выбранный режим)")
    ap.add_argument("--models", nargs="*", help="по умолчанию все разрешённые")
    ap.add_argument("--tasks", nargs="*", choices=list(TASK_FUNCS))
    ap.add_argument("--csv", default="output/benchmark.csv")
    ap.add_argument("--parallel-models", type=int, default=3)
    ap.add_argument("--write-config", action="store_true")
    args = ap.parse_args()
    if not args.news:
        args.news = str(DATA / ("news_db.json" if args.mock else "news_db_live.json"))
    try:
        return asyncio.run(main_async(args))
    except Exception as e:  # noqa: BLE001
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
