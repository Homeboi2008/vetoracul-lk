"""Планировщик автопродления подписок (автосписание с привязанной карты).

Ищет активные подписки с включённым автопродлением, у которых срок
истекает сегодня (или уже истёк, но подписка ещё активна), и создаёт
платёж-автосписание через сохранённый токен ЮKassa.

Запуск:  python manage.py renew_subscriptions
Cron:    ежедневно (лучше дважды в день), например в 09:00 и 18:00.

Правила:
- Повторно не списываем, если по подписке уже есть незавершённый
  платёж-автосписание (ожидает/ждёт подтверждения).
- Нет привязанной карты — автопродление снимается, вывод с предупреждением.
- Ответ ЮKassa сразу успешный -> подписка продлевается немедленно;
  pending/requires_confirmation -> разбирает sync_payments (cron рядом).
"""

from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from vetoracul_app.models import Subscription, Payment, SavedPaymentMethod
from vetoracul_app.payments import activate_subscription_for_payment
from vetoracul_app import yookassa


class Command(BaseCommand):
    help = 'Продлить автосписанием подписки с auto_renew, у которых срок ' \
           'истекает сегодня.'

    def add_arguments(self, parser):
        parser.add_argument('--days-ahead', type=int, default=0,
                            help='За сколько дней до окончания начинать '
                                 'списание (по умолчанию 0 — в день X).')

    def handle(self, *args, **opts):
        today = timezone.now().date()
        deadline = today + timedelta(days=max(0, opts['days_ahead']))

        subs = (Subscription.objects
                .filter(is_active=True, auto_renew=True, end_date__lte=deadline)
                .select_related('user', 'plan'))

        if not subs.exists():
            self.stdout.write('Подписок к автопродлению нет.')
            return

        for sub in subs:
            label = f'user#{sub.user_id} sub#{sub.pk} до {sub.end_date}'

            # Уже есть незавершённое автосписание по этой подписке — ждём его.
            if sub.payments.filter(
                    purpose=Payment.Purpose.RENEWAL,
                    status__in=[Payment.Status.WAITING]).exists():
                self.stdout.write(f'  {label}: уже есть ожидающий счёт — пропуск')
                continue

            spm = SavedPaymentMethod.objects.filter(user=sub.user).first()
            if spm is None:
                sub.auto_renew = False
                sub.save(update_fields=['auto_renew'])
                from vetoracul_app.payments import log_consent
                log_consent(sub.user, 'renew_auto_off', actor='system',
                            detail=f'Карта не привязана, подписка #{sub.pk}')
                self.stderr.write(self.style.WARNING(
                    f'  {label}: карта не привязана — автопродление снято'))
                continue

            plan = sub.plan
            amount = plan.price if plan else sub.payment_amount
            if not amount or Decimal(amount) <= 0:
                self.stderr.write(f'  {label}: некорректная сумма — пропуск')
                continue

            payment = Payment.objects.create(
                user=sub.user,
                plan=plan,
                subscription=sub,
                amount=amount,
                purpose=Payment.Purpose.RENEWAL,
            )
            try:
                resp = yookassa.charge_saved_payment_method(
                    payment, spm.payment_method_id)
            except yookassa.YooKassaError as e:
                payment.status = Payment.Status.FAILED
                payment.save(update_fields=['status'])
                self.stderr.write(self.style.ERROR(
                    f'  {label}: ошибка списания — {e}'))
                continue

            payment.operation_id = resp.get('id', '')[:64]
            payment.save(update_fields=['operation_id'])
            kassa_status = resp.get('status', '?')

            if yookassa.is_paid_status(kassa_status):
                if activate_subscription_for_payment(payment):
                    sub.refresh_from_db()
                    self.stdout.write(self.style.SUCCESS(
                        f'  {label}: списано {amount} ₽ -> до {sub.end_date}'))
            elif kassa_status in ('pending', 'requires_confirmation'):
                self.stdout.write(self.style.WARNING(
                    f'  {label}: счёт создан, статус "{kassa_status}" — '
                    f'дождётся подтверждения (sync_payments)'))
            else:
                payment.status = Payment.Status.FAILED
                payment.save(update_fields=['status'])
                self.stderr.write(self.style.WARNING(
                    f'  {label}: списание не удалось ("{kassa_status}")'))
