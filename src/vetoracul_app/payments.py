"""Бизнес-логика применения оплаченного платежа к подписке пользователя.

Модуль не зависит от конкретной платёжной системы: здесь только правило
«оплаченный Payment -> активная/продлённая Subscription». Вызывается из
вебхука ЮKassa и из страницы статуса после подтверждения оплаты через API.
"""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


def log_consent(user, action, actor='user', detail='', request=None):
    """Записывает событие согласия/отказа в неизменяемый журнал (376-ФЗ)."""
    from .models import ConsentEvent
    ip = None
    if request is not None:
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        ip = xff.split(',')[0].strip() if xff else request.META.get('REMOTE_ADDR')
    try:
        ConsentEvent.objects.create(
            user=user, action=action, actor=actor, detail=detail[:255], ip_address=ip
        )
    except Exception:
        # Журнал не должен ронять бизнес-операцию, но терять его нельзя — пишем лог.
        logger.exception('Не удалось записать событие согласия %s для #%s',
                         action, getattr(user, 'pk', None))


def activate_subscription_for_payment(payment):
    """Активирует/продлевает подписку пользователя за оплаченный платёж.

    Идемпотентно: повторные вызовы для уже засчитанного платежа ничего не
    делают (проверка под блокировкой строки — против гонки при повторной
    доставке вебхука). Вызывать только когда факт оплаты подтверждён
    авторитетным источником (ответ API ЮKassa), а не телом вебхука.
    """
    from .models import Subscription

    if payment.status != payment.Status.WAITING:
        # Уже обработан (succeeded/failed) — выходим без действий.
        return False

    if not payment.plan:
        logger.error('Платёж %s: тариф удалён, активировать нечего.', payment.label)
        return False

    with transaction.atomic():
        locked = type(payment).objects.select_for_update().get(pk=payment.pk)
        if locked.status != locked.Status.WAITING:
            return False

        user = locked.user
        today = timezone.now().date()
        duration = locked.plan.duration_days

        # Целевая подписка: та, к которой привязан платёж (актосписание),
        # иначе — любая активная, иначе — новая. Это позволяет позднему
        # подтверждению автосписания продлить именно ту подписку, даже
        # если она формально уже истекла за время ожидания.
        active_sub = locked.subscription
        if active_sub is None or active_sub.user_id != user.pk:
            active_sub = user.subscriptions.filter(
                is_active=True, end_date__gte=today
            ).order_by('-end_date').first()

        if active_sub:
            # Продление: отсчёт от конца текущей активной подписки,
            # но не из прошлого (если срок уже просрочен — от сегодняшнего дня).
            base = max(active_sub.end_date, today)
            active_sub.end_date = base + timedelta(days=duration)
            active_sub.plan = locked.plan
            active_sub.payment_amount = locked.amount
            active_sub.payment_method = 'yookassa'
            active_sub.payment_id = locked.operation_id or str(locked.label)
            # Позднее подтверждение автосписания может застать подписку уже
            # истёкшей — возвращаем её в активное состояние.
            active_sub.is_active = True
            active_sub.status = Subscription.Status.ACTIVE
            # Новый цикл подписки — разрешение на письмо-предупреждение снова.
            active_sub.renewal_notified_at = None
            active_sub.save()
            target_sub = active_sub
        else:
            target_sub = Subscription.objects.create(
                user=user,
                plan=locked.plan,
                start_date=today,
                end_date=today + timedelta(days=duration),
                is_active=True,
                status=Subscription.Status.ACTIVE,
                payment_amount=locked.amount,
                payment_method='yookassa',
                payment_id=locked.operation_id or str(locked.label),
            )

        # Привязываем платёж к подписке (для истории и автосписаний).
        if locked.subscription_id != target_sub.pk:
            locked.subscription = target_sub
            locked.save(update_fields=['subscription'])

        locked.status = locked.Status.SUCCEEDED
        locked.paid_at = timezone.now()
        locked.save(update_fields=['status', 'paid_at'])

    # После успеха: сохранить/привязать карту, если платёж её сохранил.
    card_stored = _store_saved_card(locked)

    # Намерение пользователя на автопродление уважаем всегда, когда есть чем
    # платить: токен из этого платежа ИЛИ ранее сохранённая карта.
    if locked.auto_renew_requested and locked.subscription_id:
        from .models import Subscription, SavedPaymentMethod
        has_card = card_stored or SavedPaymentMethod.objects.filter(
            user_id=locked.user_id).exists()
        if has_card:
            Subscription.objects.filter(pk=locked.subscription_id).update(auto_renew=True)
            log_consent(user, 'renew_on', actor='user',
                        detail=f'Чекбокс при оплате, платёж {locked.label}')
        else:
            logger.warning(
                'Платёж %s: пользователь просил автопродление, но токен карты '
                'не получен (сохранение карты не подтверждено на форме ЮKassa) — '
                'автопродление НЕ включено.', locked.label)

    logger.info('Платёж %s: подписка пользователя #%s активирована/продлена.',
                locked.label, user.pk)
    return True


