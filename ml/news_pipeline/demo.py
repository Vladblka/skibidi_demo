"""Демо пайплайна с прозрачными этапами.

  python demo.py --mock                  # офлайн: StubEmbedder + мок-LLM, без сети и ключа
  python demo.py --live                  # реальный API и настоящая модель эмбеддингов
  python demo.py --live --trace          # + сохранить каждый этап в output/trace/

Опции: --user (каталог с company.csv/branches.csv/payments.csv), --news (JSON БД),
--config, --digest, --out, --trace, -v.

Что печатается: вход (клиент, филиалы, платежи, БД) → темы → поиск с косинусами →
реранкер по критериям → анализ → валидация → итоговая таблица и meta.
С --trace каждый шаг пишется отдельным JSON: 00_input … 07_recommendation.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from company_profile import build_summary
from config import ROOT, Settings, load_config
from embedder import build_embedder
from news_store import InMemoryNewsRepository
from pipeline import Pipeline, write_json_schema
from user_tables import build_user_summary, load_user
from validator import validate_opinion

DATA = ROOT / "data"
DEFAULT_CONFIG = {"mock": ROOT / "config.mock.yaml", "live": ROOT / "config.yaml"}
# два набора векторов: stub (256) для офлайна и боевая модель (312) для live
DEFAULT_NEWS = {"mock": DATA / "news_db.json", "live": DATA / "news_db_live.json"}


def _short(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _crit(c: dict[str, bool]) -> str:
    return " ".join(f"{k}{'+' if c.get(k) else '-'}" for k in ("c1", "c2", "c3", "c4", "c5"))


# ───────────────────────── этап 0: вход ─────────────────────────

def print_input(user, repo, embedder) -> None:
    c = user.company
    print("ВХОД")
    print(f"  клиент:  {c.SYNTHETIC_U}  {_short(c.MAINOKVED_NAME or '—', 60)}")
    print(f"  регион:  {', '.join(x for x in (c.CITY, c.REGION) if x) or '—'}"
          f"   выручка: {c.REVENUE_COMPANY if c.REVENUE_COMPANY is not None else '—'}")
    cities = [b.city for b in user.branches if b.city]
    print(f"  филиалы: {len(cities)} — {', '.join(cities) if cities else 'нет'}")
    pays = user.payments
    top = ", ".join(f"{'поставщик' if p.role == 'supplier' else 'клиент'} {p.share:.0%}/{p.payments} пл."
                    for p in pays.top[:3])
    print(f"  платежи: {pays.total_payments} шт., в топе {len(pays.top)} контрагентов"
          + (f" — {top}" if top else ""))
    dates = [a.published_at for a in repo.all() if a.published_at]
    period = f"{min(dates):%Y-%m-%d}…{max(dates):%Y-%m-%d}" if dates else "—"
    print(f"  БД:      {len(repo)} новостей, период {period}, векторы dim={embedder.dim}")
    print(f"  профиль для LLM: {_short(build_user_summary(user), 220)}\n")


# ───────────────────────── этапы 1-6 ─────────────────────────

def print_stages(pipe: Pipeline, result, repo) -> None:
    run = pipe.last_run
    ro, rr = run["retrieval"], run["rerank"]
    topics = run["topics"]
    print("ЭТАПЫ")
    src = "сгенерированы LLM" if run["topics_generated"] else "из кэша профиля"
    print(f"  1. темы ({len(topics)}, {src}):")
    for t in topics:
        print(f"       {t.id}: {t.text}" + (f"  [{t.axis}]" if t.axis else ""))
    print(f"  2. поиск: тем {ro.topics_total}, новостей в окне {len(repo)}, "
          f"пар ниже порога {ro.filtered_by_similarity}, найдено {ro.candidates_found}"
          f"  (cos min/med/max: {ro.cosine_stats.get('min')}/{ro.cosine_stats.get('median')}/"
          f"{ro.cosine_stats.get('max')})")
    for h in sorted(ro.hits, key=lambda h: h.score, reverse=True)[:10]:
        topics_str = ", ".join(f"{k}={v:.2f}" for k, v in sorted(h.matched_to.items()))
        print(f"       {h.article.id}  score={h.score:.3f}  {topics_str}  «{_short(h.article.title, 48)}»")
    print(f"  3. реранкер: кандидатов {len(rr.all_items)}, прошло {len(rr.selected)}, "
          f"сбоев {rr.failed}" + (f", режим {rr.status}" if rr.status != "ok" else ""))
    ok_an = sum(1 for a in run["analyses"] if a.status == "ok")
    print(f"  4. анализ: {len(run['analyses'])} статей, успешно {ok_an}, сбоев {len(run['analyses']) - ok_an}")
    print("  5. валидация и политика показа:")
    if run["rejections"]:
        for aid, reason in run["rejections"].items():
            print(f"       {aid}: скрыта — {reason}")
    else:
        print("       все статьи прошли валидацию и политику показа")
    print(f"  6. результат: показано {result.meta.shown}, status={result.meta.status}\n")


def print_table(pipe: Pipeline, result) -> None:
    run = pipe.last_run
    ro = run["retrieval"]
    rr_by = {i.candidate.article_id: i for i in run["rerank"].all_items}
    hits = {h.article.id: h for h in ro.hits}
    shown = {i.news.article_id: i for i in result.items}
    rej = run["rejections"]
    rows = []
    for c in ro.candidates:
        aid = c.article_id
        hit, rit, it = hits.get(aid), rr_by.get(aid), shown.get(aid)
        cos = f"{hit.top_cosine:.2f}" if hit and hit.top_cosine is not None else "-"
        topic = hit.best_topic or "-"
        crit = _crit(rit.criteria) if rit else "-"
        score = f"{rit.score}/{pipe.settings.reranker.max_score}" if rit else "-"
        if it:
            ai = it.ai_opinion
            rows.append((f"#{it.rank}", aid, _short(c.title, 30), topic, cos, crit, score,
                         f"{ai.impact}/{ai.impact_strength}", f"{it.validation.quotes_verified_ratio:.0%}",
                         "review" if it.validation.needs_review else "ok", "показана"))
        else:
            an = next((a for a in run["analyses"] if a.candidate.article_id == aid), None)
            rows.append(("-", aid, _short(c.title, 30), topic, cos, crit, score,
                         an.opinion.impact if an and an.opinion else "-", "-", "-",
                         rej.get(aid, "?")))
    if not rows:
        print("Кандидатов нет: посмотрите meta.empty_reason")
        return
    hdr = ("№", "id", "Новость", "тема", "cos", "c1 c2 c3 c4 c5", "Балл", "impact", "цитаты", "вал.",
           "результат / причина")
    widths = [max(len(str(r[i])) for r in rows + [hdr]) for i in range(len(hdr))]
    line = lambda r: "  ".join(str(v).ljust(w) for v, w in zip(r, widths))
    print(line(hdr))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(line(r))


# ───────────────────────── трассировка ─────────────────────────

def dump_trace(path: Path, pipe: Pipeline, result, user, repo) -> list[Path]:
    """Каждый этап — отдельный JSON, чтобы можно было посмотреть, что вошло и что вышло."""
    run = pipe.last_run
    ro, rr = run["retrieval"], run["rerank"]
    path.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []

    def save(name: str, payload) -> None:
        p = path / name
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        files.append(p)

    save("00_input.json", {
        "company": user.company.model_dump(), "branches": [b.model_dump() for b in user.branches],
        "payments": user.payments.model_dump(),
        "news_db": {"count": len(repo), "ids": [a.id for a in repo.all()], "dim": pipe.embedder.dim,
                    "sample": [{"id": a.id, "title": a.title, "status": a.status,
                                "published_at": a.published_at, "embedding_head": a.embedding[:5]}
                               for a in repo.all()[:3]]},
        "now": run["now"]})
    save("01_profile.json", {"profile": run["profile"].model_dump(),
                             "summary_for_llm": build_summary(run["profile"])})
    save("02_topics.json", {"generated": run["topics_generated"],
                            "topics": [t.model_dump() for t in run["topics"]],
                            "trace": run["topic_trace"].as_dict() if run["topic_trace"] else None})
    save("03_retrieval.json", {
        "meta": {"topics_total": ro.topics_total, "candidates_found": ro.candidates_found,
                 "filtered_by_similarity": ro.filtered_by_similarity,
                 "filtered_by_recency": ro.filtered_by_recency, "cosine_stats": ro.cosine_stats},
        "hits": [{"article_id": h.article.id, "title": h.article.title, "score": round(h.score, 6),
                  "matched_to": h.matched_to, "best_topic": h.best_topic, "top_cosine": h.top_cosine}
                 for h in ro.hits]})
    save("04_rerank.json", [{"article_id": i.candidate.article_id, "status": i.status,
                             "criteria": i.criteria, "score": i.score, "passed": i.passed,
                             "reject_reason": i.reject_reason, "cached": i.cached, "model": i.model,
                             "trace": i.trace.as_dict() if i.trace else None,
                             "error": i.error} for i in rr.all_items])
    save("05_analysis.json", [{"article_id": a.candidate.article_id, "status": a.status,
                               "opinion_raw": a.opinion.model_dump() if a.opinion else None,
                               "error": a.error, "model": a.model,
                               "trace": a.trace.as_dict() if a.trace else None}
                              for a in run["analyses"]])
    val_rows = []
    for a in run["analyses"]:
        if a.opinion is None:
            val_rows.append({"article_id": a.candidate.article_id, "validation": None,
                             "reason": run["rejections"].get(a.candidate.article_id, "analysis_failed")})
            continue
        v = validate_opinion(a.opinion, a.candidate.text, pipe.settings.validation,
                             article_title=a.candidate.title, article_url=a.candidate.url)
        val_rows.append({"article_id": a.candidate.article_id,
                         "validation": v.validation.model_dump(),
                         "impact": v.opinion.impact, "confidence": v.opinion.confidence,
                         "factors": [f.model_dump() for f in v.opinion.factors],
                         "reason": run["rejections"].get(a.candidate.article_id)})
    save("06_validation.json", val_rows)
    save("07_recommendation.json", result.model_dump())
    return files


async def main_async(args) -> int:
    cfg_path = args.config or DEFAULT_CONFIG["mock" if args.mock else "live"]
    settings: Settings = load_config(cfg_path)
    logging.basicConfig(level=getattr(logging, settings.log_level), format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stderr)
    if not args.verbose:
        logging.getLogger("newsai").setLevel(logging.WARNING)
        for noisy in ("httpx", "httpx2", "urllib3", "sentence_transformers"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    embedder = build_embedder(settings.embed)
    repo = InMemoryNewsRepository.from_json(args.news, embedder.dim)
    user = load_user(args.user, settings)

    if args.mock:
        from mock_llm import MockLLM
        call = MockLLM(repo.all()).call
        print(f"Режим: MOCK (офлайн). Эмбеддер: {type(embedder).__name__}, dim={embedder.dim}\n")
    else:
        from llm_client import LLMClient
        client = LLMClient(settings)
        print(f"Режим: LIVE. Эмбеддер: {settings.embed.model}, dim={embedder.dim}\n")
        if settings.llm.probe_json_mode:
            await client.detect_json_mode()
        call = client.call

    print_input(user, repo, embedder)
    pipe = Pipeline(settings, call, embedder)
    result = await pipe.run(user, repo, digest=args.digest or None)
    print_stages(pipe, result, repo)
    print_table(pipe, result)

    m = result.meta
    mr = m.retrieval
    print(f"\nstatus={m.status}  кандидатов={m.candidates_total}  прошло реранкер={m.passed_rerank}  "
          f"проанализировано={m.analyzed}  показано={m.shown}  сбоев={m.failed}"
          + (f"  причина: {m.empty_reason}" if m.empty_reason else ""))
    if mr:
        print(f"поиск: тем={mr.topics_total}  найдено={mr.candidates_found}  "
              f"ниже порога (пар)={mr.filtered_by_similarity}  отсечено по дате={mr.filtered_by_recency}")
    if result.digest:
        print(f"\nDigest: {result.digest.summary}")

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nИтоговый JSON: {out}")
    print(f"JSON Schema:   {write_json_schema(settings)}")
    if args.trace:
        trace_dir = out.parent / "trace"
        files = dump_trace(trace_dir, pipe, result, user, repo)
        print(f"Трассировка:   {trace_dir} ({len(files)} файлов)")
        for f in files:
            print(f"  {f.name}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--mock", action="store_true", help="офлайн: StubEmbedder + мок-LLM")
    g.add_argument("--live", action="store_true", help="реальный API и настоящая модель эмбеддингов")
    ap.add_argument("--config", default=None)
    ap.add_argument("--user", default=str(DATA / "user"), help="каталог с тремя CSV клиента")
    ap.add_argument("--news", default=None, help="JSON БД новостей (по умолчанию под выбранный режим)")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--trace", action="store_true", help="сохранить этапы в output/trace/*.json")
    ap.add_argument("--out", default="output/result.json")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if not args.news:
        args.news = str(DEFAULT_NEWS["mock" if args.mock else "live"])
    try:
        return asyncio.run(main_async(args))
    except Exception as e:  # noqa: BLE001
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
