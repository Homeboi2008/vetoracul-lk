# Ручная миграция: автосписания.
# Subscription.auto_renew, Payment.purpose/subscription, модель SavedPaymentMethod.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0012_payment_status_refunded'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscription',
            name='auto_renew',
            field=models.BooleanField(default=False, help_text='Продлевать подписку автосписанием с привязанной карты.', verbose_name='Автопродление'),
        ),
        migrations.AddField(
            model_name='payment',
            name='purpose',
            field=models.CharField(choices=[('first', 'Первая оплата/продление вручную'), ('renewal', 'Автосписание')], default='first', max_length=12, verbose_name='Назначение платежа'),
        ),
        migrations.AddField(
            model_name='payment',
            name='auto_renew_requested',
            field=models.BooleanField(default=False, help_text='Пользователь отметил автопродление при оплате.', verbose_name='Запрошено автопродление'),
        ),
        migrations.AddField(
            model_name='payment',
            name='subscription',
            field=models.ForeignKey(blank=True, help_text='Подписка, к которой относится платёж (для автосписаний).', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payments', to='vetoracul_app.subscription', verbose_name='Подписка'),
        ),
        migrations.CreateModel(
            name='SavedPaymentMethod',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('payment_method_id', models.CharField(max_length=64, unique=True, verbose_name='ID способа оплаты (токен ЮKassa)')),
                ('card_brand', models.CharField(blank=True, max_length=32, verbose_name='Платёжная система')),
                ('card_last4', models.CharField(blank=True, max_length=4, verbose_name='Последние 4 цифры')),
                ('card_expiry', models.CharField(blank=True, max_length=7, verbose_name='Срок карты (ММ/ГГ)')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Привязана')),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='saved_payment_method', to='vetoracul_app.user', verbose_name='Пользователь')),
            ],
            options={
                'verbose_name': 'Привязанная карта',
                'verbose_name_plural': 'Привязанные карты',
            },
        ),
    ]
