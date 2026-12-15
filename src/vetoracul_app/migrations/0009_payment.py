# Ручная миграция: модель Payment (счёт на оплату через ЮMoney).

import uuid

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0008_seed_default_plans'),
    ]

    operations = [
        migrations.CreateModel(
            name='Payment',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('amount', models.DecimalField(decimal_places=2, max_digits=8, verbose_name='Сумма, ₽')),
                ('label', models.CharField(editable=False, max_length=64, unique=True, verbose_name='Метка платежа (label)')),
                ('status', models.CharField(choices=[('waiting', 'Ожидает оплаты'), ('succeeded', 'Оплачен'), ('failed', 'Не оплачен')], default='waiting', max_length=12, verbose_name='Статус')),
                ('operation_id', models.CharField(blank=True, max_length=64, verbose_name='ID операции ЮMoney')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создан')),
                ('paid_at', models.DateTimeField(blank=True, null=True, verbose_name='Оплачен')),
                ('plan', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payments', to='vetoracul_app.plan', verbose_name='Тариф')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payments', to='vetoracul_app.user', verbose_name='Пользователь')),
            ],
            options={
                'verbose_name': 'Платёж',
                'verbose_name_plural': 'Платежи',
                'ordering': ['-created_at'],
            },
        ),
    ]
