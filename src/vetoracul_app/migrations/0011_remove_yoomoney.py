# Ручная миграция: удаление провайдера ЮMoney.
# Убираем поле Payment.provider и меняем способ оплаты по умолчанию на yookassa.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0010_payment_provider'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='payment',
            name='provider',
        ),
        migrations.AlterField(
            model_name='subscription',
            name='payment_method',
            field=models.CharField(default='yookassa', max_length=20, verbose_name='Способ оплаты'),
        ),
        migrations.AlterField(
            model_name='payment',
            name='operation_id',
            field=models.CharField(blank=True, max_length=64, verbose_name='ID платежа ЮKassa'),
        ),
    ]
