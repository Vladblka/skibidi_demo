import apps.clients.models
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('clients', '0001_initial'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='clientfeature',
            name='company',
        ),
        migrations.AlterUniqueTogether(
            name='payment',
            unique_together=None,
        ),
        migrations.RemoveField(
            model_name='payment',
            name='beneficiary',
        ),
        migrations.RemoveField(
            model_name='payment',
            name='payer',
        ),
        # Django 5.2 ставит AlterUniqueTogether после RemoveField и миграция падает
        # на свежей БД («PersonCompany has no field named 'person'»). Порядок
        # поправлен: сначала снимаем unique_together, затем удаляем поля.
        migrations.AlterUniqueTogether(
            name='personcompany',
            unique_together=None,
        ),
        migrations.RemoveField(
            model_name='personcompany',
            name='person',
        ),
        migrations.RemoveField(
            model_name='personcompany',
            name='company',
        ),
        migrations.AlterModelOptions(
            name='company',
            options={'ordering': ['name'], 'verbose_name': 'Компания', 'verbose_name_plural': 'Компании'},
        ),
        migrations.RemoveIndex(
            model_name='company',
            name='companies_group_i_1a98e2_idx',
        ),
        migrations.RemoveIndex(
            model_name='company',
            name='companies_mainokv_741ef8_idx',
        ),
        migrations.RemoveField(
            model_name='company',
            name='company_age_graduation',
        ),
        migrations.RemoveField(
            model_name='company',
            name='eco_mark_label',
        ),
        migrations.RemoveField(
            model_name='company',
            name='factoring_mark',
        ),
        migrations.RemoveField(
            model_name='company',
            name='fts_country_name',
        ),
        migrations.RemoveField(
            model_name='company',
            name='group_id',
        ),
        migrations.RemoveField(
            model_name='company',
            name='mainokved_code',
        ),
        migrations.RemoveField(
            model_name='company',
            name='mainokved_name',
        ),
        migrations.RemoveField(
            model_name='company',
            name='negative_mark',
        ),
        migrations.RemoveField(
            model_name='company',
            name='okfs_name',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_dep',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_gar',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_lea',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_loa',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_rko',
        ),
        migrations.RemoveField(
            model_name='company',
            name='product_zpp',
        ),
        migrations.RemoveField(
            model_name='company',
            name='synthetic_u',
        ),
        migrations.RemoveField(
            model_name='company',
            name='workers_fns_graduation',
        ),
        migrations.RemoveField(
            model_name='company',
            name='workers_spark_graduation',
        ),
        migrations.AddField(
            model_name='company',
            name='age_band',
            field=models.CharField(blank=True, default='', help_text='Значение из справочника AGE_BANDS', max_length=32, verbose_name='Возраст компании'),
        ),
        migrations.AddField(
            model_name='company',
            name='fts_country',
            field=models.CharField(blank=True, default='', help_text='Значение из справочника COUNTRIES или свободный текст 2–64 символа', max_length=64, validators=[django.core.validators.MinLengthValidator(2)], verbose_name='Страна ВЭД'),
        ),
        migrations.AddField(
            model_name='company',
            name='industry',
            field=models.CharField(db_index=True, default='', help_text='Значение из справочника INDUSTRIES', max_length=64, verbose_name='Отрасль'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='company',
            name='industry_code',
            field=models.CharField(blank=True, default='', help_text='Код ОКВЭД, 2–12 символов (необязательно)', max_length=12, validators=[django.core.validators.MinLengthValidator(2)], verbose_name='ОКВЭД'),
        ),
        migrations.AddField(
            model_name='company',
            name='name',
            field=models.CharField(default='', max_length=200, validators=[django.core.validators.MinLengthValidator(2)], verbose_name='Название'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='company',
            name='products',
            field=models.JSONField(blank=True, default=list, help_text='Список ключей: ["rko", "loans", …]', validators=[apps.clients.models.validate_products], verbose_name='Продукты банка'),
        ),
        migrations.AddField(
            model_name='company',
            name='workers_band',
            field=models.CharField(blank=True, default='', help_text='Значение из справочника WORKERS_BANDS', max_length=32, verbose_name='Численность'),
        ),
        migrations.AlterField(
            model_name='company',
            name='city',
            field=models.CharField(blank=True, default='', max_length=128, verbose_name='Город'),
        ),
        migrations.AlterField(
            model_name='company',
            name='cl_type',
            field=models.CharField(db_index=True, default='potential', help_text='Значение из справочника CL_TYPES', max_length=64, verbose_name='Тип клиента'),
        ),
        migrations.AlterField(
            model_name='company',
            name='fts_flag',
            field=models.BooleanField(db_index=True, default=False, help_text='Ведёт внешнеэкономическую деятельность', verbose_name='ВЭД'),
        ),
        migrations.AlterField(
            model_name='company',
            name='org_type',
            field=models.CharField(help_text='Значение из справочника ORG_TYPES', max_length=128, verbose_name='Форма организации'),
        ),
        migrations.AlterField(
            model_name='company',
            name='region',
            field=models.CharField(db_index=True, help_text='Значение из справочника REGIONS', max_length=128, verbose_name='Регион'),
        ),
        migrations.AlterField(
            model_name='company',
            name='revenue_company',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=20, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(1000000000000000)], verbose_name='Годовая выручка, руб'),
        ),
        migrations.AddIndex(
            model_name='company',
            index=models.Index(fields=['industry'], name='companies_industr_7891ac_idx'),
        ),
        migrations.DeleteModel(
            name='ClientFeature',
        ),
        migrations.DeleteModel(
            name='Payment',
        ),
        migrations.DeleteModel(
            name='Person',
        ),
        migrations.DeleteModel(
            name='PersonCompany',
        ),
    ]
