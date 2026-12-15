import random
import string
import uuid
from datetime import timedelta
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator
from django.contrib.auth.models import AbstractUser, Group, Permission
from django.contrib.auth import get_user_model


class User(AbstractUser):
    """Расширенная модель пользователя с ролями и контактными данными."""
    ROLE_CHOICES = (
        ('user', 'Пользователь'),
        ('vet', 'Ветеринар'),
    )

    groups = models.ManyToManyField(
        Group,
        related_name='custom_user_set',
        blank=True,
        verbose_name='groups',
        help_text='The groups this user belongs to.',
    )
    user_permissions = models.ManyToManyField(
        Permission,
        related_name='custom_user_set',
        blank=True,
        verbose_name='user permissions',
        help_text='Specific permissions for this user.',
    )
    middle_name = models.CharField(
        max_length=150,
        null=True,
        blank=True,
        verbose_name='Отчество'
    )

    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
        default='user',
        verbose_name='Роль'
    )
    phone = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Номер телефона'
    )
    city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Город проживания'
    )
    
    photo = models.ImageField(
        upload_to='users/%Y/%m/%d/',
        blank=True, null=True,
        verbose_name='Фото профиля'
    )

    # Настройки уведомлений
    notify_email = models.BooleanField(default=True, verbose_name='Получать уведомления на почту')
    notify_appointments = models.BooleanField(default=True, verbose_name='Записи на приём')
    notify_vaccinations = models.BooleanField(default=True, verbose_name='Напоминания о вакцинации')
    notify_urgent = models.BooleanField(default=True, verbose_name='Срочные случаи')
    notify_news = models.BooleanField(default=False, verbose_name='СНовости и обновления')

    # --- Пробный период (1 раз на аккаунт, без обязательной оплаты) ---
    TRIAL_DAYS = 7

    trial_started_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Пробный период начат',
        help_text='Заполняется один раз при активации пробного периода.'
    )
    trial_ends_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Пробный период до'
    )

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def get_full_name(self):
        """ФИО: Фамилия Имя Отчество."""
        parts = [self.last_name, self.first_name, self.middle_name]
        full = ' '.join(p for p in parts if p)
        return full.strip() or self.username

    def __str__(self):
        return self.get_full_name() or self.username

    # --- Пробный период / подписка: единая логика доступа ---
    @property
    def is_on_trial(self):
        """Активен ли сейчас пробный период."""
        if not self.trial_ends_at:
            return False
        return timezone.now() < self.trial_ends_at

    @property
    def can_start_trial(self):
        """Можно ли активировать пробный период (только 1 раз на аккаунт)."""
        return self.role == 'user' and self.trial_started_at is None

    def start_trial(self):
        """Однократно запускает пробный период на TRIAL_DAYS дней.
        Повторный вызов не продлевает — метод идемпотентен."""
        if not self.can_start_trial:
            return False
        now = timezone.now()
        self.trial_started_at = now
        self.trial_ends_at = now + timedelta(days=self.TRIAL_DAYS)
        self.save(update_fields=['trial_started_at', 'trial_ends_at'])
        return True

    def trial_days_left(self):
        if not self.is_on_trial:
            return 0
        delta = self.trial_ends_at - timezone.now()
        return max(0, (delta.days + (1 if delta.seconds else 0)))

    def has_active_subscription(self):
        """Есть ли у пользователя доступ: активная платная подписка ИЛИ
        действующий пробный период. Ветеринары доступ имеют всегда."""
        if self.role == 'vet':
            return True
        if self.is_on_trial:
            return True
        return self.subscriptions.filter(
            is_active=True,
            end_date__gte=timezone.now().date()
        ).exists()

    def access_status(self):
        """Краткое состояние доступа для отображения в интерфейсе.
        Возвращает dict с ключами kind/title/days_left."""
        if self.role == 'vet':
            return {'kind': 'vet', 'title': 'Ветеринар', 'days_left': None}
        paid = self.subscriptions.filter(
            is_active=True, end_date__gte=timezone.now().date()
        ).order_by('-end_date').first()
        if paid:
            return {
                'kind': 'paid',
                'title': f'Подписка до {paid.end_date.strftime("%d.%m.%Y")}',
                'days_left': paid.days_left,
            }
        if self.is_on_trial:
            return {
                'kind': 'trial',
                'title': f'Пробный период ({self.trial_days_left()} дн. осталось)',
                'days_left': self.trial_days_left(),
            }
        if self.trial_started_at is not None:
            return {'kind': 'expired', 'title': 'Подписка истекла', 'days_left': 0}
        return {'kind': 'none', 'title': 'Пробный период не активирован', 'days_left': None}
        
    def can_email(self, topic=None):
        """Можно ли отправлять пользователю email.
        topic: None | 'appointments' | 'vaccinations' | 'urgent' | 'news'."""
        if not self.email or not self.notify_email:
            return False
        if topic == 'appointments' and not self.notify_appointments:
            return False
        if topic == 'vaccinations' and not self.notify_vaccinations:
            return False
        if topic == 'urgent' and not self.notify_urgent:
            return False
        return True


