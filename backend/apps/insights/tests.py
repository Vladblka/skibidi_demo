import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.db.models import Sum
from django.test import Client, TestCase

from apps.accounts.models import AuthToken, DemoUser
from apps.clients.models import Company
from apps.news.models import Event, RawItem, Source

from .analysis_key import build_analysis_key
from .models import Insight, LLMUsageLog
from .services import save_batch_results, save_insight


class DismissInsightTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(
            name="ООО «Тестовая металлургия»",
            industry="manufacturing",
            org_type="ooo",
            region="moscow",
            city="Москва",
            revenue_company=1_000_000_000,
        )
        self.user = DemoUser.objects.create_user(
            username="reader", password="S3cure-Pass!", role="cfo", company=self.company,
        )
        self.source = Source.objects.create(slug="test", name="Тест", type="manual")
        self.raw_item = RawItem.objects.create(
            source=self.source, title="Ставка ЦБ", url="https://example.com/news",
            content_hash="hash-dismiss-1", status="processed",
        )
        self.event = Event.objects.create(
            primary_raw_item=self.raw_item, title="Ставка ЦБ", summary="Ключевая ставка",
        )
        self.event.raw_items.add(self.raw_item)
        self.insight = Insight.objects.create(
            user=self.user, company=self.company, event=self.event,
            status="ready", relevance_score=0.8,
            ai_interpretation={"what_happened": "ЦБ сохранил ставку"},
        )
        self.token = AuthToken.issue(self.user).key

    def _headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {self.token}"}

    def _feedback(self, value):
        return self.client.post(
            f"/api/insights/{self.insight.id}/feedback",
            data=json.dumps({"value": value}),
            content_type="application/json",
            **self._headers(),
        )

    def test_not_interested_removes_insight_from_feed(self):
        response = self._feedback(-1)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["removed"])
        self.assertEqual(body["feedback"], -1)

        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, "dismissed")
        self.assertEqual(self.insight.feedback, -1)

        feed = self.client.get("/api/feed", **self._headers()).json()
        self.assertEqual(feed["total"], 0)
        self.assertEqual(feed["items"], [])

    def test_positive_feedback_keeps_insight_in_feed(self):
        response = self._feedback(1)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["removed"])
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, "ready")

        feed = self.client.get("/api/feed", **self._headers()).json()
        self.assertEqual(feed["total"], 1)

    def test_feedback_reset_returns_dismissed_insight_to_feed(self):
        self._feedback(-1)
        response = self._feedback(0)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["removed"])
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, "ready")
        self.assertIsNone(self.insight.feedback)

        feed = self.client.get("/api/feed", **self._headers()).json()
        self.assertEqual(feed["total"], 1)

    def test_other_user_cannot_dismiss_insight(self):
        other = DemoUser.objects.create_user(
            username="other", password="S3cure-Pass!", role="cfo", company=self.company,
        )
        other_token = AuthToken.issue(other).key

        response = self.client.post(
            f"/api/insights/{self.insight.id}/feedback",
            data=json.dumps({"value": -1}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {other_token}",
        )

        self.assertEqual(response.status_code, 404)
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, "ready")

    def test_recompute_does_not_resurrect_dismissed_insight(self):
        self._feedback(-1)
        self._save_fake_analysis()

        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, "dismissed")
        self.assertEqual(self.insight.relevance_score, 0.95)
        feed = self.client.get("/api/feed", **self._headers()).json()
        self.assertEqual(feed["total"], 0)

    def test_save_insight_creates_new_card_with_company(self):
        Insight.objects.filter(pk=self.insight.pk).delete()

        created = self._save_fake_analysis()

        self.assertEqual(created.company_id, self.company.id)
        self.assertEqual(created.status, "ready")
        self.assertEqual(created.relevance_score, 0.95)
        feed = self.client.get("/api/feed", **self._headers()).json()
        self.assertEqual(feed["total"], 1)

    def _save_fake_analysis(self):
        resp = SimpleNamespace(
            relevance=SimpleNamespace(score=0.95, reasons=["c1: отрасль"]),
            event={"title": "Ставка ЦБ"},
            bank_view=SimpleNamespace(model_dump=lambda: {"text": "Мнение банка"}),
            ai_interpretation=SimpleNamespace(model_dump=lambda: {"what_happened": "x"}),
            trace=[],
            llm_usage=[],
            sources=[],
        )
        return save_insight(self.user, self.company, self.event, resp)

    def _ready_insight(self, event):
        return Insight.objects.create(
            user=self.user, company=self.company, event=event,
            status="ready", relevance_score=0.9,
        )

    @staticmethod
    def _rejected(event, reason):
        return SimpleNamespace(
            event_id=str(event.id),
            reason=reason,
            model_dump=lambda: {"event_id": str(event.id), "reason": reason},
        )

    @staticmethod
    def _batch_item(event, score):
        return SimpleNamespace(
            event={"id": str(event.id)},
            relevance=SimpleNamespace(score=score, reasons=[]),
            bank_view=SimpleNamespace(model_dump=lambda: {"text": "b"}),
            ai_interpretation=SimpleNamespace(model_dump=lambda: {"what_happened": "x"}),
            sources=[],
            trace=[],
            llm_usage=[],
        )

    def test_save_batch_does_not_make_weak_card_ready(self):
        second = Event.objects.create(
            primary_raw_item=self.raw_item, title="Слабая новость",
        )
        second.raw_items.add(self.raw_item)
        existing = self._ready_insight(second)

        resp = SimpleNamespace(
            items=[self._batch_item(second, score=0.3)],
            rejected=[],
            llm_usage=[],
        )
        saved, rejected_out, hidden = save_batch_results(
            self.user, self.company, {second.id: second}, resp,
        )

        self.assertEqual(len(saved), 0)
        self.assertEqual(hidden, 1)
        # Готовую карточку не перезаписываем: анализ пары (user, event) больше не повторяется,
        # а «мигание» ленты (ready → deferred по каждому циклу) и было источником расхода.
        existing.refresh_from_db()
        self.assertEqual(existing.status, "ready")

    def test_save_batch_marks_weak_card_deferred(self):
        """Слабая статья получает строку в БД — иначе следующий цикл заплатит за неё снова."""
        second = Event.objects.create(
            primary_raw_item=self.raw_item, title="Слабая новость без карточки",
        )
        second.raw_items.add(self.raw_item)

        resp = SimpleNamespace(
            items=[self._batch_item(second, score=0.3)],
            rejected=[],
            llm_usage=[],
        )
        saved, rejected_out, hidden = save_batch_results(
            self.user, self.company, {second.id: second}, resp,
        )

        self.assertEqual(saved, [])
        self.assertEqual(hidden, 1)
        weak = Insight.objects.get(user=self.user, event=second)
        self.assertEqual(weak.status, "deferred")
        self.assertAlmostEqual(weak.relevance_score, 0.3)

    def test_save_batch_keeps_card_outside_top_k(self):
        """«Не влезло в top-k» — не повод прятать карточку: иначе лента мигает."""
        second = Event.objects.create(
            primary_raw_item=self.raw_item, title="Ещё одна ставка",
        )
        second.raw_items.add(self.raw_item)
        insight = self._ready_insight(second)

        resp = SimpleNamespace(
            items=[],
            rejected=[self._rejected(second, "outside_top_5")],
            llm_usage=[],
        )
        saved, rejected_out, hidden = save_batch_results(
            self.user, self.company, {second.id: second}, resp,
        )

        self.assertEqual(hidden, 0)
        insight.refresh_from_db()
        self.assertEqual(insight.status, "ready")

    def test_save_batch_defers_genuinely_rejected_card(self):
        """Явное отклонение (балл ниже порога) прячет готовую карточку."""
        second = Event.objects.create(
            primary_raw_item=self.raw_item, title="Ещё одна ставка",
        )
        second.raw_items.add(self.raw_item)
        insight = self._ready_insight(second)

        resp = SimpleNamespace(
            items=[],
            rejected=[self._rejected(second, "score<5")],
            llm_usage=[],
        )
        saved, rejected_out, hidden = save_batch_results(
            self.user, self.company, {second.id: second}, resp,
        )

        self.assertEqual(hidden, 1)
        insight.refresh_from_db()
        self.assertEqual(insight.status, "deferred")


