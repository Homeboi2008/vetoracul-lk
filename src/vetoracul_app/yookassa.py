"""Интеграция оплаты подписки с ЮKassa (HTTP API счетов + вебхуки).

Схема:
1. Выбор тарифа -> создание счёта через POST /payments. В metadata кладём
   label нашего Payment, в confirmation.return_url — страницу статуса.
   Полученный confirmation_url отдаём браузеру для редиректа покупателя.
2. После успешной оплаты ЮKassa шлёт вебхук (payment.succeeded /
   payment.captured) ИЛИ мы сами опрашиваем счёт при возврате покупателя.
3. Активация подписки выполняется ТОЛЬКО после того, как статус платежа
   подтверждён запросом к API (GET /payments/{id}) — данные из тела
   вебхука без проверки не принимаются. Плюс сверяется сумма и metadata.

Авторизация — HTTP Basic (shopId : secret_key). Используется только
стандартная библиотека, внешних зависимостей нет.
"""

import base64
import json
import logging
import urllib.error
import urllib.request
from decimal import Decimal

from django.conf import settings

logger = logging.getLogger(__name__)


class YooKassaError(Exception):
    pass


def _request(method, path, body=None):
    """Запрос к REST API ЮKassa с Basic-авторизацией. Возвращает dict."""
    if not settings.YOOKASSA_SHOP_ID or not settings.YOOKASSA_SECRET_KEY:
        raise YooKassaError('ЮKassa не настроена: нет shopId/secret.')

    url = f'{settings.YOOKASSA_API_URL}{path}'
    data = json.dumps(body).encode('utf-8') if body is not None else None

    auth = base64.b64encode(
        f'{settings.YOOKASSA_SHOP_ID}:{settings.YOOKASSA_SECRET_KEY}'.encode()
    ).decode()

    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Authorization', f'Basic {auth}')
    req.add_header('Content-Type', 'application/json')
    # Заголовок называется именно «Idempotence-Key» (не Idempotency-Key!) и
    # обязателен для POST /payments; для GET не нужен.
    if method == 'POST':
        import uuid as _uuid
        req.add_header('Idempotence-Key', str(_uuid.uuid4()))

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')
        logger.error('ЮKassa API %s %s -> HTTP %s: %s', method, path, e.code, detail)
        raise YooKassaError(f'HTTP {e.code}: {detail}') from e
    except urllib.error.URLError as e:
        logger.error('ЮKassa API %s %s недоступна: %s', method, path, e.reason)
        raise YooKassaError(f'сеть: {e.reason}') from e


def build_receipt(payment, customer_email):
    """Кассовый чек (54-ФЗ) для тела POST /payments.

    ЮKassa требует receipt, если у магазина включена фискализация (в
    тестовом магазине включена по умолчанию). Без него создание платежа
    падает с 'Receipt is missing or illegal'.
    """
    title = f'Подписка ВетЭнигма: {payment.plan.name}' if payment.plan else 'Подписка ВетЭнигма'
    try:
        vat_code = int(getattr(settings, 'YOOKASSA_VAT_CODE', '') or 1)
    except (TypeError, ValueError):
        vat_code = 1
    receipt = {
        'customer': {'email': customer_email},
        'items': [{
            'description': title[:128],
            'amount': {'value': f'{payment.amount:.2f}', 'currency': 'RUB'},
            'quantity': '1.00',
            'payment_mode': 'full_prepayment',   # полная предоплата
            'payment_subject': 'service',        # услуга
            'vat_code': vat_code,                # 1 — без НДС (УСН), см. настройки
        }],
    }
    tax = getattr(settings, 'YOOKASSA_TAX_SYSTEM', '')
    if tax:
        receipt['tax_system'] = tax
    return receipt