class Pet(models.Model):
    GENDER_CHOICES = (
        ('M', 'Мужской'),
        ('F', 'Женский'),
    )

    class HealthStatus(models.TextChoices):
        HEALTHY = 'healthy', 'Здоров'
        OBSERVATION = 'observation', 'Под наблюдением'
        TREATMENT = 'treatment', 'На лечении'
        RECOVERY = 'recovery', 'Восстановление'
        CHRONIC = 'chronic', 'Хроническое заболевание'
        CRITICAL = 'critical', 'Критическое состояние'
        QUARANTINE = 'quarantine', 'Карантин'

    owner = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='pets', verbose_name='Владелец'
    )
    co_owners = models.ManyToManyField(
        User,
        through='PetCoOwner',
        related_name='co_owned_pets',
        blank=True,
        verbose_name='Совладельцы'
    )
    name = models.CharField(max_length=100, verbose_name='Кличка')
    animal_type = models.CharField(max_length=50, verbose_name='Вид животного')

    # --- НОВОЕ ---
    breed = models.CharField(
        max_length=100, blank=True,
        verbose_name='Порода'
    )
    photo = models.ImageField(
        upload_to='pets/%Y/%m/%d/',
        blank=True, null=True,
        verbose_name='Фото'
    )
    health_status = models.CharField(
        max_length=20,
        choices=HealthStatus.choices,
        default=HealthStatus.HEALTHY,
        verbose_name='Состояние здоровья'
    )
    
    notes = models.TextField(
        null=True,
        blank=True,
        verbose_name='Особые заметки'
    )

    gender = models.CharField(max_length=1, choices=GENDER_CHOICES, verbose_name='Пол')
    birth_date = models.DateField(null=True, blank=True, verbose_name='Дата рождения')
    weight = models.DecimalField(
        max_digits=5, decimal_places=2,
        validators=[MinValueValidator(0)],
        verbose_name='Вес (кг)'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата обновления')

    class Meta:
        verbose_name = 'Питомец'
        verbose_name_plural = 'Питомцы'
        ordering = ['name']

    def __str__(self):
        return f'{self.name} (владелец: {self.owner.get_full_name()})'

        # --- Права доступа ---
    def is_owner(self, user):
        return user.is_authenticated and self.owner_id == user.id

    def is_co_owner(self, user):
        if not user.is_authenticated:
            return False
        return self.co_owner_links.filter(user=user).exists()

    def co_owner_access_level(self, user):
        """Возвращает 'read' / 'write' / None."""
        if not user.is_authenticated:
            return None
        link = self.co_owner_links.filter(user=user).first()
        return link.access_level if link else None

    def can_view(self, user):
        if not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:      # ← добавлено
            return True
        if self.is_owner(user) or self.is_co_owner(user):
            return True
        if user.role == 'vet':
            return self.vet_accesses.filter(vet=user).exists()
        return False


    def can_edit(self, user):
        if not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:      # ← добавлено
            return True
        if self.is_owner(user):
            return True
        if self.co_owner_links.filter(user=user, access_level=PetCoOwner.AccessLevel.WRITE).exists():
            return True
        if user.role == 'vet':
            return self.vet_accesses.filter(
                vet=user, access_level__in=('edit', 'add')
            ).exists()
        return False


    def can_add(self, user):
        if not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:      # ← добавлено
            return True
        if self.is_owner(user):
            return True
        if self.co_owner_links.filter(user=user, access_level=PetCoOwner.AccessLevel.WRITE).exists():
            return True
        if user.role == 'vet':
            return self.vet_accesses.filter(vet=user, access_level='add').exists()
        return False


    def can_delete(self, user):
        if not user.is_authenticated:
            return False
        if user.is_staff or user.is_superuser:      # ← добавлено
            return True
        return self.is_owner(user)
    
    @property
    def age(self):
        if self.birth_date:
            today = timezone.now().date()
            age = today.year - self.birth_date.year
            if (today.month, today.day) < (self.birth_date.month, self.birth_date.day):
                age -= 1
            return age
        return None

    @property
    def current_diagnosis(self):
        last = self.diagnoses.order_by('-date').first()
        return last.diagnosis_text if last else None

    # --- НОВОЕ: css-класс для бейджа состояния ---
    @property
    def health_status_class(self):
        return {
            'healthy': 'status-active',
            'observation': 'status-warning',
            'treatment': 'status-treatment',
            'recovery': 'status-recovery',
            'chronic': 'status-chronic',
            'critical': 'status-critical',
            'quarantine': 'status-inactive',
        }.get(self.health_status, 'status-active')


class Diagnosis(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Активный'
        IMPROVING = 'improving', 'Улучшается'
        STABLE = 'stable', 'Стабильный'
        WORSENING = 'worsening', 'Ухудшается'
        RESOLVED = 'resolved', 'Излечен'
        REMISSION = 'remission', 'Ремиссия'
        CHRONIC = 'chronic', 'Хронический'
        RECURRING = 'recurring', 'Рецидивирующий'
        SUSPECT = 'suspect', 'Под вопросом'
        INACTIVE = 'inactive', 'Неактивный'

    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name='diagnoses',
        verbose_name='Питомец'
    )
    diagnosis_text = models.TextField(
        verbose_name='Диагноз'
    )
    treatment = models.TextField(
        blank=True,
        verbose_name='Прописанное лечение'
    )
    date = models.DateField(
        default=timezone.now,
        verbose_name='Дата постановки диагноза'
    )
    vet = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        limit_choices_to={'role': 'vet'},
        verbose_name='Ветеринар, поставивший диагноз'
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        verbose_name='Статус'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания записи'
    )

    class Meta:
        verbose_name = 'Диагноз'
        verbose_name_plural = 'Диагнозы'
        ordering = ['-date']

    def __str__(self):
        return f'{self.pet.name}: {self.diagnosis_text[:30]}... ({self.date})'
    

