# Ручная миграция: соответствие 376-ФЗ (автопродление подписок).
# ConsentEvent — журнал согласий/отказов; Subscription.renewal_notified_at —
# отметка об отправке письма-предупреждения о предстоящем списании.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0013_autorenew'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscription',
            name='renewal_notified_at',
            field=models.DateTimeField(blank=True, help_text='Отметка, что письмо-предупреждение об автосписании отправлено (сбрасывается при продлении).', null=True, verbose_name='Уведомлены о ближайшем списании'),
        ),
        migrations.CreateModel(
            name='ConsentEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('renew_on', 'Согласие на автопродление'), ('renew_off', 'Отказ от автопродления'), ('card_saved', 'Карта привязана'), ('card_removed', 'Карта удалена пользователем'), ('renew_auto_off', 'Автопродление снято системой')], max_length=20, verbose_name='Событие')),
                ('actor', models.CharField(choices=[('user', 'Пользователь'), ('system', 'Система'), ('admin', 'Администратор')], default='user', max_length=10, verbose_name='Источник')),
                ('detail', models.CharField(blank=True, max_length=255, verbose_name='Подробность')),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True, verbose_name='IP')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Когда')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='consent_events', to='vetoracul_app.user', verbose_name='Пользователь')),
            ],
            options={
                'verbose_name': 'Событие согласия',
                'verbose_name_plural': 'Журнал согласий и отказов',
                'ordering': ['-created_at'],
            },
        ),
    ]
