"""Единый рендер карточки инсайта для management-команд (show_insight, analyze_pending --print)."""
from __future__ import annotations

LINE = "─" * 72


def render_card(insight) -> str:
    """Человекочитаемая карточка: новость, релевантность, риски, действия, источники."""
    ai = insight.ai_interpretation or {}
    out: list[str] = ["", LINE]
    out.append(f"ИНСАЙТ #{insight.id}  |  пользователь: {insight.user.username}  |  "
               f"создан: {insight.created_at:%Y-%m-%d %H:%M}")
    company = insight.company.name if insight.company else "—"
    out.append(f"КОМПАНИЯ: {company}")
    out.append(LINE)
    out.append(f"НОВОСТЬ: {insight.event.title}")
    out.append(f"РЕЛЕВАНТНОСТЬ: {insight.relevance_score:.2f}  (балл реранкера / шкала 0..1)")
    for reason in (insight.relevance_reasons or [])[:4]:
        out.append(f"   • {reason}")
    out.append("")
    out.append(f"ЧТО ПРОИЗОШЛО:\n{ai.get('what_happened', '—')}")
    out.append("")
    out.append(f"ПОЧЕМУ ВАЖНО ДЛЯ КОМПАНИИ:\n{ai.get('why_for_this_company', '—')}")
    out.append("")
    for title, key in (("РИСКИ", "risks"), ("ВОЗМОЖНОСТИ", "opportunities"),
                       ("ЧТО ПРЕДПРИНЯТЬ", "possible_actions")):
        values = ai.get(key) or []
        out.append(f"{title}:")
        if values:
            out.extend(f"   • {v}" for v in values)
        else:
            out.append("   — не выявлено")
        out.append("")
    out.append(f"УВЕРЕННОСТЬ: {ai.get('confidence', 0)}")
    total = insight.sources.count()
    out.append(f"ИСТОЧНИКИ ({total}):")
    for s in insight.sources.all()[:6]:
        label = s.title or s.ref_id
        if s.quote and s.quote.strip() and s.quote.strip() != (s.title or "").strip():
            label += f"\n       «{s.quote.strip()[:110]}»"
        out.append(f"   • [{s.source_type}] {label}")
    usage = list(insight.llm_usage.all())
    if usage:
        out.append("МОДЕЛИ И ТОКЕНЫ:")
        for u in usage:
            out.append(f"   • {u.model} / {u.stage}: вход {u.prompt_tokens}, выход {u.completion_tokens}")
    calls = list(insight.tool_calls.all())
    if calls:
        out.append("ШАГИ ПАЙПЛАЙНА: "
                   + ", ".join(f"{c.step_name}={'ok' if c.ok else 'fail'}" for c in calls))
    out.append(LINE)
    return "\n".join(out) + "\n"