class Folder(models.Model):
    """
    Папка для организации документов в личном кабинете пользователя.
    Поддерживает вложенность через self-FK.
    """
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='folders',
        verbose_name='Владелец'
    )
    name = models.CharField(max_length=200, verbose_name='Название папки')
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='children',
        verbose_name='Родительская папка'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Дата обновления')

    class Meta:
        verbose_name = 'Папка'
        verbose_name_plural = 'Папки'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'parent', 'name'],
                name='unique_folder_per_parent'
            )
        ]

    def __str__(self):
        return self.name

    @property
    def is_root(self):
        return self.parent is None


class Document(models.Model):
    """Модель загруженного документа, привязанного к питомцу."""
    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name='documents',
        verbose_name='Питомец'
    )
    folder = models.ForeignKey(
        Folder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='documents',
        verbose_name='Папка'
    )
    file = models.FileField(upload_to='documents/%Y/%m/%d/', verbose_name='Файл')
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='uploaded_documents',
        verbose_name='Кем загружен'
    )
    date = models.DateField(verbose_name='Дата документа')
    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата загрузки')
    title = models.CharField(max_length=255, blank=True, verbose_name='Название')
    description = models.TextField(blank=True, verbose_name='Описание')

    is_deleted = models.BooleanField(default=False, verbose_name='Удалён', db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name='Дата удаления')
    
    share_token = models.UUIDField(
        null=True, blank=True, unique=True, db_index=True,
        verbose_name='Токен публичной ссылки'
    )
    is_public = models.BooleanField(default=False, verbose_name='Публичный доступ')

    class Meta:
        verbose_name = 'Документ'
        verbose_name_plural = 'Документы'
        ordering = ['date']

    def __str__(self):
        return f'Документ от {self.date} для {self.pet.name}'

    def soft_delete(self):
        """Помечает документ удалённым, не удаляя файл с диска."""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        self.save(update_fields=['is_deleted', 'deleted_at'])

    def restore(self):
        """Восстанавливает документ из корзины."""
        self.is_deleted = False
        self.deleted_at = None
        self.save(update_fields=['is_deleted', 'deleted_at'])


