# Ручная миграция: новый статус Payment 'refunded' (возврат).
# Влияет только на choices/валидацию, структура таблицы не меняется.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0011_remove_yoomoney'),
    ]

    operations = [
        migrations.AlterField(
            model_name='payment',
            name='status',
            field=models.CharField(
                choices=[('waiting', 'Ожидает оплаты'), ('succeeded', 'Оплачен'),
                         ('failed', 'Не оплачен'), ('refunded', 'Возврат')],
                default='waiting', max_length=12, verbose_name='Статус'),
        ),
    ]
