from os import environ as env

class DjangoSettings:
    ALLOWED_HOSTS = env.get("ALLOWED_HOSTS", "127.0.0.1").split("||")
    CSRF_TRUSTED_ORIGINS = env.get("CSRF_TRUSTED_ORIGINS", "http://127.0.0.1:8000").split("||")
    SECRET_KEY = env.get("SECRET_KEY", "test-secret-key")
    # Публичный базовый адрес сайта (для ссылок в письмах, например о списании)
    SITE_URL = env.get("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
    IS_PRODUCTION = int(env.get("IS_PRODUCTION", 0))
    if IS_PRODUCTION:
        STATIC_ROOT = env.get("STATIC_ROOT", "")
    else:
        STATICFILES_DIRS = env.get("STATICFILES_DIRS", []).split("||")

class DatabaseSettings:
    DATABASE_ENGINE = env.get("DATABASE_ENGINE", "django.db.backends.sqlite3")
    DATABASE_NAME = env.get("DATABASE_NAME", "db.sqlite3")
    DATABASE_USER = env.get("DATABASE_USER", None)
    DATABASE_PASSWORD = env.get("DATABASE_PASSWORD", None)
    DATABASE_HOST = env.get("DATABASE_HOST", None)
    DATABASE_PORT = int(env.get("DATABASE_PORT", 3306))
    
class EmailSettings:
    EMAIL_BACKEND = env.get('EMAIL_BACKEND')
    EMAIL_HOST = env.get('EMAIL_HOST')
    EMAIL_PORT = int(env.get('EMAIL_PORT'))
    EMAIL_HOST_USER = env.get('EMAIL_USER')
    EMAIL_HOST_PASSWORD = env.get('EMAIL_PASSWORD')
    EMAIL_USE_TLS = bool(int(env.get('EMAIL_USE_TLS')))
    EMAIL_USE_SSL = bool(int(env.get('EMAIL_USE_SSL')))
    DEFAULT_FROM_EMAIL = EMAIL_HOST_USER


class YooKassaSettings:
    """Приём оплаты подписки через ЮKassa (HTTP API счетов + вебхуки)."""
    # Идентификатор магазина (shopId) из личного кабинета ЮKassa
    SHOP_ID = env.get("YOOKASSA_SHOP_ID", "")
    # Секретный ключ интеграции из личного кабинета ЮKassa
    SECRET_KEY = env.get("YOOKASSA_SECRET_KEY", "")
    # Базовый адрес API
    API_URL = env.get("YOOKASSA_API_URL", "https://api.yookassa.ru/v3")
    # Система налогообложения для фискального чека (54-ФЗ), если требуется:
    # osn | usn_income | usn_income_outcome | patent | tax_agent | ..._income | ..._outcome
    # Пусто — не передавать, магазин возьмёт СНО из своих настроек.
    TAX_SYSTEM = env.get("YOOKASSA_TAX_SYSTEM", "")
    # Ставка НДС в позиции чека (vat_code): 1 — без НДС (УСН/патент),
    # 2 — 0%, 3 — 10%, 4 — 20%, 5 — 10/110, 6 — 20/120. По умолчанию 1.
    VAT_CODE = env.get("YOOKASSA_VAT_CODE", "1")
    # Резервный email покупателя для чека автосписания (если у юзера пустой)
    FALLBACK_RECEIPT_EMAIL = env.get("YOOKASSA_FALLBACK_RECEIPT_EMAIL", "")
    