from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("insights", "0003_insight_dismissed"),
    ]

    operations = [
        migrations.AddField(
            model_name="insight",
            name="analysis_key",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                help_text=(
                    "Хеш профиля, окна, порогов и версии анализа. По нему B3 "
                    "понимает, какие deferred нужно пересмотреть после изменений."
                ),
                max_length=64,
                verbose_name="Ключ анализа",
            ),
        ),
    ]