class Reminder(models.Model):
    class Type(models.TextChoices):
        CHECKUP = 'checkup', 'Осмотр'
        VACCINATION = 'vaccination', 'Прививка'
        INJECTION = 'injection', 'Укол'
        MEDICATION = 'medication', 'Приём лекарств'
        GROOMING = 'grooming', 'Груминг'
        SURGERY = 'surgery', 'Операция'
        OTHER = 'other', 'Другое'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает'
        COMPLETED = 'completed', 'Выполнено'
        MISSED = 'missed', 'Пропущено'
        CANCELLED = 'cancelled', 'Отменено'

    pet = models.ForeignKey(
        Pet,
        on_delete=models.CASCADE,
        related_name='reminders',
        verbose_name='Питомец'
    )
    title = models.CharField(
        max_length=200,
        verbose_name='Заголовок'
    )
    description = models.TextField(
        blank=True,
        verbose_name='Описание'
    )
    reminder_type = models.CharField(
        max_length=20,
        choices=Type.choices,
        default=Type.OTHER,
        verbose_name='Тип напоминания'
    )
    date = models.DateField(
        verbose_name='Дата'
    )
    time = models.TimeField(
        blank=True,
        null=True,
        verbose_name='Время (опционально)'
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='Статус'
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_reminders',
        verbose_name='Кем создано'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания'
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата обновления'
    )
    notified_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Когда отправлено уведомление',
        db_index=True
    )

    class Meta:
        verbose_name = 'Напоминание'
        verbose_name_plural = 'Напоминания'
        ordering = ['date', 'time']

    def __str__(self):
        return f'{self.title} для {self.pet.name} ({self.date})'

    @property
    def is_past(self):
        return self.date < timezone.now().date()

    @property
    def is_today(self):
        return self.date == timezone.now().date()


class Plan(models.Model):
    """Тариф подписки. Настраивается через Django-admin без правки кода."""
    name = models.CharField(
        max_length=100, unique=True,
        verbose_name='Название',
        help_text='Например: «1 месяц», «Полгода», «Год».'
    )
    description = models.CharField(
        max_length=255, blank=True,
        verbose_name='Описание',
        help_text='Короткое описание для страницы тарифов.'
    )
    duration_days = models.PositiveIntegerField(
        default=30,
        verbose_name='Срок (дней)',
        help_text='На сколько дней даётся доступ при оплате этого тарифа.'
    )
    price = models.DecimalField(
        max_digits=8, decimal_places=2,
        verbose_name='Цена, ₽'
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Показывать пользователям',
        help_text='Неактивные тарифы не отображаются на странице выбора.'
    )
    badge = models.CharField(
        max_length=40, blank=True,
        verbose_name='Метка',
        help_text='Необязательная плашка на карточке, например «Выгодно».'
    )
    sort_order = models.IntegerField(
        default=0,
        verbose_name='Порядок сортировки',
        help_text='Меньше — выше на странице.'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        verbose_name = 'Тариф'
        verbose_name_plural = 'Тарифы'
        ordering = ['sort_order', 'price']

    def __str__(self):
        return f'{self.name} — {self.price} ₽ / {self.duration_days} дн.'


class Subscription(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Активна'
        EXPIRED = 'expired', 'Истекла'
        CANCELLED = 'cancelled', 'Отменена'

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='subscriptions',
        verbose_name='Пользователь',
        limit_choices_to={'role': 'user'}
    )
    plan = models.ForeignKey(
        Plan,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='subscriptions',
        verbose_name='Тариф'
    )
    start_date = models.DateField(
        default=timezone.now,
        verbose_name='Дата начала'
    )
    end_date = models.DateField(
        verbose_name='Дата окончания'
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активна'
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        verbose_name='Статус'
    )
    payment_amount = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=200.00,
        verbose_name='Сумма оплаты'
    )
    payment_method = models.CharField(
        max_length=20,
        default='yookassa',
        verbose_name='Способ оплаты'
    )
    auto_renew = models.BooleanField(
        default=False,
        verbose_name='Автопродление',
        help_text='Продлевать подписку автосписанием с привязанной карты.'
    )
    renewal_notified_at = models.DateTimeField(
        null=True, blank=True,
        verbose_name='Уведомлены о ближайшем списании',
        help_text='Отметка, что письмо-предупреждение об автосписании отправлено '
                  '(сбрасывается при продлении).'
    )
    payment_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='ID платежа (внешняя система)'
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания'
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата обновления'
    )

    class Meta:
        verbose_name = 'Подписка'
        verbose_name_plural = 'Подписки'
        ordering = ['-start_date']

    def __str__(self):
        return f'Подписка {self.user.username} ({self.start_date} - {self.end_date})'

    def save(self, *args, **kwargs):
        if not self.end_date:
            self.end_date = self.start_date + timedelta(days=30)
        if self.is_active and self.end_date < timezone.now().date():
            self.is_active = False
            self.status = Status.EXPIRED
        super().save(*args, **kwargs)

    @property
    def days_left(self):
        delta = self.end_date - timezone.now().date()
        return delta.days