def _store_saved_card(payment):
    """Если объект платежа ЮKassa содержит сохранённую карту — запоминаем
    токен (SavedPaymentMethod), чтобы потом продлевать автосписанием.
    Возвращает True, если токен сохранён/обновлён."""
    from .models import SavedPaymentMethod
    from . import yookassa

    if not payment.operation_id:
        return False
    try:
        obj = yookassa.get_payment(payment.operation_id)
    except yookassa.YooKassaError:
        return False
    data = yookassa.extract_saved_method(obj)
    if not data:
        # Диагностика: без id сохранённого метода автосписание невозможно —
        # пишем, что вернула ЮKassa, чтобы причина была видна в логах.
        logger.warning(
            'Платёж %s: сохранённый способ оплаты не найден в ответе API. '
            'status=%s, payment_method=%r',
            payment.label, obj.get('status'), obj.get('payment_method'),
        )
        return False
    spm, created = SavedPaymentMethod.objects.update_or_create(
        user=payment.user,
        defaults={
            'payment_method_id': data['payment_method_id'],
            'card_brand': data['card_brand'],
            'card_last4': data['card_last4'],
            'card_expiry': data['card_expiry'],
        },
    )
    logger.info('Пользователь #%s: карта %s •••• %s %s.',
                payment.user_id, spm.card_brand or '?', spm.card_last4 or '****',
                'привязана' if created else 'обновлена')
    if created:
        log_consent(payment.user, 'card_saved', actor='system',
                    detail=f'{spm.card_brand} •••• {spm.card_last4}, платёж {payment.label}')
    return True


def attach_card_after_success(payment):
    """Догоняет привязку карты для уже SUCCEEDED платежа.

    Ситуация: платёж прошёл до починки извлечения токена (или токен не
    сохранился по иной причине). Повторно спрашивает API, сохраняет карту и,
    если пользователь просил автопродление, включает его. Идемпотентно.

    ВАЖНО (376-ФЗ): догон НЕ должен перепривязывать карту после того, как
    пользователь сознательно отказался — удалил карту или выключил
    автопродление. Флаг auto_renew_requested на платеже — исторический факт
    момента оплаты, он не отменяется последующим отказом. Поэтому сверяемся
    с журналом согласий: любой отказ ПОСЛЕ даты платежа блокирует догон.
    """
    if payment.status != payment.Status.SUCCEEDED or not payment.operation_id:
        return False
    from .models import ConsentEvent
    refused = ConsentEvent.objects.filter(
        user_id=payment.user_id,
        action__in=('card_removed', 'renew_off'),
        created_at__gt=payment.paid_at or payment.created_at,
    ).exists()
    if refused:
        # Отказ пользователя перевешивает старую галочку при оплате.
        return False
    card_stored = _store_saved_card(payment)
    if not card_stored:
        return False
    if payment.auto_renew_requested and payment.subscription_id:
        from .models import Subscription
        Subscription.objects.filter(pk=payment.subscription_id).update(auto_renew=True)
    return True


def register_refund(payment, revoke_access=False):
    """Фиксирует возврат платежа.

    Всегда: платёж помечается статусом REFUNDED.
    Если revoke_access=True: из end_date подписки, выданной этим платежом,
    вычитается купленный период (не раньше сегодняшнего дня); если срок
    истёк — подписка деактивируется. Данные пользователя не удаляются.
    Идемпотентно для уже помеченных платежей.
    """
    from .models import Subscription

    if payment.status == payment.Status.REFUNDED:
        return False

    with transaction.atomic():
        locked = type(payment).objects.select_for_update().get(pk=payment.pk)
        if locked.status == locked.Status.REFUNDED:
            return False
        locked.status = locked.Status.REFUNDED
        locked.save(update_fields=['status'])

        if not revoke_access:
            return True

        # Ищем подписку, продлённую именно этим платежом (payment_id пишется
        # при активации = id платежа ЮKassa или label).
        marker = locked.operation_id or str(locked.label)
        sub = Subscription.objects.filter(
            user_id=locked.user_id, payment_id=marker
        ).order_by('-end_date').first()
        if sub is None:
            return True

        today = timezone.now().date()
        duration = locked.plan.duration_days if locked.plan else 0
        new_end = max(sub.end_date - timedelta(days=duration), today - timedelta(days=1))
        sub.end_date = new_end
        if sub.end_date < today:
            sub.is_active = False
            sub.status = Subscription.Status.EXPIRED
        sub.save()

    logger.info('Платёж %s: оформлен возврат (revoke=%s).', locked.label, revoke_access)
    return True
