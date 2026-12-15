# Ручная миграция: тарифы (Plan), пробный период у User, связь подписки с тарифом.

from decimal import Decimal

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0006_alter_user_notify_news'),
    ]

    operations = [
        # --- Модель тарифа ---
        migrations.CreateModel(
            name='Plan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(help_text='Например: «1 месяц», «Полгода», «Год».', max_length=100, unique=True, verbose_name='Название')),
                ('description', models.CharField(blank=True, help_text='Короткое описание для страницы тарифов.', max_length=255, verbose_name='Описание')),
                ('duration_days', models.PositiveIntegerField(default=30, help_text='На сколько дней даётся доступ при оплате этого тарифа.', verbose_name='Срок (дней)')),
                ('price', models.DecimalField(decimal_places=2, max_digits=8, verbose_name='Цена, ₽')),
                ('is_active', models.BooleanField(default=True, help_text='Неактивные тарифы не отображаются на странице выбора.', verbose_name='Показывать пользователям')),
                ('badge', models.CharField(blank=True, help_text='Необязательная плашка на карточке, например «Выгодно».', max_length=40, verbose_name='Метка')),
                ('sort_order', models.IntegerField(default=0, help_text='Меньше — выше на странице.', verbose_name='Порядок сортировки')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создан')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='Обновлён')),
            ],
            options={
                'verbose_name': 'Тариф',
                'verbose_name_plural': 'Тарифы',
                'ordering': ['sort_order', 'price'],
            },
        ),
        # --- Пробный период у пользователя ---
        migrations.AddField(
            model_name='user',
            name='trial_started_at',
            field=models.DateTimeField(blank=True, help_text='Заполняется один раз при активации пробного периода.', null=True, verbose_name='Пробный период начат'),
        ),
        migrations.AddField(
            model_name='user',
            name='trial_ends_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Пробный период до'),
        ),
        # --- Связка подписки с тарифом + способ оплаты по умолчанию ---
        migrations.AddField(
            model_name='subscription',
            name='plan',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='subscriptions', to='vetoracul_app.plan', verbose_name='Тариф'),
        ),
        migrations.AlterField(
            model_name='subscription',
            name='payment_method',
            field=models.CharField(default='umoney', max_length=20, verbose_name='Способ оплаты'),
        ),
    ]
