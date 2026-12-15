"""Синхронизация статусов платежей с API ЮKassa.

Назначения:
1. Разработка без вебхуков (localhost): после тестовой оплаты запустить
   команду — она сама спросит ЮKassa и активирует подписку.
2. Продакшн: страховка на случай потери/задержки HTTP-уведомлений +
   отслеживание возвратов. Рекомендуется cron каждые 5 минут БЕЗ --revoke
   (возвраты только помечаются; доступ режет решение оператора или вебхук).

Запуск:  python manage.py sync_payments [--revoke]

--revoke: при полностью возвращённом платеже вычитать купленный период из
          подписки (данные не удаляются, блокируется только доступ).
"""

from django.core.management.base import BaseCommand

from vetoracul_app.models import Payment
from vetoracul_app.payments import (
    activate_subscription_for_payment, register_refund,
)
from vetoracul_app import yookassa


class Command(BaseCommand):
    help = 'Опросить API ЮKassa по платежам: активировать подтверждённые ' \
           'оплаты и фиксировать возвраты.'

    def add_arguments(self, parser):
        parser.add_argument('--revoke', action='store_true',
                            help='При полном возврате отзывать подписку '
                                 '(вычесть купленный период).')

    def handle(self, *args, **opts):
        revoke = opts['revoke']

        # Ожидающие: возможно, оплатили, а уведомление не дошло.
        pending = Payment.objects.filter(
            status=Payment.Status.WAITING
        ).exclude(operation_id='')
        # Оплаченные: возможен возврат (refund), о котором мы не знаем.
        paid = Payment.objects.filter(status=Payment.Status.SUCCEEDED)

        targets = list(pending) + list(paid)
        if not targets:
            self.stdout.write('Нет платежей для проверки.')
            return

        for payment in targets:
            try:
                obj = yookassa.get_payment(payment.operation_id)
            except yookassa.YooKassaError as e:
                self.stderr.write(f'  {payment.label}: ошибка API — {e}')
                continue

            status = obj.get('status', '?')

            # 1) Оплата подтверждена -> активируем подписку.
            if payment.status == Payment.Status.WAITING:
                if yookassa.is_paid_status(status) and yookassa.amount_matches(obj, payment):
                    if activate_subscription_for_payment(payment):
                        self.stdout.write(self.style.SUCCESS(
                            f'  {payment.label}: статус "{status}" -> подписка активирована'))
                elif status == 'canceled':
                    # Точно закрытый счёт (истёк/отменён) -> неоплачен.
                    payment.status = Payment.Status.FAILED
                    payment.save(update_fields=['status'])
                    self.stdout.write(self.style.WARNING(
                        f'  {payment.label}: в API статус "canceled" -> помечен неоплаченным'))
                elif (status == 'requires_confirmation'
                        and payment.purpose == Payment.Purpose.RENEWAL):
                    # Автосписание без покупателя подтвердить некому —
                    # закрываем, планировщик повторит позже/уведомим иначе.
                    payment.status = Payment.Status.FAILED
                    payment.save(update_fields=['status'])
                    self.stdout.write(self.style.WARNING(
                        f'  {payment.label}: автосписание требует подтверждения '
                        f'(3DS) -> помечен неоплаченным'))
                else:
                    self.stdout.write(self.style.WARNING(
                        f'  {payment.label}: в API статус "{status}" — ждём'))
                continue

            # 2) Платёж числится оплаченным: проверяем возвраты.
            refunded = yookassa.refunded_amount(obj)
            if refunded <= 0:
                # Возвратов нет. Догоняем привязку карты, если пользователь
                # просил автопродление, но карта не сохранилась (например,
                # платёж прошёл до починки извлечения токена). Идемпотентно.
                if (payment.auto_renew_requested and payment.purpose == Payment.Purpose.FIRST):
                    from vetoracul_app.models import SavedPaymentMethod
                    if not SavedPaymentMethod.objects.filter(user_id=payment.user_id).exists():
                        from vetoracul_app.payments import attach_card_after_success
                        if attach_card_after_success(payment):
                            self.stdout.write(self.style.SUCCESS(
                                f'  {payment.label}: карта допривязана, '
                                f'автопродление включено'))
                continue

            if yookassa.is_fully_refunded(obj, payment):
                changed = register_refund(payment, revoke_access=revoke)
                note = 'доступ отозван' if (changed and revoke) else \
                       ('помечен как возврат' if changed else 'уже учтён')
                self.stdout.write(self.style.WARNING(
                    f'  {payment.label}: возврат {refunded} ₽ -> {note}'))
            else:
                self.stdout.write(self.style.WARNING(
                    f'  {payment.label}: частичный возврат {refunded} ₽ — '
                    f'решите вручную (админка -> Платежи)'))
