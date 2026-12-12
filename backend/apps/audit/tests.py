"""Тесты наблюдаемости и бюджета: цены, отчёт llm_report, активность пользователей."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase
from django.utils import timezone

from apps.accounts.models import AuthToken, DemoUser
from apps.clients.models import Company
from apps.insights.models import Insight, LLMUsageLog
from apps.news.models import Event, RawItem, Source

from .budget import get_budget_snapshot
from .pricing import estimate_cost, usage_cost


class PricingTests(SimpleTestCase):
    def test_estimate_matches_metrics_anchor(self):
        """1.5k prompt + 1.3k completion ≈ 0.12 ₽ при ценах 0.02 / 0.08 (docs/METRICS.md)."""
        cost = estimate_cost(1452, 1346)

        self.assertGreaterEqual(cost, Decimal("0.10"))
        self.assertLessEqual(cost, Decimal("0.16"))

    def test_reported_cost_wins_over_estimate(self):
        usage = SimpleNamespace(cost_rub=0.5, prompt_tokens=1000, completion_tokens=1000)

        self.assertEqual(usage_cost(usage), Decimal("0.5000"))

    def test_zero_reported_cost_falls_back_to_tokens(self):
        """DeepSeek не отдаёт usage.cost: раньше из-за этого бюджет всегда был 0 ₽."""
        usage = SimpleNamespace(cost_rub=0, prompt_tokens=1000, completion_tokens=1000)

        self.assertEqual(usage_cost(usage), estimate_cost(1000, 1000))
        self.assertGreater(usage_cost(usage), 0)


class LLMReportTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name="ООО «Отчёт»", industry="retail", org_type="ooo",
            region="moscow", city="Москва", revenue_company=1000,
        )
        self.user = DemoUser.objects.create_user(
            username="report_reader", password="S3cure-Pass!", role="cfo", company=self.company,
        )
        self.source = Source.objects.create(slug="report", name="Тест", type="manual")
        raw = RawItem.objects.create(
            source=self.source, title="Новость", url="https://example.com/r",
            content_hash="hash-report-1", status="processed",
        )
        self.event = Event.objects.create(primary_raw_item=raw, title="Новость")
        self.insight = Insight.objects.create(
            user=self.user, company=self.company, event=self.event, status="ready",
        )
        LLMUsageLog.objects.create(
            insight=self.insight, user=self.user, model="deepseek-flash",
            stage="generate_interpretation", prompt_tokens=1500, completion_tokens=1300,
            cost_rub=estimate_cost(1500, 1300),
        )
        LLMUsageLog.objects.create(
            insight=None, user=None, model="deepseek-flash", stage="classify",
            prompt_tokens=600, completion_tokens=200, cost_rub=estimate_cost(600, 200),
        )

    def test_report_breaks_down_by_stage_and_lists_expensive_insight(self):
        out = StringIO()

        call_command("llm_report", days=7, top=5, stdout=out)
        text = out.getvalue()

        self.assertIn("generate_interpretation", text)
        self.assertIn("classify", text)
        self.assertIn("ИТОГО", text)
        self.assertIn("report_reader", text)
        self.assertIn("0.13", text,
                      "1.5k prompt + 1.3k completion при 0.02/0.08 за 1k ≈ 0.13 ₽")
        self.assertIn("бюджет сегодня", text)

    def test_report_uses_cost_rub_for_budget(self):
        spent = float(get_budget_snapshot()["spent_rub"])

        self.assertGreater(spent, 0, "дневной расход не должен оставаться нулевым")


class ActiveUsersTests(TestCase):
    """analyzer не тратит LLM на пользователей, которые давно не заходили."""

    ANALYZE = "apps.insights.management.commands.analyze_feed.ml_gateway.analyze_batch"
    SELECT = "apps.insights.management.commands.analyze_feed.ml_gateway.select"

    def setUp(self):
        self.company = Company.objects.create(
            name="ООО «Спящая»", industry="retail", org_type="ooo",
            region="moscow", city="Москва", revenue_company=1000,
        )
        self.user = DemoUser.objects.create_user(
            username="sleepy", password="S3cure-Pass!", role="cfo", company=self.company,
        )
        self.source = Source.objects.create(slug="active", name="Тест", type="manual")
        raw = RawItem.objects.create(
            source=self.source, title="Ставка", url="https://example.com/a",
            content_hash="hash-active-1", status="processed",
        )
        self.event = Event.objects.create(
            primary_raw_item=raw, title="Ставка",
            embedding_search=[0.1] * 312, embedding_dedup=[0.1] * 312,
        )
        self.event.raw_items.add(raw)

    def test_feed_marks_user_as_seen(self):
        token = AuthToken.issue(self.user).key
        self.assertIsNone(self.user.last_seen)

        Client().get("/api/feed", HTTP_AUTHORIZATION=f"Bearer {token}")

        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_seen)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_inactive_user_gets_no_llm_calls(self, mock_select, mock_batch):
        DemoUser.objects.filter(pk=self.user.pk).update(
            last_seen=timezone.now() - timedelta(days=30))

        call_command("analyze_feed", active_days=7, verbosity=0)

        self.assertEqual(mock_batch.call_count, 0)
        self.assertEqual(mock_select.call_count, 0)

    @patch(ANALYZE)
    @patch(SELECT)
    def test_active_user_is_processed(self, mock_select, mock_batch):
        DemoUser.objects.filter(pk=self.user.pk).update(last_seen=timezone.now())
        mock_select.side_effect = lambda *a, **kw: [{"event_id": str(self.event.id)}]
        mock_batch.return_value = SimpleNamespace(items=[], rejected=[], llm_usage=[], trace=[])

        call_command("analyze_feed", active_days=7, verbosity=0)

        self.assertEqual(mock_batch.call_count, 1)