class Payment(models.Model):
    """Счёт на оплату подписки через ЮKassa.

    Создаётся при выборе тарифа, содержит уникальную метку label (кладётся
    в metadata счёта ЮKassa), по которой вебхук сопоставляется с этим
    счётом. Подписка активируется ТОЛЬКО после подтверждения оплаты через
    API ЮKassa, а не по возврату пользователя на сайт.
    """
    class Status(models.TextChoices):
        WAITING = 'waiting', 'Ожидает оплаты'
        SUCCEEDED = 'succeeded', 'Оплачен'
        FAILED = 'failed', 'Не оплачен'
        REFUNDED = 'refunded', 'Возврат'

    class Purpose(models.TextChoices):
        FIRST = 'first', 'Первая оплата/продление вручную'
        RENEWAL = 'renewal', 'Автосписание'

    id = models.UUIDField(
        primary_key=True, default=uuid.uuid4, editable=False
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='payments', verbose_name='Пользователь'
    )
    subscription = models.ForeignKey(
        Subscription, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='payments', verbose_name='Подписка',
        help_text='Подписка, к которой относится платёж (для автосписаний).'
    )
    purpose = models.CharField(
        max_length=12, choices=Purpose.choices,
        default=Purpose.FIRST, verbose_name='Назначение платежа'
    )
    auto_renew_requested = models.BooleanField(
        default=False,
        verbose_name='Запрошено автопродление',
        help_text='Пользователь отметил автопродление при оплате.'
    )
    plan = models.ForeignKey(
        Plan, on_delete=models.SET_NULL, null=True,
        related_name='payments', verbose_name='Тариф'
    )
    amount = models.DecimalField(
        max_digits=8, decimal_places=2,
        verbose_name='Сумма, ₽'
    )
    label = models.CharField(
        max_length=64, unique=True, editable=False,
        verbose_name='Метка платежа (label)'
    )
    status = models.CharField(
        max_length=12, choices=Status.choices,
        default=Status.WAITING, verbose_name='Статус'
    )
    operation_id = models.CharField(
        max_length=64, blank=True,
        verbose_name='ID платежа ЮKassa'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    paid_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Оплачен'
    )

    class Meta:
        verbose_name = 'Платёж'
        verbose_name_plural = 'Платежи'
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.label:
            # Метка должна быть читаемой и <= 64 символов; uuid hex даёт её.
            self.label = str(self.id).replace('-', '')[:64]
        super().save(*args, **kwargs)

    def __str__(self):
        return f'Платёж {self.label} — {self.amount} ₽ ({self.get_status_display()})'


