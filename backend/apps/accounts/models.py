import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class DemoUser(AbstractUser):
    """Пользователь-ЛПР. Одна компания может иметь несколько пользователей с разными ролями."""

    ROLE_CHOICES = [
        ("owner", "Собственник"),
        ("ceo", "Генеральный директор"),
        ("cfo", "Финансовый директор"),
        ("treasurer", "Руководитель казначейства"),
        ("accountant", "Главный бухгалтер"),
        ("c_level", "Другой C-level"),
    ]

    role = models.CharField(
        max_length=32, choices=ROLE_CHOICES, default="cfo",
        verbose_name="Роль", help_text="Определяет приоритеты в ленте инсайтов",
    )
    company = models.ForeignKey(
        "clients.Company", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="users", verbose_name="Компания",
    )
    last_seen = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="Последний визит",
        help_text="Обновляется при открытии ленты; analyzer не тратит LLM на неактивных",
    )

    class Meta:
        db_table = "demo_users"
        verbose_name = "Пользователь (демо)"
        verbose_name_plural = "Пользователи (демо)"

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class AuthToken(models.Model):
    """Простой Bearer-токен для demo-авторизации. Хранится в БД."""

    key = models.CharField(max_length=128, unique=True, db_index=True, verbose_name="Токен")
    user = models.ForeignKey(
        DemoUser, on_delete=models.CASCADE, related_name="tokens", verbose_name="Пользователь",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создан")
    expires_at = models.DateTimeField(verbose_name="Истекает")

    class Meta:
        db_table = "auth_tokens"
        verbose_name = "Токен"
        verbose_name_plural = "Токены"
        indexes = [models.Index(fields=["key"])]

    @classmethod
    def issue(cls, user, ttl_hours: int = 24) -> "AuthToken":
        return cls.objects.create(
            key=secrets.token_urlsafe(48),
            user=user,
            expires_at=timezone.now() + timedelta(hours=ttl_hours),
        )

    def is_valid(self) -> bool:
        return timezone.now() < self.expires_at