class AnalyzerIdempotencyTests(TestCase):
    """Фаза 0: цикл analyzer не платит за уже проанализированные пары (user, event)."""

    ANALYZE = "apps.insights.management.commands.analyze_feed.ml_gateway.analyze_batch"
    SELECT = "apps.insights.management.commands.analyze_feed.ml_gateway.select"

    def setUp(self):
        self.company = Company.objects.create(
            name="ООО «Тестовая идемпотентность»",
            industry="manufacturing",
            org_type="ooo",
            region="moscow",
            city="Москва",
            revenue_company=1_000_000_000,
        )
        self.user = DemoUser.objects.create_user(
            username="idem_reader", password="S3cure-Pass!", role="cfo", company=self.company,
        )
        self.source = Source.objects.create(slug="idem", name="Тест", type="manual")
        self.events = [
            self._event("Ставка ЦБ", 1),
            self._event("Пошлины на металл", 2),
        ]

    def _event(self, title, idx):
        raw = RawItem.objects.create(
            source=self.source, title=title, url=f"https://example.com/idem/{idx}",
            content_hash=f"hash-idem-{idx}", status="processed",
        )
        event = Event.objects.create(
            primary_raw_item=raw, title=title, summary=title,
            embedding_search=[0.1] * 312, embedding_dedup=[0.1] * 312,
        )
        event.raw_items.add(raw)
        return event

    @staticmethod
    def _item(event, score):
        return SimpleNamespace(
            event={"id": str(event.id)},
            relevance=SimpleNamespace(score=score, reasons=["c1: отрасль"]),
            bank_view=SimpleNamespace(model_dump=lambda: {"text": "b"}),
            ai_interpretation=SimpleNamespace(model_dump=lambda: {"what_happened": "x"}),
            sources=[],
            trace=[],
            llm_usage=[],
        )

    def _batch(self, scores):
        return SimpleNamespace(
            items=[self._item(ev, scores[ev.id]) for ev in self.events],
            rejected=[],
            llm_usage=[],
            trace=[],
        )

    def _run_cycle(self, mock_select, mock_batch, scores=None):
        scores = scores or {self.events[0].id: 0.9, self.events[1].id: 0.3}
        mock_select.side_effect = lambda *a, **kw: [
            {"event_id": str(e.id)} for e in self.events
        ]
        mock_batch.return_value = self._batch(scores)
        call_command("analyze_feed", verbosity=0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_second_cycle_without_new_events_makes_no_llm_calls(self, mock_select, mock_batch):
        self._run_cycle(mock_select, mock_batch)
        self.assertEqual(mock_batch.call_count, 1)

        mock_batch.reset_mock()
        self._run_cycle(mock_select, mock_batch)

        self.assertEqual(mock_batch.call_count, 0,
                         "повторный цикл не должен вызывать LLM на том же окне")
        self.assertEqual(mock_select.call_count, 1)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_weak_event_is_not_analyzed_again(self, mock_select, mock_batch):
        self._run_cycle(mock_select, mock_batch)

        weak = Insight.objects.get(user=self.user, event=self.events[1])
        self.assertEqual(weak.status, "deferred")
        self.assertEqual(
            Insight.objects.get(user=self.user, event=self.events[0]).status, "ready")

        mock_batch.reset_mock()
        self._run_cycle(mock_select, mock_batch)
        self.assertEqual(mock_batch.call_count, 0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_failed_insight_is_retried(self, mock_select, mock_batch):
        self._run_cycle(mock_select, mock_batch)
        Insight.objects.filter(user=self.user, event=self.events[0]).update(status="failed")

        mock_batch.reset_mock()
        self._run_cycle(mock_select, mock_batch)

        self.assertEqual(mock_batch.call_count, 1,
                         "failed — единственный статус, который имеет смысл повторить")

    def test_repeated_save_insight_does_not_reset_cost_usage(self):
        first = self._item(self.events[0], 0.9)
        created = save_insight(self.user, self.company, self.events[0], first)
        LLMUsageLog.objects.create(
            insight=created, user=self.user, model="deepseek-flash",
            stage="generate_interpretation", prompt_tokens=1200, completion_tokens=900,
            cost_rub="0.1200",
        )
        before = LLMUsageLog.objects.filter(user=self.user).aggregate(s=Sum("cost_rub"))["s"]

        save_insight(self.user, self.company, self.events[0], self._item(self.events[0], 0.9))
        after = LLMUsageLog.objects.filter(user=self.user).aggregate(s=Sum("cost_rub"))["s"]

        self.assertEqual(before, after,
                         "пересчёт инсайта не должен уменьшать дневной расход в llm_usage_logs")

    @staticmethod
    def _usage(stage, prompt=1000, completion=1000):
        return SimpleNamespace(model="deepseek-flash", stage=stage,
                               prompt_tokens=prompt, completion_tokens=completion, cost_rub=0)

    def test_saved_card_usage_is_logged_once(self):
        """Интерпретация сохранённой карточки не попадает в llm_usage_logs дважды."""
        interpretation = self._usage("generate_interpretation")
        item = self._item(self.events[0], 0.9)
        item.llm_usage = [interpretation]
        resp = SimpleNamespace(
            items=[item], rejected=[],
            llm_usage=[self._usage("rerank_batch"), interpretation], trace=[],
        )

        save_batch_results(self.user, self.company, {self.events[0].id: self.events[0]}, resp)

        rows = LLMUsageLog.objects.filter(user=self.user)
        self.assertEqual(rows.filter(stage="generate_interpretation").count(), 1)
        self.assertEqual(rows.filter(stage="rerank_batch").count(), 1)
        row = rows.get(stage="generate_interpretation")
        self.assertGreater(row.cost_rub, 0, "цена должна считаться по токенам, а не быть нулём")
        self.assertEqual(row.insight_id, Insight.objects.get(
            user=self.user, event=self.events[0]).id)

    def test_weak_card_usage_is_logged_without_insight(self):
        """За слабую статью заплатили — расход надо учесть, хоть инсайта и нет."""
        interpretation = self._usage("generate_interpretation")
        item = self._item(self.events[1], 0.3)
        item.llm_usage = [interpretation]
        resp = SimpleNamespace(items=[item], rejected=[], llm_usage=[interpretation], trace=[])

        save_batch_results(self.user, self.company, {self.events[1].id: self.events[1]}, resp)

        rows = LLMUsageLog.objects.filter(user=self.user, stage="generate_interpretation")
        self.assertEqual(rows.count(), 1)
        self.assertIsNone(rows.first().insight_id)

    @staticmethod
    def _rejected(event, reason):
        return SimpleNamespace(
            event_id=str(event.id), reason=reason, rerank_score=3,
            model_dump=lambda: {"event_id": str(event.id), "reason": reason},
        )

    @patch(ANALYZE)
    @patch(SELECT)
    def test_reranker_rejected_event_is_not_reranked_again(self, mock_select, mock_batch):
        """Детерминированный отказ реранкера тоже не должен повторяться каждый цикл."""
        mock_select.side_effect = lambda *a, **kw: [
            {"event_id": str(e.id)} for e in self.events
        ]
        mock_batch.return_value = SimpleNamespace(
            items=[], rejected=[self._rejected(e, "score<5") for e in self.events],
            llm_usage=[], trace=[], meta={"max_score": 11},
        )

        call_command("analyze_feed", verbosity=0)

        self.assertEqual(
            Insight.objects.filter(user=self.user, status="deferred").count(), 2,
            "отклонённые статьи должны получить строку, иначе их реранкуют вечно")

        mock_batch.reset_mock()
        call_command("analyze_feed", verbosity=0)
        self.assertEqual(mock_batch.call_count, 0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_outside_top_k_event_is_retried(self, mock_select, mock_batch):
        """«Не влезло в top-k» — не отказ: статью надо пересмотреть на следующем цикле."""
        mock_select.side_effect = lambda *a, **kw: [
            {"event_id": str(e.id)} for e in self.events
        ]
        mock_batch.return_value = SimpleNamespace(
            items=[], rejected=[self._rejected(e, "outside_top_5") for e in self.events],
            llm_usage=[], trace=[], meta={"max_score": 11},
        )

        call_command("analyze_feed", verbosity=0)
        self.assertEqual(Insight.objects.filter(user=self.user).count(), 0)

        mock_batch.reset_mock()
        call_command("analyze_feed", verbosity=0)
        self.assertEqual(mock_batch.call_count, 1)


class DeferredRetryTests(TestCase):
    """B3: deferred со старым analysis_key пересматривается, с текущим — нет."""

    ANALYZE = "apps.insights.management.commands.analyze_feed.ml_gateway.analyze_batch"
    SELECT = "apps.insights.management.commands.analyze_feed.ml_gateway.select"

    def setUp(self):
        self.company = Company.objects.create(
            name="ООО «Retry»", industry="manufacturing", org_type="ooo",
            region="moscow", city="Москва", revenue_company=1_000_000,
        )
        self.user = DemoUser.objects.create_user(
            username="retry_reader", password="S3cure-Pass!", role="cfo",
            company=self.company,
        )
        self.source = Source.objects.create(slug="retry", name="Retry", type="manual")
        self.raw = RawItem.objects.create(
            source=self.source, title="Retry raw", url="https://example.com/retry",
            content_hash="hash-retry-1", status="processed",
        )

    def _event(self, idx: int) -> Event:
        event = Event.objects.create(
            primary_raw_item=self.raw, title=f"Retry event {idx}",
            summary="retry", embedding_search=[0.1] * 312,
            embedding_dedup=[0.1] * 312,
        )
        event.raw_items.add(self.raw)
        return event

    def _deferred(self, event, key: str, score: float = 0.4, status: str = "deferred"):
        return Insight.objects.create(
            user=self.user, company=self.company, event=event,
            status=status, relevance_score=score, analysis_key=key,
        )

    def _run(self, **extra):
        opts = dict(
            user=self.user.username, window=200, select=10, min_similarity=0.0,
            min_score=5, top_k=5, active_days=0, retry_limit=5,
            retry_min_relevance=0.35, verbosity=0,
        )
        opts.update(extra)
        call_command("analyze_feed", **opts)

    def _current_key(self) -> str:
        return build_analysis_key(
            self.user, self.company, window=200, select=10,
            min_similarity=0.0, min_score=5, top_k=5,
        )

    @patch(ANALYZE)
    @patch(SELECT)
    def test_stale_deferred_goes_to_reranker(self, mock_select, mock_batch):
        event = self._event(1)
        self._deferred(event, "stale-key", score=0.4)
        mock_select.return_value = []
        mock_batch.return_value = SimpleNamespace(
            items=[], rejected=[], llm_usage=[], trace=[], meta={"max_score": 11},
        )

        self._run()

        self.assertEqual(mock_batch.call_count, 1)
        analyzed = mock_batch.call_args[0][1]
        self.assertEqual([e["id"] for e in analyzed], [event.id])

    @patch(ANALYZE)
    @patch(SELECT)
    def test_current_deferred_is_not_retried(self, mock_select, mock_batch):
        event = self._event(2)
        self._deferred(event, self._current_key(), score=0.36)
        mock_select.return_value = []

        self._run()

        self.assertEqual(mock_select.call_count, 0)
        self.assertEqual(mock_batch.call_count, 0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_dismissed_never_retried(self, mock_select, mock_batch):
        event = self._event(3)
        self._deferred(event, "stale-key", score=0.9, status="dismissed")
        mock_select.return_value = []

        self._run()

        self.assertEqual(mock_select.call_count, 0)
        self.assertEqual(mock_batch.call_count, 0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_retry_limit_is_respected(self, mock_select, mock_batch):
        for idx in range(5):
            self._deferred(self._event(10 + idx), "stale-key", score=0.4)
        mock_select.return_value = []
        mock_batch.return_value = SimpleNamespace(
            items=[], rejected=[], llm_usage=[], trace=[], meta={"max_score": 11},
        )

        self._run(retry_limit=2)

        analyzed = mock_batch.call_args[0][1]
        self.assertEqual(len(analyzed), 2)

    def test_analysis_key_changes_with_company_profile(self):
        first = build_analysis_key(self.user, self.company)
        self.company.industry = "it_telecom"
        self.company.save(update_fields=["industry"])
        second = build_analysis_key(self.user, self.company)

        self.assertNotEqual(first, second)


class InsightHealthTests(TestCase):
    def test_json_reports_zero_user_alert(self):
        company = Company.objects.create(
            name="ООО «Health»", industry="retail", org_type="ooo",
            region="moscow", city="Москва", revenue_company=1_000_000,
        )
        DemoUser.objects.create_user(
            username="health_reader", password="S3cure-Pass!", role="cfo",
            company=company,
        )
        out = StringIO()

        call_command("insight_health", as_json=True, stdout=out)
        data = json.loads(out.getvalue())

        self.assertEqual(data["users_total"], 1)
        self.assertEqual(data["users_zero"], 1)
        self.assertIn("users_zero=1", data["alerts"])
