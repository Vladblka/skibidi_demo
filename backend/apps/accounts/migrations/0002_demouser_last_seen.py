from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="demouser",
            name="last_seen",
            field=models.DateTimeField(
                blank=True,
                db_index=True,
                help_text="Обновляется при открытии ленты; analyzer не тратит LLM на неактивных",
                null=True,
                verbose_name="Последний визит",
            ),
        ),
    ]
