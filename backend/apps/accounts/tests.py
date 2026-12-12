import json
from unittest import mock

from django.contrib.auth import authenticate
from django.test import Client, TestCase

from apps.clients.models import Company
from apps.clients.reference import (
    AGE_BANDS,
    INDUSTRIES,
    PRODUCTS,
    REGIONS,
    WORKERS_BANDS,
)

from .models import AuthToken, DemoUser

COMPANY = {
    "name": "ООО «Тестовая компания»",
    "industry": "manufacturing",
    "org_type": "ooo",
    "region": "moscow",
    "city": "Москва",
    "revenue_company": 1_000_000_000,
}


class RegistrationApiTests(TestCase):
    def setUp(self):
        self.client = Client()

    def _register(self, **overrides):
        company = dict(COMPANY)
        company.update(overrides.pop("company", {}))
        payload = {
            "username": "new_user",
            "password": "S3cure-Pass!",
            "first_name": "Иван",
            "last_name": "Петров",
            "role": "cfo",
            "company": company,
        }
        payload.update(overrides)
        return self.client.post(
            "/api/auth/register",
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_register_creates_company_and_user_and_returns_token(self):
        response = self._register()

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["token"])
        self.assertEqual(body["user"]["username"], "new_user")
        self.assertEqual(body["user"]["full_name"], "Иван Петров")
        self.assertEqual(body["user"]["role"], "cfo")

        company = Company.objects.get(pk=body["user"]["company_id"])
        self.assertEqual(company.name, COMPANY["name"])
        self.assertEqual(company.industry, "manufacturing")
        self.assertEqual(company.org_type, "ooo")
        self.assertEqual(company.region, "moscow")
        self.assertEqual(company.city, "Москва")
        self.assertEqual(float(company.revenue_company), 1_000_000_000)
        # поля, которые больше не спрашиваются в форме, остаются дефолтными
        self.assertEqual(company.industry_code, "")
        self.assertEqual(company.workers_band, "")
        self.assertEqual(company.age_band, "")
        self.assertEqual(company.products, [])
        self.assertFalse(company.fts_flag)
        self.assertEqual(company.fts_country, "")
        self.assertEqual(company.cl_type, "potential")

        user = DemoUser.objects.get(username="new_user")
        self.assertTrue(user.check_password("S3cure-Pass!"))
        self.assertEqual(user.company_id, company.id)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(AuthToken.objects.filter(user=user).exists())
        self.assertIsNotNone(authenticate(username="new_user", password="S3cure-Pass!"))

    def test_register_rejects_unknown_industry(self):
        response = self._register(company={"industry": "нет такой"})

        self.assertEqual(response.status_code, 422)
        self.assertFalse(Company.objects.exists())
        self.assertFalse(DemoUser.objects.filter(username="new_user").exists())

    def test_register_ignores_removed_fields(self):
        """Старые поля формы не принимаются контрактом и не влияют на компанию."""
        response = self._register(company={
            "industry_code": "24.10",
            "products": ["rko"],
            "fts_flag": True,
            "fts_country": "china",
            "cl_type": "active",
        })

        self.assertEqual(response.status_code, 200)
        company = Company.objects.get()
        self.assertEqual(company.industry_code, "")
        self.assertEqual(company.products, [])
        self.assertFalse(company.fts_flag)
        self.assertEqual(company.fts_country, "")
        self.assertEqual(company.cl_type, "potential")

    def test_register_rolls_back_company_when_token_issue_fails(self):
        with mock.patch("apps.accounts.api.AuthToken.issue", side_effect=RuntimeError("boom")):
            response = self._register()

        self.assertEqual(response.status_code, 422)
        self.assertFalse(Company.objects.exists())
        self.assertFalse(DemoUser.objects.filter(username="new_user").exists())

    def test_register_rejects_duplicate_username(self):
        self._register()
        response = self._register()

        self.assertEqual(response.status_code, 409)
        self.assertEqual(DemoUser.objects.filter(username__iexact="new_user").count(), 1)
        self.assertEqual(Company.objects.count(), 1)

    def test_register_rejects_unknown_role(self):
        response = self._register(role="superboss")

        self.assertEqual(response.status_code, 422)
        self.assertFalse(DemoUser.objects.filter(username="new_user").exists())

    def test_register_rejects_weak_password(self):
        response = self._register(password="123")

        self.assertEqual(response.status_code, 422)
        self.assertFalse(Company.objects.exists())
        self.assertFalse(DemoUser.objects.filter(username="new_user").exists())

    def test_login_after_registration(self):
        self._register()
        response = self.client.post(
            "/api/auth/login",
            data=json.dumps({"username": "new_user", "password": "S3cure-Pass!"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["token"])


class ReferenceApiTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_reference_is_public_and_contains_all_lists(self):
        response = self.client.get("/api/auth/reference")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        for key in ("industries", "regions", "org_types", "workers_bands",
                    "age_bands", "products", "countries", "cl_types", "roles"):
            self.assertTrue(body[key], key)
            self.assertIn("value", body[key][0])
            self.assertIn("label", body[key][0])

        self.assertEqual(len(body["industries"]), len(INDUSTRIES))
        self.assertEqual(len(body["regions"]), len(REGIONS))
        self.assertEqual(len(body["regions"]), 85)
        self.assertEqual(len(body["workers_bands"]), len(WORKERS_BANDS))
        self.assertEqual(len(body["age_bands"]), len(AGE_BANDS))
        self.assertEqual(len(body["products"]), len(PRODUCTS))
        self.assertIn("cfo", body["role_focus"])

    def test_companies_directory_endpoint_is_gone(self):
        response = self.client.get("/api/auth/companies", {"query": "металл"})

        self.assertEqual(response.status_code, 404)
