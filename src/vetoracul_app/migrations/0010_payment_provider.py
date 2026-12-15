# Ручная миграция: поле provider у Payment (yoomoney | yookassa).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0009_payment'),
    ]

    operations = [
        migrations.AddField(
            model_name='payment',
            name='provider',
            field=models.CharField(
                choices=[('yoomoney', 'ЮMoney (Quickpay)'), ('yookassa', 'ЮKassa (API)')],
                default='yoomoney', max_length=12, verbose_name='Провайдер оплаты',
            ),
        ),
    ]