def create_payment(payment, return_url, customer_email, save_payment_method=False):
    """Создаёт счёт в ЮKassa. Возвращает ответ API (dict) с confirmation.url.

    payment — объект модели Payment.
    save_payment_method=True — предложить покупателю сохранить карту для
    автосписаний (флажок на платёжной форме); токен придёт в объекте
    успешного платежа (payment_method.id).
    """
    body = {
        'amount': {'value': f'{payment.amount:.2f}', 'currency': 'RUB'},
        'capture': True,
        'confirmation': {
            'type': 'redirect',
            'return_url': return_url,
        },
        'description': f'Подписка ВетЭнигма: {payment.plan.name if payment.plan else ""}'.strip(),
        'metadata': {'label': payment.label},
        'receipt': build_receipt(payment, customer_email),
    }
    if save_payment_method:
        body['save_payment_method'] = True
    return _request('POST', '/payments', body)


def charge_saved_payment_method(payment, payment_method_id):
    """Автосписание по сохранённому способу оплаты (без участия покупателя).

    Такой платёж может завершиться не сразу (например, требование 3DS) —
    тогда статус будет requires_confirmation, его разберёт sync_payments.
    """
    body = {
        'amount': {'value': f'{payment.amount:.2f}', 'currency': 'RUB'},
        'capture': True,
        'payment_method_id': payment_method_id,
        'description': f'ВетЭнигма: автопродление подписки'.strip(),
        'metadata': {'label': payment.label},
        'receipt': build_receipt(
            payment, payment.user.email or settings.YOOKASSA_FALLBACK_RECEIPT_EMAIL
        ),
    }
    return _request('POST', '/payments', body)


def extract_saved_method(obj):
    """Достаёт из успешного платежа данные сохранённого способа оплаты.

    Возвращает dict {payment_method_id, card_brand, card_last4, card_expiry}
    или None, если способ оплаты не сохранён (у несохранённого метода ЮKassa
    нет поля id). Тип метода не фильтруем строго: в тестовом окружении он
    может отличаться от боевого, а для автосписаний важен именно id.
    """
    pm = obj.get('payment_method') or {}
    pm_id = pm.get('id')
    if not pm_id:
        return None
    card = pm.get('card') or {}
    return {
        'payment_method_id': pm_id,
        'card_brand': card.get('card_type', pm.get('type', '')),
        'card_last4': card.get('last4', ''),
        'card_expiry': card.get('expiry', ''),
    }


def get_payment(payment_id):
    """Получает счёт из ЮKassa по id (для подтверждения статуса)."""
    return _request('GET', f'/payments/{payment_id}')


def delete_payment_method(payment_method_id):
    """Удаляет привязанный способ оплаты в ЮKassa (best-effort).

    Для части токенов, полученных через save_payment_method при платеже,
    API может отказать — это не критично: токен удаляется у нас и
    планировщик перестанет его использовать в любом случае.
    """
    return _request('DELETE', f'/payment_methods/{payment_method_id}')


# ---------------------------------------------------------------------------
# Разбор вебхука
# ---------------------------------------------------------------------------

def extract_event_payment(request):
    """Из POST-тела вебхука ЮKassa возвращает (event_type, obj_dict) или None."""
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
    obj = payload.get('object')
    if not isinstance(obj, dict):
        return None
    return payload.get('type'), obj


def is_paid_status(status):
    return status in ('succeeded', 'captured')


def amount_matches(obj, payment):
    """Сумма из ответа ЮKassa равна стоимости счёта (или больше)."""
    try:
        value = Decimal(str(obj['amount']['value']))
    except (KeyError, TypeError, ArithmeticError):
        return False
    return value >= payment.amount


def refunded_amount(obj):
    """Сумма успешно проведённых возвратов по объекту платежа ЮKassa."""
    total = Decimal('0')
    for r in (obj.get('refunds') or []):
        if r.get('status') == 'succeeded':
            try:
                total += Decimal(str(r['amount']['value']))
            except (KeyError, TypeError, ArithmeticError):
                continue
    return total


def is_fully_refunded(obj, payment):
    """По платежу проведён возврат на всю сумму (или больше)."""
    return refunded_amount(obj) >= payment.amount