class SavedPaymentMethod(models.Model):
    """Привязанный способ оплаты пользователя (токен ЮKassa).

    Токен payment_method_id выдаётся ЮKassa при первом платеже с
    save_payment_method=True и используется для автосписаний. Хранить сам
    номер карты мы не можем и не должны — только токен платёжной системы.
    """
    user = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='saved_payment_method', verbose_name='Пользователь'
    )
    payment_method_id = models.CharField(
        max_length=64, unique=True,
        verbose_name='ID способа оплаты (токен ЮKassa)'
    )
    card_brand = models.CharField(
        max_length=32, blank=True, verbose_name='Платёжная система'
    )
    card_last4 = models.CharField(
        max_length=4, blank=True, verbose_name='Последние 4 цифры'
    )
    card_expiry = models.CharField(
        max_length=7, blank=True, verbose_name='Срок карты (ММ/ГГ)'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Привязана')

    class Meta:
        verbose_name = 'Привязанная карта'
        verbose_name_plural = 'Привязанные карты'

    def __str__(self):
        brand = self.card_brand or 'карта'
        return f'{self.user}: {brand} •••• {self.card_last4}'


class ConsentEvent(models.Model):
    """Журнал согласий и отказов пользователя (требование 376-ФЗ от 15.10.2025).

    Фиксируем: когда, кем (сам пользователь / система / админ), какое действие
    и по какому объекту. Записи не редактируются и не удаляются — это
    доказательная база при спорах и проверках Роспотребнадзора.
    """
    class Action(models.TextChoices):
        RENEW_ON = 'renew_on', 'Согласие на автопродление'
        RENEW_OFF = 'renew_off', 'Отказ от автопродления'
        CARD_SAVED = 'card_saved', 'Карта привязана'
        CARD_REMOVED = 'card_removed', 'Карта удалена пользователем'
        RENEW_AUTO_OFF = 'renew_auto_off', 'Автопродление снято системой'

    class Actor(models.TextChoices):
        USER = 'user', 'Пользователь'
        SYSTEM = 'system', 'Система'
        ADMIN = 'admin', 'Администратор'

    user = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='consent_events', verbose_name='Пользователь'
    )
    action = models.CharField(
        max_length=20, choices=Action.choices, verbose_name='Событие'
    )
    actor = models.CharField(
        max_length=10, choices=Actor.choices,
        default=Actor.USER, verbose_name='Источник'
    )
    detail = models.CharField(
        max_length=255, blank=True, verbose_name='Подробность'
    )
    ip_address = models.GenericIPAddressField(
        null=True, blank=True, verbose_name='IP'
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Когда'
    )

    class Meta:
        verbose_name = 'Событие согласия'
        verbose_name_plural = 'Журнал согласий и отказов'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user}: {self.get_action_display()} ({self.created_at:%d.%m.%Y %H:%M})'


User = get_user_model()

class EmailVerificationCode(models.Model):
    user = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='verification_code'
    )
    code = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = ''.join(random.choices(string.digits, k=6))
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(minutes=15)
        super().save(*args, **kwargs)

    def is_valid(self):
        return timezone.now() < self.expires_at

    @classmethod
    def issue_code(cls, user):
        """Удаляет старый код (если есть) и создаёт новый."""
        cls.objects.filter(user=user).delete()
        return cls.objects.create(user=user)

    def __str__(self):
        return f"{self.user.email} – {self.code}"
    
class PetCoOwner(models.Model):
    """Связь питомца с совладельцем и его уровнем доступа."""
    class AccessLevel(models.TextChoices):
        READ = 'read', 'Только просмотр'
        WRITE = 'write', 'Полный доступ'

    pet = models.ForeignKey(
        Pet, on_delete=models.CASCADE,
        related_name='co_owner_links',
        verbose_name='Питомец'
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='co_owned_pet_links',
        verbose_name='Совладелец'
    )
    access_level = models.CharField(
        max_length=10,
        choices=AccessLevel.choices,
        default=AccessLevel.READ,
        verbose_name='Уровень доступа'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата добавления')

    class Meta:
        verbose_name = 'Совладелец'
        verbose_name_plural = 'Совладельцы'
        unique_together = ('pet', 'user')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.get_full_name() or self.user.username} → {self.pet.name} ({self.get_access_level_display()})'
    
class VetAccessRequest(models.Model):
    """Заявка ветеринара на доступ к питомцу."""
    class AccessLevel(models.TextChoices):
        VIEW = 'view', 'Просмотр'
        EDIT = 'edit', 'Изменение'
        ADD = 'add', 'Добавление записей'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает'
        APPROVED = 'approved', 'Одобрена'
        REJECTED = 'rejected', 'Отклонена'

    vet = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='vet_access_requests',
        limit_choices_to={'role': 'vet'},
        verbose_name='Ветеринар'
    )
    pet = models.ForeignKey(
        Pet, on_delete=models.CASCADE,
        related_name='vet_access_requests',
        verbose_name='Питомец'
    )
    access_level = models.CharField(
        max_length=10,
        choices=AccessLevel.choices,
        default=AccessLevel.VIEW,
        verbose_name='Уровень доступа'
    )
    message = models.TextField(
        blank=True,
        verbose_name='Сообщение от ветеринара'
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name='Статус'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    responded_at = models.DateTimeField(null=True, blank=True, verbose_name='Дата ответа')

    class Meta:
        verbose_name = 'Заявка на доступ'
        verbose_name_plural = 'Заявки на доступ'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.vet} → {self.pet.name} ({self.get_access_level_display()})'


