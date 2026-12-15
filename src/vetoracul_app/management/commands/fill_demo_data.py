"""Заполнение базы демонстрационными данными для ручной проверки подписки.

Запуск:  python manage.py fill_demo_data
Откат:   python manage.py fill_demo_data --clear

Создаёт пользователей, покрывающих все сценарии доступа, и питомцев для них.
Все пароли — DEMO_PASSWORD (по умолчанию demo_pass_123). Тарифы берутся те,
что уже есть в БД (создаются миграцией 0008); если их нет — команда создаст.

ВНИМАНИЕ: только для разработки/тестового окружения. Не запускать на бою.
"""

from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from vetoracul_app.models import User, Pet, Plan, Subscription


DEMO_TAG = 'demo'          # признак в email, чтобы можно было вычистить
DEFAULT_PASSWORD = 'demo_pass_123'


class Command(BaseCommand):
    help = 'Создать демонстрационных пользователей и питомцев для проверки подписки.'

    def add_arguments(self, parser):
        parser.add_argument('--clear', action='store_true',
                            help='Удалить ранее созданные демо-данные и выйти.')
        parser.add_argument('--password', default=DEFAULT_PASSWORD,
                            help='Пароль для всех демо-аккаунтов.')

    # --- удаление ---
    def handle_clear(self):
        pets = Pet.objects.filter(owner__email__endswith=f'@{DEMO_TAG}.test')
        n_pets = pets.count()
        pets.delete()
        subs = Subscription.objects.filter(user__email__endswith=f'@{DEMO_TAG}.test')
        n_subs = subs.count()
        subs.delete()
        users = User.objects.filter(email__endswith=f'@{DEMO_TAG}.test')
        n_users = users.count()
        users.delete()
        self.stdout.write(self.style.SUCCESS(
            f'Удалено: пользователи={n_users}, питомцы={n_pets}, подписки={n_subs}.'))

    # --- создание ---
    def _make_user(self, username, first, last, role, password):
        email = f'{username}@{DEMO_TAG}.test'
        u = User.objects.filter(username=username).first()
        if u:
            return u
        u = User(username=username, email=email, role=role,
                 first_name=first, last_name=last)
        u.set_password(password)
        u.save()
        return u

    def _make_pet(self, owner, name, kind):
        if Pet.objects.filter(owner=owner, name=name).exists():
            return
        Pet.objects.create(owner=owner, name=name, animal_type=kind,
                           gender='M', weight=Decimal('5.00'))

    def handle(self, *args, **opts):
        if opts['clear']:
            self.handle_clear()
            return

        password = opts['password']
        now = timezone.now()
        today = now.date()

        # Тарифы (на случай, если миграция 0008 ещё не применялась).
        plan_month, _ = Plan.objects.get_or_create(
            name='1 месяц',
            defaults={'duration_days': 30, 'price': Decimal('299.00'), 'sort_order': 1})

        report = []

        # 1) Новый пользователь — триал ещё НЕ активирован.
        u = self._make_user('newbie', 'Нов', 'Чок', 'user', password)
        self._make_pet(u, 'Барсик', 'Кот')
        report.append(('newbie', 'нет подписки, триал доступен (попросит активировать)'))

        # 2) Пользователь на активном пробном периоде.
        u = self._make_user('trialer', 'Три', 'Аль', 'user', password)
        if u.can_start_trial:
            u.start_trial()
        self._make_pet(u, 'Мурка', 'Кошка')
        report.append(('trialer', f'пробный период активен до {u.trial_ends_at:%d.%m.%Y}'))

        # 3) Пользователь с активной платной подпиской.
        u = self._make_user('payer', 'Пла', 'Тельщиков', 'user', password)
        if not u.subscriptions.filter(is_active=True, end_date__gte=today).exists():
            Subscription.objects.create(
                user=u, plan=plan_month, start_date=today,
                end_date=today + timedelta(days=30), is_active=True,
                status=Subscription.Status.ACTIVE,
                payment_amount=plan_month.price, payment_method='yookassa')
        self._make_pet(u, 'Рекс', 'Пёс')
        report.append(('payer', 'активная платная подписка (всё открыто)'))

        # 4) Пользователь с ИСТЁКШЕЙ подпиской — доступ заблокирован, данные целы.
        u = self._make_user('expired', 'Ист', 'ёкшин', 'user', password)
        if not u.subscriptions.exists():
            Subscription.objects.create(
                user=u, plan=plan_month, start_date=today - timedelta(days=60),
                end_date=today - timedelta(days=1), is_active=False,
                status=Subscription.Status.EXPIRED,
                payment_amount=plan_month.price, payment_method='yookassa')
        self._make_pet(u, 'Хома', 'Хомяк')  # должен сохраниться, но быть недоступен
        report.append(('expired', 'подписка истекла → блокировка, питомец сохранён'))

        # 5) Ветеринар — доступ всегда открыт.
        u = self._make_user('vetdoc', 'Вет', 'Еринар', 'vet', password)
        report.append(('vetdoc', 'ветеринар (доступ без подписки)'))

        self.stdout.write(self.style.SUCCESS('\nГотово. Демо-аккаунты (пароль: %s):' % password))
        for login, desc in report:
            self.stdout.write(f'  • {login:10} — {desc}')
        self.stdout.write(self.style.WARNING(
            '\nОчистка: python manage.py fill_demo_data --clear'))
