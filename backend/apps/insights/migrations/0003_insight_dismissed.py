from django.db import migrations, models


def mark_disliked_as_dismissed(apps, schema_editor):
    """До появления статуса dismissed дизлайк не скрывал карточку.

    Переносим такие оценки в «убран из подборки», чтобы поведение ленты было единым.
    """
    Insight = apps.get_model("insights", "Insight")
    Insight.objects.filter(feedback=-1).exclude(status="dismissed").update(status="dismissed")


class Migration(migrations.Migration):

    dependencies = [
        ("insights", "0002_insight_feedback"),
    ]

    operations = [
        migrations.AlterField(
            model_name="insight",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "В очереди"),
                    ("ready", "Готов"),
                    ("failed", "Ошибка"),
                    ("deferred", "Отложен"),
                    ("dismissed", "Убран из подборки"),
                ],
                db_index=True,
                default="pending",
                max_length=16,
                verbose_name="Статус",
            ),
        ),
        migrations.AlterField(
            model_name="insight",
            name="feedback",
            field=models.SmallIntegerField(
                blank=True,
                choices=[(1, "Понравился"), (-1, "Не интересует")],
                help_text=(
                    "1 — понравился, -1 — не интересует (карточка убирается из ленты), "
                    "пусто — без оценки"
                ),
                null=True,
                verbose_name="Обратная связь",
            ),
        ),
        migrations.RunPython(mark_disliked_as_dismissed, migrations.RunPython.noop),
    ]