class VetAccess(models.Model):
    """Одобренный доступ ветеринара к питомцу."""
    class AccessLevel(models.TextChoices):
        VIEW = 'view', 'Просмотр'
        EDIT = 'edit', 'Изменение'
        ADD = 'add', 'Добавление записей'

    vet = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='vet_accesses',
        limit_choices_to={'role': 'vet'},
        verbose_name='Ветеринар'
    )
    pet = models.ForeignKey(
        Pet, on_delete=models.CASCADE,
        related_name='vet_accesses',
        verbose_name='Питомец'
    )
    access_level = models.CharField(
        max_length=10,
        choices=AccessLevel.choices,
        default=AccessLevel.VIEW,
        verbose_name='Уровень доступа'
    )
    granted_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата выдачи')

    class Meta:
        verbose_name = 'Доступ ветеринара'
        verbose_name_plural = 'Доступы ветеринаров'
        unique_together = ('vet', 'pet')
        ordering = ['-granted_at']

    def __str__(self):
        return f'{self.vet} → {self.pet.name} ({self.get_access_level_display()})'
    
import uuid


class VetProfile(models.Model):
    """Профессиональные данные ветеринара."""
    class Specialization(models.TextChoices):
        THERAPIST = 'therapist', 'Терапевт'
        SURGEON = 'surgeon', 'Хирург'
        ONCOLOGIST = 'oncologist', 'Онколог-гематолог'
        CARDIOLOGIST = 'cardiologist', 'Кардиолог'
        NEUROLOGIST = 'neurologist', 'Невролог'
        DERMATOLOGIST = 'dermatologist', 'Дерматолог'
        OPHTHALMOLOGIST = 'ophthalmologist', 'Офтальмолог'
        DENTIST = 'dentist', 'Стоматолог'
        REHABILITOLOGIST = 'rehabilitologist', 'Реабилитолог'
        EXOTIC = 'exotic', 'Специалист по экзотическим животным'

    user = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='vet_profile',
        verbose_name='Пользователь'
    )
    specialization = models.CharField(
        max_length=50,
        choices=Specialization.choices,
        verbose_name='Специализация'
    )
    education = models.CharField(max_length=200, verbose_name='Образование (вуз)')
    grad_year = models.IntegerField(verbose_name='Год окончания')
    license_number = models.CharField(max_length=50, verbose_name='Номер лицензии')
    experience = models.IntegerField(verbose_name='Стаж (лет)')
    clinic = models.CharField(max_length=200, verbose_name='Место работы')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Профиль ветеринара'
        verbose_name_plural = 'Профили ветеринаров'

    def __str__(self):
        return f'{self.user.get_full_name()} — {self.get_specialization_display()}'


class VetInviteToken(models.Model):
    """Одноразовая ссылка для регистрации ветеринара. Генерируется админом."""
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True,
        related_name='created_vet_tokens',
        verbose_name='Кем создана'
    )
    note = models.CharField(
        max_length=200, blank=True,
        verbose_name='Заметка',
        help_text='Например: «Иванов И.И., МГАВМиБ, рекомендован Петровой А.»'
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата создания')
    expires_at = models.DateTimeField(verbose_name='Действует до')
    used_at = models.DateTimeField(null=True, blank=True, verbose_name='Использована')

    class Meta:
        verbose_name = 'Приглашение ветеринара'
        verbose_name_plural = 'Приглашения ветеринаров'
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(days=7)
        super().save(*args, **kwargs)

    @property
    def is_used(self):
        return self.used_at is not None

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at

    @property
    def is_valid(self):
        return not self.is_used and not self.is_expired

    @property
    def status_display(self):
        if self.is_used:
            return 'Использована'
        if self.is_expired:
            return 'Истекла'
        return 'Активна'

    def __str__(self):
        return f'{self.token} ({self.status_display})'