"""Письма-предупреждения о предстоящем автосписании (прозрачность 376-ФЗ).

Отправляет письмо владельцам подписок с включённым автопродлением за N дней
до окончания срока (по умолчанию 1): сумма, дата списания, как отменить.
Отметка об отправке хранится в Subscription.renewal_notified_at и сбрасывается
при каждом продлении — письмо уходит один раз на цикл подписки.

Запуск:  python manage.py notify_upcoming_renewals [--days N]
Cron:    ежедневно утром, ЗАПУСКАТЬ ДО renew_subscriptions того же дня.
"""

from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from django.core.management.base import BaseCommand

from vetoracul_app.models import Subscription


class Command(BaseCommand):
    help = 'Отправить письма-предупреждения за N дней до автосписания.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=1,
                            help='За сколько дней предупреждать (по умолчанию 1).')

    def handle(self, *args, **opts):
        days = max(0, opts['days'])
        target_date = timezone.now().date() + timedelta(days=days)

        subs = (Subscription.objects
                .filter(is_active=True, auto_renew=True,
                        end_date=target_date, renewal_notified_at__isnull=True)
                .select_related('user', 'plan'))

        if not subs.exists():
            self.stdout.write('Нет подписок, требующих предупреждения.')
            return

        base_url = getattr(settings, 'SITE_URL', '')
        sent = 0
        for sub in subs:
            user = sub.user
            if not user.email:
                self.stderr.write(self.style.WARNING(
                    f'  #{user.pk}: нет email — письмо не отправлено'))
                continue

            subject = 'Списание за подписку ВетЭнигма завтра'
            message = (
                f'Здравствуйте, {user.get_full_name() or user.username}!\n\n'
                f'Завтра, {sub.end_date:%d.%m.%Y}, с привязанной карты будет '
                f'списано {sub.payment_amount} ₽ за продление подписки '
                f'«{sub.plan.name if sub.plan else "ВетЭнигма"}» ещё на '
                f'{sub.plan.duration_days if sub.plan else "?"} дн.\n\n'
                f'Если вы передумали — отключите автопродление или удалите '
                f'карту до конца дня: {base_url}/subscription/\n'
                f'Это можно сделать в один клик, доступ останется активен '
                f'до конца уже оплаченного периода.\n\n'
                f'С уважением,\nВетЭнигма · ИП Курындина А.С.\n'
                f'vetenigma@yandex.ru'
            )
            try:
                send_mail(subject, message, settings.DEFAULT_FROM_EMAIL,
                          [user.email])
            except Exception as e:
                self.stderr.write(self.style.ERROR(
                    f'  #{user.pk}: ошибка отправки — {e}'))
                continue

            sub.renewal_notified_at = timezone.now()
            sub.save(update_fields=['renewal_notified_at'])
            sent += 1
            self.stdout.write(self.style.SUCCESS(
                f'  {user.email}: предупреждение о списании {sub.payment_amount} ₽ '
                f'на {sub.end_date:%d.%m.%Y}'))

        self.stdout.write(f'Отправлено писем: {sent}.')
