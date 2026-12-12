from django.db import migrations, models
import pgvector.django
from pgvector.django import VectorExtension


class Migration(migrations.Migration):

    dependencies = [
        ("news", "0001_initial"),
    ]

    operations = [
        VectorExtension(),
        migrations.AddField(
            model_name="event",
            name="embedding_dedup",
            field=pgvector.django.VectorField(
                blank=True,
                dimensions=312,
                help_text="paraphrase: — сравнение событий между собой",
                null=True,
                verbose_name="Эмбеддинг для дедупа",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="embedding_search",
            field=pgvector.django.VectorField(
                blank=True,
                dimensions=312,
                help_text="search_document: — для подбора статей пользователю",
                null=True,
                verbose_name="Эмбеддинг для поиска",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="embedding_model",
            field=models.CharField(
                blank=True,
                default="",
                max_length=128,
                verbose_name="Модель эмбеддингов",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="embedded_at",
            field=models.DateTimeField(
                blank=True,
                null=True,
                verbose_name="Когда посчитан эмбеддинг",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="raw_items",
            field=models.ManyToManyField(
                blank=True,
                related_name="events",
                to="news.rawitem",
                verbose_name="Все источники события",
            ),
        ),
        migrations.RunSQL(
            "CREATE INDEX IF NOT EXISTS events_embedding_dedup_hnsw "
            "ON events USING hnsw (embedding_dedup vector_cosine_ops);",
            reverse_sql="DROP INDEX IF EXISTS events_embedding_dedup_hnsw;",
        ),
        migrations.RunSQL(
            "CREATE INDEX IF NOT EXISTS events_embedding_search_hnsw "
            "ON events USING hnsw (embedding_search vector_cosine_ops);",
            reverse_sql="DROP INDEX IF EXISTS events_embedding_search_hnsw;",
        ),
    ]
