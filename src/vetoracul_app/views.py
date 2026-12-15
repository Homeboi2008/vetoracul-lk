import logging
from pathlib import Path
from io import BytesIO
from datetime import timedelta

from django.views.generic import TemplateView, View, CreateView, FormView, ListView, UpdateView, DeleteView, DetailView
from django.shortcuts import redirect, get_object_or_404, render
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordResetView, PasswordResetConfirmView, PasswordResetDoneView, PasswordResetCompleteView
from django.contrib.auth import login
from django.contrib import messages
from django.core.mail import send_mail
from django.conf import settings
from django.urls import reverse_lazy, reverse
from django.utils import timezone
from django.db.models import Q
from django.template.loader import render_to_string
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator


from .models import Subscription, EmailVerificationCode, User, Pet, Reminder, Folder, Document, VetAccess, VetAccessRequest, VetInviteToken, VetProfile, Plan, Payment, SavedPaymentMethod
from .forms import CustomUserCreationForm, CustomAuthenticationForm, CustomPasswordResetForm, CustomSetPasswordForm, VerificationCodeForm, PetForm, FolderForm, DocumentUploadForm, VetRegistrationForm, ResendCodeByEmailForm, VetProfileInfoForm, VetUserForm
from .pdf_export import PetCardPDF
from .mixins import SubscriptionRequiredMixin, subscription_required


logger = logging.getLogger(__name__)



def _send_pending_reminder_notifications(user=None):
    """
    Отправляет email-уведомления о напоминаниях, которые наступают завтра.
    Учитывает пользовательские настройки: notify_appointments, notify_vaccinations.
    Повторно не отправляет — использует поле notified_at.
    """
    from datetime import timedelta
    tomorrow = timezone.now().date() + timedelta(days=1)

    qs = Reminder.objects.filter(
        status=Reminder.Status.PENDING,
        date=tomorrow,
        notified_at__isnull=True,
    ).select_related('pet', 'pet__owner')

    if user is not None:
        qs = qs.filter(pet__owner=user)

    sent = 0
    for r in qs:
        owner = r.pet.owner

        # --- Проверка настроек уведомлений ---
        # Вакцинация / укол — управляется notify_vaccinations
        if r.reminder_type in (Reminder.Type.VACCINATION, Reminder.Type.INJECTION):
            if not owner.notify_vaccinations:
                continue
        # Осмотр / операция — управляется notify_appointments
        elif r.reminder_type in (Reminder.Type.CHECKUP, Reminder.Type.SURGERY):
            if not owner.notify_appointments:
                continue
        # Остальные типы (medication, grooming, other) — отправляем всегда

        recipients = []
        if owner.email:
            recipients.append(owner.email)
        for co in r.pet.co_owners.all():
            if co.email:
                recipients.append(co.email)

        if not recipients:
            continue

        time_str = f' в {r.time.strftime("%H:%M")}' if r.time else ''
        subject = f'Напоминание: {r.title} — завтра'
        message = (
            f'Здравствуйте!\n\n'
            f'Напоминаем, что завтра, {r.date.strftime("%d.%m.%Y")}{time_str}, '
            f'у питомца {r.pet.name} запланировано:\n\n'
            f'• {r.title}\n'
            f'  Тип: {r.get_reminder_type_display()}\n'
            + (f'  Описание: {r.description}\n' if r.description else '') +
            f'\nНе забудьте!\n\n— ВетЭнигма'
        )

        try:
            send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, recipients)
            r.notified_at = timezone.now()
            r.save(update_fields=['notified_at'])
            sent += 1
        except Exception as e:
            logger.error('Не удалось отправить уведомление #%s: %s', r.pk, e)

    return sent


class SubscriptionView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Страница управления подпиской и выбора тарифа.
    Доступна только обычным пользователям (не ветеринарам)."""
    template_name = 'subscription.html'

    def test_func(self):
        return self.request.user.role == 'user'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .models import Plan, SavedPaymentMethod
        user = self.request.user
        active_sub = (
            user.subscriptions.filter(is_active=True).order_by('-end_date').first()
        )
        context['active_subscription'] = active_sub
        context['plans'] = Plan.objects.filter(is_active=True)
        context['access'] = user.access_status()
        context['can_start_trial'] = user.can_start_trial
        context['trial_days'] = user.TRIAL_DAYS
        # --- Автопродление и история ---
        context['auto_renew_on'] = bool(active_sub and active_sub.auto_renew)
        context['saved_card'] = SavedPaymentMethod.objects.filter(user=user).first()
        context['payment_history'] = (
            user.payments.select_related('plan')
            .order_by('-created_at')[:24]
        )
        return context


class ToggleAutoRenewView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Включить/выключить автопродление активной подписки."""
    def test_func(self):
        return self.request.user.role == 'user'

    def post(self, request, *args, **kwargs):
        from .models import SavedPaymentMethod
        user = request.user
        sub = user.subscriptions.filter(is_active=True).order_by('-end_date').first()
        if sub is None:
            messages.info(request, 'Сначала оформите подписку.')
            return redirect('subscription')

        want = request.POST.get('enabled') == '1'
        if want and not SavedPaymentMethod.objects.filter(user=user).exists():
            messages.warning(
                request,
                'Автопродление недоступно: нет привязанной карты. Отметьте '
                '«автопродление» при следующей оплате — карта будет сохранена.'
            )
            return redirect('subscription')

        sub.auto_renew = want
        sub.save(update_fields=['auto_renew'])
        from .payments import log_consent
        log_consent(user, 'renew_on' if want else 'renew_off', actor='user',
                    detail=f'Подписка #{sub.pk}, страница подписки', request=request)
        messages.success(
            request,
            'Автопродление включено — подписка будет продлеваться автоматически '
            f'({sub.end_date:%d.%m.%Y} спишется {sub.payment_amount} ₽).'
            if want else
            'Автопродление выключено. Доступ действует до '
            f'{sub.end_date:%d.%m.%Y}, после чего потребует ручной оплаты.'
        )
        return redirect('subscription')


class DeleteSavedCardView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Удалить привязанную карту по требованию пользователя (376-ФЗ).

    Отказ от использования платёжного средства: токен удаляется у нас и по
    возможности в ЮKassa, автопродление снимается со всех активных подписок,
    факт фиксируется в журнале согласий/отказов. Данные пользователя не
    затрагиваются — меняется только способ оплаты.
    """
    def test_func(self):
        return self.request.user.role == 'user'

    def post(self, request, *args, **kwargs):
        from .models import SavedPaymentMethod
        from .payments import log_consent
        from . import yookassa
        user = request.user

        spm = SavedPaymentMethod.objects.filter(user=user).first()
        if spm is None:
            messages.info(request, 'Привязанная карта не найдена.')
            return redirect('subscription')

        card_desc = f'{spm.card_brand or "карта"} •••• {spm.card_last4}'
        # Удаляем токен у провайдера (best-effort: при недоступности API
        # локальное удаление всё равно выполняется — списания прекращаются).
        try:
            yookassa.delete_payment_method(spm.payment_method_id)
        except yookassa.YooKassaError:
            pass
        spm.delete()

        # Отказ от платёжного средства => никаких автосписаний быть не может.
        n = user.subscriptions.filter(is_active=True, auto_renew=True).update(auto_renew=False)
        log_consent(user, 'card_removed', actor='user',
                    detail=f'Удалена {card_desc}; автопродление снято с {n} под.',
                    request=request)
        messages.success(
            request,
            f'Карта {card_desc} удалена, автопродление отключено. '
            'Доступ сохранится до конца оплаченного периода.'
        )
        return redirect('subscription')


class StartTrialView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Однократная активация бесплатного пробного периода (без оплаты)."""
    def test_func(self):
        return self.request.user.role == 'user'

    def post(self, request, *args, **kwargs):
        user = request.user
        if not user.can_start_trial:
            messages.info(request, 'Пробный период уже был использован на этом аккаунте.')
            return redirect('subscription')
        user.start_trial()
        messages.success(
            request,
            f'Пробный период на {user.TRIAL_DAYS} дней активирован — '
            f'он действует до {user.trial_ends_at.strftime("%d.%m.%Y")}.'
        )
        return redirect('home')


class CreateSubscriptionView(LoginRequiredMixin, UserPassesTestMixin, View):
    """Оформление оплаты подписки по выбранному тарифу через ЮKassa.

    Создаёт счёт через HTTP API ЮKassa и редиректит покупателя на
    confirmation_url. Подписка активируется не здесь, а после подтверждения
    оплаты (вебхук / опрос статуса через API).
    """
    def test_func(self):
        return self.request.user.role == 'user'

    def post(self, request, *args, **kwargs):
        from . import yookassa
        user = request.user
        plan = Plan.objects.filter(pk=request.POST.get('plan_id'), is_active=True).first()
        if plan is None:
            messages.error(request, 'Тариф не найден. Выберите корректный тариф.')
            return redirect('subscription')

        if not settings.YOOKASSA_SHOP_ID or not settings.YOOKASSA_SECRET_KEY:
            messages.error(request, 'Оплата временно недоступна: платёжная система не настроена.')
            return redirect('subscription')

        # Для фискального чека ЮKassa требует email или телефон покупателя.
        if not user.email:
            messages.error(
                request,
                'Для оплаты укажите email в профиле — он нужен для кассового чека.'
            )
            return redirect('profile')

        payment = Payment.objects.create(
            user=user, plan=plan, amount=plan.price,
            auto_renew_requested=bool(request.POST.get('auto_renew')),
        )
        status_url = request.build_absolute_uri(
            reverse('payment_status', args=[payment.label])
        )
        try:
            # Если пользователь просит автопродление — предлагаем сохранить карту.
            resp = yookassa.create_payment(
                payment, status_url, user.email,
                save_payment_method=payment.auto_renew_requested,
            )
        except yookassa.YooKassaError:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=['status'])
            messages.error(request, 'Не удалось создать счёт оплаты. Попробуйте позже.')
            return redirect('subscription')

        # Сохраняем id счёта ЮKassa (в поле operation_id) для последующей сверки.
        payment.operation_id = resp.get('id', '')[:64]
        payment.save(update_fields=['operation_id'])

        confirm = (resp.get('confirmation') or {}).get('confirmation_url')
        if not confirm:
            messages.error(request, 'Платёжная система не вернула ссылку оплаты. Попробуйте позже.')
            return redirect('subscription')
        return redirect(confirm)


def payment_status(request, label):
    """Страница-приёмник возврата из ЮKassa (return_url).

    Опрашивает API о статусе счёта: если оплата прошла, а вебхук ещё не
    дошёл — активирует подписку прямо здесь (статус берётся из авторитетного
    ответа API, не из URL).
    """
    payment = get_object_or_404(Payment, label=label)

    if payment.status == Payment.Status.WAITING and payment.operation_id:
        from . import yookassa
        try:
            obj = yookassa.get_payment(payment.operation_id)
            if yookassa.is_paid_status(obj.get('status')) and yookassa.amount_matches(obj, payment):
                from .payments import activate_subscription_for_payment
                activate_subscription_for_payment(payment)
                payment.refresh_from_db()
        except yookassa.YooKassaError:
            pass  # покажем «ожидание», страница обновляется повторно

    context = {
        'payment': payment,
        'maybe_pending': payment.status == Payment.Status.WAITING,
        # Просили автопродление, оплата прошла, но токен карты не пришёл
        # (покупатель не подтвердил сохранение карты на форме ЮKassa).
        'renew_without_card': (
            payment.status == Payment.Status.SUCCEEDED
            and payment.auto_renew_requested
            and not SavedPaymentMethod.objects.filter(user=payment.user).exists()
        ),
    }
    return render(request, 'payment_status.html', context)


@csrf_exempt
def yookassa_notify(request):
    """Вебхук ЮKassa о событиях по платежу.

    Адрес настраивается в личном кабинете ЮKassa (HTTP-уведомления).
    Тело вебхука НЕ подписано криптографически, поэтому статус оплаты
    НИКОГДА не принимается из тела: по id платежа делаем GET к API ЮKassa
    и активируем подписку только если API подтвердил succeeded/captured и
    сумму. Так запрос нельзя подделать, даже зная формат вебхука.
    """
    from . import yookassa
    if request.method != 'POST':
        return HttpResponse('Method Not Allowed', status=405)

    extracted = yookassa.extract_event_payment(request)
    if not extracted:
        return HttpResponse('OK')  # не наш формат — принимаем, чтобы не ретраили
    event_type, obj = extracted

    # Реагируем на успешные события оплаты и возврата.
    if event_type not in ('payment.succeeded', 'payment.captured', 'refund.succeeded'):
        return HttpResponse('OK')

    # Возврат: объект события — refund, метки в нём нет; платёж ищем по
    # ссылке payment_id (мы сохраняем её в operation_id при активации).
    if event_type == 'refund.succeeded':
        refund_of = obj.get('payment_id', '')
        if not refund_of:
            return HttpResponse('OK')
        payment = Payment.objects.filter(operation_id=refund_of).first()
        if payment is None:
            logger.info('ЮKassa: возврат по неизвестному платежу %r.', refund_of)
            return HttpResponse('OK')
        from .payments import register_refund
        if register_refund(payment, revoke_access=False):
            logger.info('ЮKassa: возврат по платежу %s зафиксирован.', payment.label)
        return HttpResponse('OK')

    label = (obj.get('metadata') or {}).get('label', '')
    payment = Payment.objects.filter(label=label).first()
    if payment is None:
        logger.info('ЮKassa: событие по неизвестной метке %r.', label)
        return HttpResponse('OK')

    kassa_id = obj.get('id', '')
    # Авторитетное подтверждение статуса — через GET к API, не из тела вебхука.
    try:
        confirmed = yookassa.get_payment(kassa_id)
    except yookassa.YooKassaError:
        # Не смогли подтвердить — просим повторить доставку (5xx => ретрай).
        return HttpResponse('Retry', status=503)

    if (yookassa.is_paid_status(confirmed.get('status'))
            and yookassa.amount_matches(confirmed, payment)):
        payment.operation_id = kassa_id[:64]
        payment.save(update_fields=['operation_id'])
        from .payments import activate_subscription_for_payment
        activate_subscription_for_payment(payment)
    else:
        logger.warning('ЮKassa: платёж %s не подтверждён как оплаченный (status=%s).',
                       label, confirmed.get('status'))
    return HttpResponse('OK')


class RegisterView(CreateView):
    form_class = CustomUserCreationForm
    template_name = 'auth/register.html'
    success_url = reverse_lazy('verify_email')

    def form_valid(self, form):
        user = form.save(commit=False)
        user.is_active = False  # аккаунт не активен до подтверждения
        user.save()
        # Создаём код верификации
        code_obj = EmailVerificationCode.issue_code(user)
        # Отправляем письмо
        self.send_verification_email(user, code_obj.code)
        # Сохраняем ID пользователя в сессии для последующего подтверждения
        self.request.session['pending_user_id'] = user.id
        return super().form_valid(form)

    def send_verification_email(self, user, code):
        subject = 'Подтверждение регистрации в ВетКлинике'
        message = f'Здравствуйте, {user.username}!\n\nВаш код подтверждения: {code}\n\nКод действителен 15 минут.'
        send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email])


class CustomLoginView(LoginView):
    authentication_form = CustomAuthenticationForm
    template_name = 'auth/login.html'
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        if not self.request.POST.get('remember_me'):
            self.request.session.set_expiry(0)
        else:
            self.request.session.set_expiry(1209600)
        return response

    def form_invalid(self, form):
        messages.error(self.request, 'Неверный email или пароль.')
        return super().form_invalid(form)


class CustomLogoutView(LogoutView):
    next_page = 'login'


class CustomPasswordResetView(PasswordResetView):
    form_class = CustomPasswordResetForm
    template_name = 'auth/password_reset.html'
    email_template_name = 'auth/password_reset_email.html'
    subject_template_name = 'auth/password_reset_subject.txt'
    success_url = reverse_lazy('password_reset_done')
    
    def form_valid(self, form):
        logger.warning('>>> Начинаю отправку письма для %s', form.cleaned_data['email'])
        response = super().form_valid(form)
        logger.warning('>>> Письмо успешно отправлено')
        return response


class CustomPasswordResetConfirmView(PasswordResetConfirmView):
    form_class = CustomSetPasswordForm
    template_name = 'auth/password_reset_confirm.html'
    success_url = reverse_lazy('password_reset_complete')


class ProfileView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        return redirect(reverse('home') + '#settings')

class VerifyEmailView(FormView):
    form_class = VerificationCodeForm
    template_name = 'auth/verify_email.html'
    success_url = reverse_lazy('home')

    def dispatch(self, request, *args, **kwargs):
        user_id = request.session.get('pending_user_id')
        if not user_id:
            messages.error(request, 'Сессия истекла. Зарегистрируйтесь заново.')
            return redirect('register')

        self.user_id = user_id
        try:
            self.user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            messages.error(request, 'Пользователь не найден. Зарегистрируйтесь заново.')
            request.session.pop('pending_user_id', None)
            return redirect('register')

        # Если пользователь уже активирован (например, форма отправлена повторно) —
        # просто логиним и впускаем, без падения
        if self.user.is_active:
            self.user.backend = 'vetoracul_app.backends.EmailOrUsernameBackend'
            login(request, self.user)
            request.session.pop('pending_user_id', None)
            messages.success(request, 'Email уже подтверждён. Добро пожаловать!')
            return redirect('home')

        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.user
        return kwargs

    def form_valid(self, form):
        # Код верен – активируем пользователя
        self.user.is_active = True
        self.user.save()

        # Удаляем код — больше не нужен
        EmailVerificationCode.objects.filter(user=self.user).delete()

        # Явно указываем backend, т.к. их несколько
        self.user.backend = 'vetoracul_app.backends.EmailOrUsernameBackend'

        # Логиним пользователя
        login(self.request, self.user)
        messages.success(self.request, 'Добро пожаловать!')

        # 🔑 Безопасно удаляем ключ сессии (не падаем, если ключа уже нет)
        self.request.session.pop('pending_user_id', None)

        return super().form_valid(form)

class ResendCodeView(View):
    def post(self, request):
        user_id = request.session.get('pending_user_id')
        if not user_id:
            messages.error(request, 'Сессия истекла. Зарегистрируйтесь заново.')
            return redirect('register')
        user = get_object_or_404(User, id=user_id)
        if user.is_active:
            messages.info(request, 'Аккаунт уже активирован. Войдите.')
            request.session.pop('pending_user_id', None)
            return redirect('login')

        new_code = EmailVerificationCode.issue_code(user)
        subject = 'Новый код подтверждения'
        message = f'Здравствуйте, {user.username}!\n\nВаш новый код: {new_code.code}'
        send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email])
        messages.success(request, 'Новый код отправлен на ваш email.')
        return redirect('verify_email')


# ---------- Папки ----------

class FolderListView(SubscriptionRequiredMixin, ListView):
    """Список папок пользователя (личный кабинет)."""
    model = Folder
    template_name = 'cabinet/folder_list.html'
    context_object_name = 'folders'

    def get_queryset(self):
        return Folder.objects.filter(owner=self.request.user, parent__isnull=True)


class FolderCreateView(SubscriptionRequiredMixin, CreateView):
    model = Folder
    form_class = FolderForm
    template_name = 'cabinet/folder_form.html'
    success_url = reverse_lazy('home')   # ← было folder_list

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['owner'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.owner = self.request.user
        # parent берём из POST (скрытое поле модалки)
        parent_id = self.request.POST.get('parent', '').strip()
        if parent_id:
            try:
                form.instance.parent = Folder.objects.get(pk=parent_id, owner=self.request.user)
            except Folder.DoesNotExist:
                pass
        messages.success(self.request, 'Папка создана.')
        return super().form_valid(form)


class FolderUpdateView(SubscriptionRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Folder
    form_class = FolderForm
    template_name = 'cabinet/folder_form.html'
    success_url = reverse_lazy('folder_list')

    def test_func(self):
        return self.get_object().owner == self.request.user

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['owner'] = self.request.user
        return kwargs


class FolderDeleteView(SubscriptionRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Folder
    template_name = 'cabinet/folder_confirm_delete.html'

    def test_func(self):
        return self.get_object().owner == self.request.user

    def form_valid(self, form):
        messages.success(self.request, 'Папка удалена.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('home') + '#documents'


class FolderDetailView(SubscriptionRequiredMixin, UserPassesTestMixin, ListView):
    """Просмотр содержимого папки: подпапки + документы."""
    template_name = 'cabinet/folder_detail.html'
    context_object_name = 'documents'

    def test_func(self):
        return self.get_object().owner == self.request.user

    def get_object(self):
        return get_object_or_404(Folder, pk=self.kwargs['pk'], owner=self.request.user)

    def get_queryset(self):
        return Document.objects.filter(
            folder=self.get_object(), is_deleted=False
        ).order_by('-date')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['folder'] = self.get_object()
        ctx['subfolders'] = self.get_object().children.all()
        return ctx

# ---------- Корзина ----------

class TrashListView(SubscriptionRequiredMixin, ListView):
    """Список удалённых документов пользователя (только его питомцев)."""
    model = Document
    template_name = 'cabinet/trash.html'
    context_object_name = 'documents'

    def get_queryset(self):
        # Документы питомцев, где пользователь — владелец или совладелец
        return Document.objects.filter(
            is_deleted=True,
            pet__owner=self.request.user
        ) | Document.objects.filter(
            is_deleted=True,
            pet__co_owners=self.request.user
        )


class DocumentRestoreView(SubscriptionRequiredMixin, View):
    def post(self, request, pk):
        doc = get_object_or_404(Document, pk=pk)
        if request.user.is_superuser:
            doc.restore()
            messages.success(request, 'Документ восстановлен.')
            return redirect(reverse('home') + '#documents')    
        if not (doc.pet.owner == request.user or request.user in doc.pet.co_owners.all()):
            messages.error(request, 'Нет доступа.')
            return redirect('home')
        doc.restore()
        messages.success(request, 'Документ восстановлен.')
        return redirect(reverse('home') + '#documents')


class DocumentPermanentDeleteView(SubscriptionRequiredMixin, View):
    def post(self, request, pk):
        doc = get_object_or_404(Document, pk=pk)
        if request.user.is_superuser:
            doc.file.delete(save=False)
            doc.delete()
            messages.success(request, 'Документ удалён безвозвратно.')
            return redirect(reverse('home') + '#documents')
        if not (doc.pet.owner == request.user or request.user in doc.pet.co_owners.all()):
            messages.error(request, 'Нет доступа.')
            return redirect('home')
        doc.file.delete(save=False)
        doc.delete()
        messages.success(request, 'Документ удалён безвозвратно.')
        return redirect(reverse('home') + '#documents')
    

class DocumentSoftDeleteView(SubscriptionRequiredMixin, View):
    def post(self, request, pk):
        doc = get_object_or_404(Document, pk=pk)
        if request.user.is_superuser:
            doc.soft_delete()
            messages.success(request, 'Документ перемещён в корзину.')
            return redirect(reverse('home') + '#documents')    
        if not (doc.pet.owner == request.user or request.user in doc.pet.co_owners.all()):
            messages.error(request, 'Нет доступа.')
            return redirect('home')
        doc.soft_delete()
        messages.success(request, 'Документ перемещён в корзину.')
        return redirect(reverse('home') + '#documents')

class PetListView(SubscriptionRequiredMixin, ListView):
    """Список питомцев пользователя (свои + где он совладелец)."""
    model = Pet
    template_name = 'pets/pet_list.html'
    context_object_name = 'pets'

    def get_queryset(self):
        user = self.request.user
        if user.role == 'vet':
            return Pet.objects.all().order_by('name')
        return Pet.objects.filter(
            Q(owner=user) | Q(co_owners=user)
        ).distinct().order_by('name')


class PetCreateView(SubscriptionRequiredMixin, UserPassesTestMixin, CreateView):
    model = Pet
    form_class = PetForm
    template_name = 'pets/pet_form.html'
    success_url = reverse_lazy('pet_list')

    def test_func(self):
        # Только обычные пользователи могут добавлять питомцев
        return self.request.user.role == 'user'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.owner = self.request.user
        messages.success(self.request, f'Питомец «{form.instance.name}» добавлен.')
        return super().form_valid(form)


class PetDetailView(SubscriptionRequiredMixin, UserPassesTestMixin, DetailView):
    model = Pet
    template_name = 'pets/pet_detail.html'
    context_object_name = 'pet'

    def test_func(self):
        return self.get_object().can_view(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        pet = self.get_object()
        ctx['diagnoses'] = pet.diagnoses.order_by('-date')
        ctx['documents'] = pet.documents.filter(is_deleted=False).order_by('-date')
        ctx['reminders'] = pet.reminders.order_by('date', 'time')
        ctx['can_edit'] = pet.can_edit(self.request.user)
        ctx['vet_accesses'] = pet.vet_accesses.select_related('vet').order_by('-granted_at')
        return ctx


class PetUpdateView(SubscriptionRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Pet
    form_class = PetForm
    template_name = 'pets/pet_form.html'
    success_url = reverse_lazy('pet_list')

    def test_func(self):
        return self.get_object().can_edit(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, 'Данные питомца обновлены.')
        return super().form_valid(form)


class PetDeleteView(SubscriptionRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Pet
    template_name = 'pets/pet_confirm_delete.html'
    success_url = reverse_lazy('pet_list')

    def test_func(self):
        return self.get_object().can_delete(self.request.user)

    def form_valid(self, form):
        messages.success(self.request, 'Питомец удалён.')
        return super().form_valid(form)
    

from django.views.generic import CreateView, UpdateView, DeleteView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.contrib import messages
from django.utils import timezone
from .models import Pet, Diagnosis, Document, Reminder
from .forms import DiagnosisForm, DocumentForm, ReminderForm


class PetAccessMixin(LoginRequiredMixin):
    """Проверяет доступ к питомцу.
    Атрибут required_access = 'view' | 'edit' (по умолчанию 'edit')."""

    required_access = 'edit'

    def get_pet(self):
        pet = get_object_or_404(Pet, pk=self.kwargs['pet_pk'])
        user = self.request.user
        allowed = pet.can_view(user) if self.required_access == 'view' else pet.can_edit(user)
        if not allowed:
            messages.error(self.request, 'Недостаточно прав для этого действия.')
            return None
        return pet

    def dispatch(self, request, *args, **kwargs):
        self.pet = self.get_pet()
        if self.pet is None:
            return redirect('pet_list')
        return super().dispatch(request, *args, **kwargs)

# ---------- ДИАГНОЗЫ ----------

class DiagnosisCreateView(SubscriptionRequiredMixin, PetAccessMixin, CreateView):
    model = Diagnosis
    form_class = DiagnosisForm
    template_name = 'pets/diagnosis_form.html'

    def get_initial(self):
        initial = super().get_initial()
        initial['new_health_status'] = self.pet.health_status
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.pet = self.pet

        # Автоподстановка врача
        if self.request.user.role == 'vet':
            form.instance.vet = self.request.user

        # Обновление состояния питомца
        new_status = form.cleaned_data.get('new_health_status')
        if new_status and new_status != self.pet.health_status:
            self.pet.health_status = new_status
            self.pet.save(update_fields=['health_status'])

        messages.success(self.request, 'Диагноз добавлен.')
        return super().form_valid(form)

    def get_success_url(self):
        if self.request.user.role == 'vet':
            return reverse_lazy('vet_patient_card', kwargs={'pk': self.pet.pk})
        return reverse_lazy('pet_detail', kwargs={'pk': self.pet.pk})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.pet
        ctx['title'] = 'Добавить диагноз'
        return ctx


class DiagnosisUpdateView(SubscriptionRequiredMixin, UpdateView):
    model = Diagnosis
    form_class = DiagnosisForm
    template_name = 'pets/diagnosis_form.html'

    def get_queryset(self):
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return Diagnosis.objects.all()
        if user.role == 'vet':
            return Diagnosis.objects.filter(vet=user)
        return Diagnosis.objects.filter(
            Q(pet__owner=user) | Q(pet__co_owners=user)
        ).distinct()

    def get_initial(self):
        initial = super().get_initial()
        if self.object and self.object.pet:
            initial['new_health_status'] = self.object.pet.health_status
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        # Если врач не менял поле vet (или оно недоступно), оставляем как было
        if self.request.user.role == 'vet' and 'vet' not in form.cleaned_data:
            form.instance.vet = self.request.user

        new_status = form.cleaned_data.get('new_health_status')
        pet = self.object.pet
        if new_status and new_status != pet.health_status:
            pet.health_status = new_status
            pet.save(update_fields=['health_status'])

        messages.success(self.request, 'Диагноз обновлён.')
        return super().form_valid(form)

    def get_success_url(self):
        if self.request.user.role == 'vet':
            return reverse_lazy('vet_patient_card', kwargs={'pk': self.object.pet.pk})
        return reverse_lazy('pet_detail', kwargs={'pk': self.object.pet.pk})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.object.pet
        ctx['title'] = 'Редактировать диагноз'
        return ctx


class DiagnosisDeleteView(SubscriptionRequiredMixin, DeleteView):
    model = Diagnosis
    template_name = 'pets/confirm_delete.html'

    def get_queryset(self):
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return Diagnosis.objects.all()
        if user.role == 'vet':
            return Diagnosis.objects.all()
        return Diagnosis.objects.filter(
            Q(pet__owner=user)
            | Q(pet__co_owner_links__user=user, pet__co_owner_links__access_level='write')
        ).distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['object_type'] = 'диагноз'
        ctx['cancel_url'] = reverse_lazy('pet_detail', kwargs={'pk': self.object.pet.pk})
        return ctx

    def get_success_url(self):
        return reverse_lazy('pet_detail', kwargs={'pk': self.object.pet.pk})

    def form_valid(self, form):
        messages.success(self.request, 'Диагноз удалён.')
        return super().form_valid(form)


# ---------- ДОКУМЕНТЫ ----------

class DocumentCreateView(SubscriptionRequiredMixin, PetAccessMixin, CreateView):
    model = Document
    form_class = DocumentForm
    template_name = 'pets/document_form.html'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.pet = self.pet
        form.instance.uploaded_by = self.request.user
        messages.success(self.request, 'Документ загружен.')
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.pet
        ctx['title'] = 'Загрузить документ'
        return ctx

    def get_success_url(self):
        return reverse('home') + '#documents'


class DocumentUpdateView(SubscriptionRequiredMixin, UpdateView):
    model = Document
    form_class = DocumentForm
    template_name = 'pets/document_form.html'

    def get_queryset(self):
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return Document.objects.filter(is_deleted=False)
        if user.role == 'vet':
            return Document.objects.filter(is_deleted=False)
        return Document.objects.filter(is_deleted=False).filter(
            Q(pet__owner=user)
            | Q(pet__co_owner_links__user=user, pet__co_owner_links__access_level='write')
        ).distinct()

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, 'Документ обновлён.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('home') + '#documents'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.object.pet
        ctx['title'] = 'Редактировать документ'
        return ctx


# ---------- НАПОМИНАНИЯ ----------

class ReminderCreateView(SubscriptionRequiredMixin, PetAccessMixin, CreateView):
    model = Reminder
    form_class = ReminderForm
    template_name = 'pets/reminder_form.html'

    def form_valid(self, form):
        form.instance.pet = self.pet
        form.instance.created_by = self.request.user
        messages.success(self.request, 'Напоминание добавлено.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('home') + '#reminders'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.pet
        ctx['title'] = 'Добавить напоминание'
        return ctx


class ReminderUpdateView(SubscriptionRequiredMixin, UpdateView):
    model = Reminder
    form_class = ReminderForm
    template_name = 'pets/reminder_form.html'

    def get_queryset(self):
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return Reminder.objects.all()
        if user.role == 'vet':
            return Reminder.objects.all()
        return Reminder.objects.filter(
            Q(pet__owner=user)
            | Q(pet__co_owner_links__user=user, pet__co_owner_links__access_level='write')
        ).distinct()

    def form_valid(self, form):
        messages.success(self.request, 'Напоминание обновлено.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('home') + '#reminders'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.object.pet
        ctx['title'] = 'Редактировать напоминание'
        return ctx


class ReminderDeleteView(SubscriptionRequiredMixin, DeleteView):
    model = Reminder
    template_name = 'pets/confirm_delete.html'

    def get_queryset(self):
        user = self.request.user
        if user.is_staff or user.is_superuser:
            return Reminder.objects.all()
        if user.role == 'vet':
            return Reminder.objects.all()
        return Reminder.objects.filter(
            Q(pet__owner=user)
            | Q(pet__co_owner_links__user=user, pet__co_owner_links__access_level='write')
        ).distinct()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['object_type'] = 'напоминание'
        ctx['cancel_url'] = reverse('home') + '#reminders'
        return ctx

    def get_success_url(self):
        return reverse('home') + '#reminders'

    def form_valid(self, form):
        messages.success(self.request, 'Напоминание удалено.')
        return super().form_valid(form)
    
class VetDashboardView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    template_name = 'vet/dashboard.html'

    def test_func(self):
        return self.request.user.role == 'vet'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        accesses = VetAccess.objects.filter(vet=self.request.user).select_related('pet', 'pet__owner')
        ctx['accesses'] = accesses
        ctx['patients'] = [a.pet for a in accesses]
        ctx['patients_count'] = len(ctx['patients'])
        ctx['today'] = timezone.now().date()
        ctx['today_reminders'] = Reminder.objects.filter(
            pet__in=ctx['patients'],
            date=timezone.now().date(),
            status='pending'
        ).select_related('pet', 'pet__owner')
        return ctx
    
from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required


@login_required
@subscription_required
def home_view(request):
    """Главная страница пользователя. Ветеринар редиректится в свой кабинет."""
    if request.user.role == 'vet':
        return redirect('vet_dashboard')

    user = request.user
    pets = (user.pets.all() | user.co_owned_pets.all()).distinct().order_by('name')

    documents = Document.objects.filter(pet__in=pets, is_deleted=False).order_by('-date')
    deleted_documents = Document.objects.filter(pet__in=pets, is_deleted=True).order_by('-deleted_at')
    reminders = Reminder.objects.filter(pet__in=pets).order_by('date', 'time')
    folders = Folder.objects.filter(owner=user).order_by('name')

    stats = {
        'pets': pets.count(),
        'documents': documents.count(),
        'reminders': reminders.filter(status=Reminder.Status.PENDING).count(),
    }

    pets_filter = [{'id': p.id, 'name': p.name} for p in pets]

    # Для удобства JS: список папок и parent_id
    folders_json = [
        {
            'id': f.id,
            'name': f.name,
            'parent_id': f.parent_id,
            'documents_count': f.documents.filter(is_deleted=False).count(),
        }
        for f in folders
    ]

    reminders_json = [
        {
            'id': r.id,
            'title': r.title,
            'date': r.date.isoformat(),
            'time': r.time.strftime('%H:%M') if r.time else '',
            'pet_name': r.pet.name,
            'type': r.reminder_type,
            'type_display': r.get_reminder_type_display(),
            'status': r.status,
            'status_display': r.get_status_display(),
            'description': r.description or '',
        }
        for r in reminders
    ]
    
    profile_form = UserProfileForm(instance=user)
    notification_form = NotificationSettingsForm(instance=user)

    upcoming_reminders = reminders.filter(
        status=Reminder.Status.PENDING,
        date__gte=timezone.now().date()
    )[:5]
    
    context = {
        'pets': pets,
        'documents': documents,
        'deleted_documents': deleted_documents,
        'reminders': reminders,
        'stats': stats,
        'pets_filter': pets_filter,
        'folders': folders,
        'folders_json': folders_json,
        'upcoming_reminders': upcoming_reminders,
        'reminders_json': reminders_json,
        'profile_form': profile_form,
        'notification_form': notification_form,
    }
    return render(request, 'home.html', context)


@login_required
@subscription_required
def document_move(request, pk):
    """POST — перемещает документ в папку (или из папки)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Только POST'}, status=405)

    doc = get_object_or_404(Document, pk=pk)
    user = request.user

    if not (doc.pet.owner == user or user in doc.pet.co_owners.all()):
        return JsonResponse({'error': 'Нет доступа'}, status=403)

    folder_id = request.POST.get('folder_id', '').strip()
    if folder_id:
        folder = get_object_or_404(Folder, pk=folder_id, owner=user)
        doc.folder = folder
    else:
        doc.folder = None
    doc.save(update_fields=['folder'])
    return JsonResponse({'ok': True})
    
class VetPatientCardView(LoginRequiredMixin, UserPassesTestMixin, DetailView):
    model = Pet
    template_name = 'vet/patient_card.html'
    context_object_name = 'pet'

    def test_func(self):
        pet = self.get_object()
        return self.request.user.role == 'vet' and pet.can_view(self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        pet = self.get_object()
        user = self.request.user

        ctx['diagnoses'] = pet.diagnoses.order_by('-date')
        ctx['documents'] = pet.documents.filter(is_deleted=False).order_by('-date')
        ctx['reminders'] = pet.reminders.order_by('date', 'time')

        # Права
        ctx['can_edit'] = pet.can_edit(user)
        ctx['can_add'] = pet.can_add(user)

        # Уровень доступа
        access = VetAccess.objects.filter(vet=user, pet=pet).first()
        ctx['access'] = access
        ctx['access_level_display'] = access.get_access_level_display() if access else '—'

        return ctx
    
class VetMedicalRecordCreateView(LoginRequiredMixin, UserPassesTestMixin, CreateView):
    model = Diagnosis
    form_class = DiagnosisForm
    template_name = 'vet/medical_record.html'

    def test_func(self):
        return self.request.user.role == 'vet'

    def dispatch(self, request, *args, **kwargs):
        self.pet = get_object_or_404(Pet, pk=kwargs['pet_pk'])
        # Проверяем, что у ветеринара есть доступ
        if not self.pet.can_view(request.user):
            messages.error(request, 'Нет доступа к этому питомцу.')
            return redirect('vet_patient_search')
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        initial = super().get_initial()
        initial['new_health_status'] = self.pet.health_status
        return initial

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.pet = self.pet
        form.instance.vet = self.request.user  # ← всегда сам ветеринар

        new_status = form.cleaned_data.get('new_health_status')
        if new_status and new_status != self.pet.health_status:
            self.pet.health_status = new_status
            self.pet.save(update_fields=['health_status'])

        messages.success(self.request, 'Медицинская запись добавлена.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse_lazy('vet_patient_card', kwargs={'pk': self.pet.pk})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pet'] = self.pet
        return ctx
    
import uuid
from django.http import JsonResponse, FileResponse, Http404


@login_required
@subscription_required
def document_share(request, pk):
    """POST — генерирует (или возвращает) публичную ссылку на документ."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Только POST'}, status=405)

    doc = get_object_or_404(Document, pk=pk)
    user = request.user

    # Проверка доступа
    if not (
        doc.pet.owner == user
        or user in doc.pet.co_owners.all()
        or user.role == 'vet'
    ):
        return JsonResponse({'error': 'Нет доступа'}, status=403)

    if doc.is_deleted:
        return JsonResponse({'error': 'Документ в корзине'}, status=400)

    if not doc.share_token or not doc.is_public:
        doc.share_token = uuid.uuid4()
        doc.is_public = True
        doc.save(update_fields=['share_token', 'is_public'])

    url = request.build_absolute_uri(
        reverse('document_public', kwargs={'token': str(doc.share_token)})
    )
    return JsonResponse({'url': url, 'token': str(doc.share_token)})


def document_public(request, token):
    """Публичный доступ к файлу документа по токену."""
    try:
        doc = Document.objects.get(share_token=token, is_public=True)
    except Document.DoesNotExist:
        raise Http404('Документ не найден или ссылка отозвана')

    if doc.is_deleted:
        raise Http404('Документ больше не доступен')

    if not doc.file:
        raise Http404('Файл отсутствует')

    # Отдаём файл как вложение (или inline — параметром)
    as_attachment = request.GET.get('download') == '1'
    return FileResponse(
        doc.file.open('rb'),
        as_attachment=as_attachment,
        filename=doc.file.name.split('/')[-1],
    )
    
@login_required
@subscription_required
def document_unshare(request, pk):
    if request.method != 'POST':
        return JsonResponse({'error': 'Только POST'}, status=405)
    doc = get_object_or_404(Document, pk=pk)
    user = request.user
    if not (doc.pet.owner == user or user in doc.pet.co_owners.all()):
        return JsonResponse({'error': 'Нет доступа'}, status=403)
    doc.is_public = False
    doc.share_token = None
    doc.save(update_fields=['is_public', 'share_token'])
    return JsonResponse({'ok': True})

@login_required
@subscription_required
def user_search(request):
    """AJAX-поиск пользователей по email/имени для Select2."""
    q = request.GET.get('q', '').strip()
    qs = User.objects.filter(role='user').exclude(pk=request.user.pk)
    if q:
        qs = qs.filter(
            Q(email__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(username__icontains=q)
        )
    qs = qs.order_by('email')[:20]
    results = [
        {
            'id': u.pk,
            'text': f'{(u.get_full_name() or u.username)} — {u.email}',
            'email': u.email,
        }
        for u in qs
    ]
    return JsonResponse({'results': results})

from .forms import UserProfileForm, NotificationSettingsForm  # добавьте к существующим импортам


@login_required
def profile_update(request):
    """POST — обновление профиля и/или фото."""
    if request.method != 'POST':
        return redirect('home')
    form = UserProfileForm(request.POST, request.FILES, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, 'Профиль обновлён.')
    else:
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
    return redirect(reverse('home') + '#settings')


@login_required
def profile_photo_delete(request):
    """POST — удалить фото профиля."""
    if request.method != 'POST':
        return redirect('home')
    if request.user.photo:
        request.user.photo.delete(save=True)
        messages.success(request, 'Фото профиля удалено.')
    return redirect(reverse('home') + '#settings')


@login_required
def notification_settings_update(request):
    """POST — сохранение настроек уведомлений."""
    if request.method != 'POST':
        return redirect('home')
    form = NotificationSettingsForm(request.POST, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, 'Настройки уведомлений сохранены.')
    return redirect(reverse('home') + '#settings')


@login_required
def vet_patient_search(request):
    """Ветеринар ищет владельца по email."""
    if request.user.role != 'vet':
        return redirect('home')

    email_query = request.GET.get('email', '').strip()
    found_user = None
    pets = []

    if email_query:
        found_user = User.objects.filter(
            role='user', email__iexact=email_query
        ).first()
        if found_user:
            pets = Pet.objects.filter(owner=found_user).order_by('name')

    # Уже одобренные доступы и активные заявки
    existing_access = {}
    pending_requests = {}
    if found_user:
        for a in VetAccess.objects.filter(vet=request.user, pet__owner=found_user):
            existing_access[a.pet_id] = a.access_level
        for r in VetAccessRequest.objects.filter(
            vet=request.user, pet__owner=found_user, status='pending'
        ):
            pending_requests[r.pet_id] = r.access_level

    context = {
        'email_query': email_query,
        'found_user': found_user,
        'pets': pets,
        'existing_access': existing_access,
        'pending_requests': pending_requests,
    }
    return render(request, 'vet/patient_search.html', context)


@login_required
@subscription_required
def vet_request_access(request, pet_pk):
    """POST — создать заявку на доступ к питомцу."""
    if request.user.role != 'vet':
        return redirect('home')
    if request.method != 'POST':
        return redirect('vet_patient_search')

    pet = get_object_or_404(Pet, pk=pet_pk)
    level = request.POST.get('access_level', 'view')
    if level not in dict(VetAccessRequest.AccessLevel.choices):
        level = 'view'

    # Уже есть доступ?
    if VetAccess.objects.filter(vet=request.user, pet=pet).exists():
        messages.info(request, 'У вас уже есть доступ к этому питомцу.')
        return redirect('vet_patient_search')

    # Уже есть активная заявка?
    existing = VetAccessRequest.objects.filter(
        vet=request.user, pet=pet, status='pending'
    ).first()
    if existing:
        existing.access_level = level
        existing.message = request.POST.get('message', '')
        existing.save(update_fields=['access_level', 'message'])
        messages.info(request, 'Заявка обновлена.')
    else:
        VetAccessRequest.objects.create(
            vet=request.user,
            pet=pet,
            access_level=level,
            message=request.POST.get('message', ''),
        )
        messages.success(request, 'Заявка отправлена. Ожидайте подтверждения владельца.')

    return redirect('vet_patient_search')


@login_required
@subscription_required
def vet_requests_list(request):
    """Список заявок текущего ветеринара и выданных доступов."""
    if request.user.role != 'vet':
        return redirect('home')

    requests_qs = VetAccessRequest.objects.filter(vet=request.user).select_related('pet', 'pet__owner')
    accesses_qs = VetAccess.objects.filter(vet=request.user).select_related('pet', 'pet__owner')

    return render(request, 'vet/requests_list.html', {
        'requests': requests_qs,
        'accesses': accesses_qs,
    })


@login_required
@subscription_required
def vet_access_respond(request, pk, action):
    """POST — владелец одобряет/отклоняет заявку ветеринара."""
    if request.method != 'POST':
        return redirect('home')

    req = get_object_or_404(VetAccessRequest, pk=pk)
    if req.pet.owner != request.user:
        messages.error(request, 'Недостаточно прав.')
        return redirect('home')

    if action == 'approve':
        req.status = VetAccessRequest.Status.APPROVED
        req.responded_at = timezone.now()
        req.save(update_fields=['status', 'responded_at'])

        VetAccess.objects.update_or_create(
            vet=req.vet, pet=req.pet,
            defaults={'access_level': req.access_level},
        )
        messages.success(request, f'Доступ для {req.vet.get_full_name() or req.vet.username} одобрен.')
    elif action == 'reject':
        req.status = VetAccessRequest.Status.REJECTED
        req.responded_at = timezone.now()
        req.save(update_fields=['status', 'responded_at'])
        messages.success(request, 'Заявка отклонена.')

    return redirect(reverse('home') + '#notifications')


@login_required
@subscription_required
def reminder_update_status(request, pk):
    """POST — быстрое обновление статуса прошедшего напоминания из уведомлений."""
    if request.method != 'POST':
        return redirect('home')
    r = get_object_or_404(Reminder, pk=pk)
    if not r.pet.can_edit(request.user):
        messages.error(request, 'Нет доступа.')
        return redirect('home')

    new_status = request.POST.get('status', 'completed')
    if new_status in dict(Reminder.Status.choices):
        r.status = new_status
        r.save(update_fields=['status'])
        messages.success(request, 'Статус напоминания обновлён.')
    return redirect(reverse('home') + '#notifications')

@login_required
def clear_notifications(request):
    """POST — очищает все активные уведомления пользователя.
    Заявки ветеринаров помечает как «Отклонено»,
    прошедшим напоминаниям ставит статус «Пропущено»."""
    if request.method != 'POST':
        return redirect('home')

    user = request.user
    now = timezone.now()
    today = now.date()

    # 1. Заявки ветеринаров → отклоняем
    vet_count = VetAccessRequest.objects.filter(
        pet__owner=user,
        status=VetAccessRequest.Status.PENDING,
    ).update(
        status=VetAccessRequest.Status.REJECTED,
        responded_at=now,
    )
        # Уведомления ветеринарам об отклонении
    rejected_requests = VetAccessRequest.objects.filter(
        pet__owner=user,
        status=VetAccessRequest.Status.REJECTED,
        responded_at__gte=now - timedelta(seconds=10),  # только что отклонённые
    ).select_related('vet', 'pet')

    for req in rejected_requests:
        if not req.vet.notify_email:
            continue
        if req.vet.email:
            try:
                send_mail(
                    f'Заявка на доступ к {req.pet.name} отклонена',
                    f'Здравствуйте!\n\n'
                    f'Владелец отклонил ваш запрос на доступ к питомцу '
                    f'{req.pet.name}.\n\n— ВетЭнигма',
                    settings.DEFAULT_FROM_EMAIL,
                    [req.vet.email],
                )
            except Exception as e:
                logger.error('Не удалось отправить письмо ветеринару %s: %s', req.vet_id, e)
    # 2. Прошедшие напоминания → «Пропущено»
    pets = (user.pets.all() | user.co_owned_pets.all()).distinct()
    reminders_count = Reminder.objects.filter(
        pet__in=pets,
        status=Reminder.Status.PENDING,
        date__lt=today,
    ).update(status=Reminder.Status.MISSED)

    total = vet_count + reminders_count
    if total:
        messages.success(
            request,
            f'Уведомления очищены. Заявок отклонено: {vet_count}, '
            f'напоминаний помечено как «Пропущено»: {reminders_count}.'
        )
    else:
        messages.info(request, 'Уведомлений не было.')

    return redirect(reverse('home') + '#notifications')

@login_required
def vet_register_redirect(request):
    """Публичная страница /register/vet/ — редирект на инфо-страницу."""
    return render(request, 'auth/vet_register_required.html')


def vet_register_by_token(request, token):
    """Регистрация ветеринара по одноразовой ссылке."""
    try:
        invite = VetInviteToken.objects.get(token=token)
    except VetInviteToken.DoesNotExist:
        return render(request, 'auth/vet_register_required.html', {
            'invalid_reason': 'not_found'
        })

    if invite.is_used:
        return render(request, 'auth/vet_register_required.html', {
            'invalid_reason': 'used'
        })
    if invite.is_expired:
        return render(request, 'auth/vet_register_required.html', {
            'invalid_reason': 'expired'
        })

    if request.method == 'POST':
        form = VetRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            VetProfile.objects.update_or_create(
                user=user,
                defaults={
                    'specialization': form.cleaned_data['specialization'],
                    'education': form.cleaned_data['education'],
                    'grad_year': form.cleaned_data['grad_year'],
                    'license_number': form.cleaned_data['license_number'],
                    'experience': form.cleaned_data['experience'],
                    'clinic': form.cleaned_data['clinic'],
                },
            )

            invite.used_at = timezone.now()
            invite.save(update_fields=['used_at'])

            # Стандартный код подтверждения email
            code_obj = EmailVerificationCode.issue_code(user)
            send_mail(
                'Подтверждение регистрации ветеринара в ВетЭнигмае',
                f'Здравствуйте, {user.first_name}!\n\n'
                f'Ваш код подтверждения: {code_obj.code}\n\n'
                f'Код действителен 15 минут.',
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
            )
            request.session['pending_user_id'] = user.id
            messages.success(request, 'На ваш email отправлен код подтверждения.')
            return redirect('verify_email')
    else:
        form = VetRegistrationForm()

    return render(request, 'auth/register_vet.html', {
        'form': form,
        'invite': invite,
    })


# ---------- Панель администратора ----------

@login_required
def admin_vet_invites(request):
    """Панель управления приглашениями ветеринаров."""
    if not request.user.is_staff:
        messages.error(request, 'Доступ только для администраторов.')
        return redirect('home')

    if request.method == 'POST':
        note = request.POST.get('note', '').strip()
        token = VetInviteToken.objects.create(
            created_by=request.user,
            note=note,
        )
        messages.success(request, 'Ссылка для приглашения создана.')
        return redirect('admin_vet_invites')

    tokens = VetInviteToken.objects.select_related('created_by').order_by('-created_at')

    # Формируем абсолютный URL для каждой ссылки
    tokens_with_url = [
        {
            'obj': t,
            'url': request.build_absolute_uri(
                reverse('vet_register_by_token', kwargs={'token': str(t.token)})
            ),
        }
        for t in tokens
    ]

    return render(request, 'admin_panel/vet_invites.html', {
        'tokens': tokens_with_url,
    })


@login_required
def admin_vet_invites_revoke(request, pk):
    """POST — отозвать/удалить ссылку."""
    if not request.user.is_staff:
        return redirect('home')
    if request.method == 'POST':
        VetInviteToken.objects.filter(pk=pk).delete()
        messages.success(request, 'Ссылка удалена.')
    return redirect('admin_vet_invites')


class ResendCodeByEmailView(FormView):
    form_class = ResendCodeByEmailForm
    template_name = 'auth/resend_code_by_email.html'
    success_url = reverse_lazy('verify_email')

    def form_valid(self, form):
        user = form.user
        # Удаляем старый код и создаём новый
        code_obj = EmailVerificationCode.issue_code(user)

        send_mail(
            'Новый код подтверждения — ВетЭнигма',
            f'Здравствуйте, {user.first_name or user.username}!\n\n'
            f'Ваш новый код подтверждения: {code_obj.code}\n\n'
            f'Код действителен 15 минут.',
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )

        # Восстанавливаем сессию, чтобы verify_email работал
        self.request.session['pending_user_id'] = user.id
        messages.success(self.request, 'Новый код отправлен на ваш email.')
        return super().form_valid(form)
    
# Информационно-правовые страницы публичны: гость должен иметь возможность
# прочитать соглашение/политику до регистрации и оплаты (требования 152-ФЗ
# и здравый смысл). Шаблоны не зависят от авторизации.
def consent(request):
    return render(request, "terms/consent.html")

def disclaimer(request):
    return render(request, "terms/disclaimer.html")

def cookies(request):
    return render(request, "terms/cookies.html")

def offer(request):
    return render(request, "terms/offer.html")

def terms(request):
    return render(request, "terms/terms.html")

def privacy(request):
    return render(request, "terms/privacy.html")

def help_page(request):
    return render(request, "help.html")

def _pdf_link_callback(uri, rel):
    """
    xhtml2pdf вызывает это для каждого src/href.
    Превращает /static/... и /media/... в абсолютные пути к файлам.
    """
    from urllib.parse import urlparse, unquote

    # Отбрасываем схему и хост, если прилетел абсолютный http(s) URL
    parsed = urlparse(uri)
    path = unquote(parsed.path) if parsed.scheme else uri

    # STATIC_URL: /static/fonts/... -> <STATICFILES_DIRS[0]>/fonts/...
    if path.startswith(settings.STATIC_URL):
        rel_path = path[len(settings.STATIC_URL):]
        base = settings.STATICFILES_DIRS[0] if settings.STATICFILES_DIRS else settings.STATIC_ROOT
        return str(Path(base) / rel_path)

    # MEDIA_URL: /media/... -> <MEDIA_ROOT>/...
    if path.startswith(settings.MEDIA_URL):
        rel_path = path[len(settings.MEDIA_URL):]
        return str(Path(settings.MEDIA_ROOT) / rel_path)

    # Уже абсолютный путь к файлу — отдаём как есть
    return uri


@staff_member_required
def pet_export_pdf(request, pk):
    """
    Полный экспорт карточки питомца в PDF (fpdf2).
    Доступно только администраторам (is_staff).
    """
    pet = get_object_or_404(
        Pet.objects.select_related('owner').prefetch_related(
            'co_owner_links__user',
            'diagnoses__vet',
            'documents__folder',
            'reminders__created_by',
        ),
        pk=pk,
    )

    diagnoses = list(pet.diagnoses.order_by('-date'))
    documents = list(pet.documents.filter(is_deleted=False).order_by('-date'))
    reminders = list(pet.reminders.order_by('-date', '-time'))
    co_owners = list(pet.co_owner_links.select_related('user').all())
    try:
        pdf_bytes = PetCardPDF(
            pet=pet,
            diagnoses=diagnoses,
            documents=documents,
            reminders=reminders,
            co_owners=co_owners,
            generated_at=timezone.now(),
            generated_by=request.user,
        ).build()
    except FileNotFoundError as e:
        logger.error('PDF: %s', e)
        messages.error(request, 'Шрифты для PDF не найдены. Обратитесь к администратору.')
        return redirect(reverse('pet_detail', kwargs={'pk': pet.pk}))
    except Exception as e:
        logger.exception('Ошибка генерации PDF для Pet#%s: %s', pet.pk, e)
        messages.error(request, 'Не удалось сформировать PDF.')
        return redirect(reverse('pet_detail', kwargs={'pk': pet.pk}))

    date_str = timezone.now().strftime('%Y%m%d')
    from urllib.parse import quote
    display_name = f'ВетЭнигма_карточка_{pet.name}_{date_str}.pdf'
    ascii_name = f'vetenigma_pet_{pet.pk}_{date_str}.pdf'

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(display_name)}"
    )
    return response



@staff_member_required
def admin_pets_list(request):
    """
    Панель администратора: список ВСЕХ питомцев всех владельцев.
    Поиск по:
      - кличке питомца,
      - ФИО владельца (по словам, нестрогий порядок),
      - email владельца,
      - телефону владельца,
      - username владельца,
      - совладельцам (ФИО, email).
    Доступно только is_staff.
    """
    q = (request.GET.get('q') or '').strip()

    pets = (
        Pet.objects
        .select_related('owner')
        .prefetch_related('co_owner_links__user')
        .order_by('-created_at')
    )

    if q:
        # Разбиваем запрос на слова и каждое слово обязательно должно найтись
        # где-то среди полей. Так «Иванов Иван» найдёт владельца с фамилией
        # Иванов и именем Иван, даже если в БД они хранятся по отдельности.
        search_q = Q()
        for part in q.split():
            part_q = (
                Q(name__icontains=part)
                | Q(owner__first_name__icontains=part)
                | Q(owner__last_name__icontains=part)
                | Q(owner__middle_name__icontains=part)
                | Q(owner__email__icontains=part)
                | Q(owner__phone__icontains=part)
                | Q(owner__username__icontains=part)
                | Q(co_owners__first_name__icontains=part)
                | Q(co_owners__last_name__icontains=part)
                | Q(co_owners__middle_name__icontains=part)
                | Q(co_owners__email__icontains=part)
            )
            search_q &= part_q

        pets = pets.filter(search_q).distinct()

        # Дополнительный матч по телефону без форматирования: +7 (999) 123-45-67 -> 9991234567
        digits_only = ''.join(ch for ch in q if ch.isdigit())
        if len(digits_only) >= 5:
            phone_digits_qs = pets.model.objects.filter(owner__phone__regex=r'[\d]+')
            # (осторожный матч — оставлен, но пока не активирую: сложно без annotate)

    total_count = pets.count()

    paginator = Paginator(pets, 30)
    page_obj = paginator.get_page(request.GET.get('page'))

    # Соберём querystring без параметра page — для ссылок пагинации
    qs_params = request.GET.copy()
    qs_params.pop('page', None)
    base_qs = qs_params.urlencode()

    return render(request, 'admin_panel/pets_list.html', {
        'page_obj': page_obj,
        'pets': page_obj,
        'q': q,
        'total_count': total_count,
        'base_qs': base_qs,
    })


import zipfile


@login_required
@subscription_required
def documents_zip_download(request):
    """
    Скачать все документы пользователя одним ZIP-архивом.
    Структура папок повторяет иерархию Folder пользователя.
    Документы без папки — в корне архива.
    В архив попадают все неудалённые документы всех питомцев,
    где пользователь — владелец или совладелец.
    """
    user = request.user

    # Питомцы пользователя (как в PetListView)
    pets_qs = Pet.objects.filter(
        Q(owner=user) | Q(co_owners=user)
    ).distinct()

    documents = list(
        Document.objects
        .filter(pet__in=pets_qs, is_deleted=False)
        .exclude(file='')
        .select_related('folder', 'pet')
        .order_by('folder__name', 'date')
    )

    if not documents:
        messages.info(request, 'У вас пока нет документов для выгрузки.')
        return redirect(reverse('home') + '#documents')

    # Все папки пользователя
    folders = list(
        Folder.objects.filter(owner=user).select_related('parent')
    )
    folders_by_id = {f.id: f for f in folders}

    # Считаем путь каждой папки: список имён от корня
    folder_path_cache = {}

    def build_folder_path(folder):
        if folder.id in folder_path_cache:
            return folder_path_cache[folder.id]

        # Защита от случайного цикла
        seen = set()
        chain = []
        cur = folder
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            chain.append(cur.name)
            cur = cur.parent

        path = list(reversed(chain))
        folder_path_cache[folder.id] = path
        return path

    # Готовим ZIP
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as zf:

        # 1. Все папки пользователя — даже пустые, чтобы структура сохранилась
        for folder in folders:
            path = build_folder_path(folder)
            archive_dir = '/'.join(path) + '/'
            # writestr с завершающим слэшем и пустым содержимым создаёт директорию
            zf.writestr(archive_dir, '')

        # 2. Документы
        used_paths = set()
        for doc in documents:
            if not doc.file:
                continue

            # Имя файла без путей Django-storage: documents/2025/03/15/report.pdf -> report.pdf
            original_name = Path(doc.file.name).name
            original_name = original_name.replace('/', '_').replace('\\', '_')

            # В какой папке архива его положить
            if doc.folder_id and doc.folder_id in folders_by_id:
                archive_dir = '/'.join(build_folder_path(doc.folder))
            else:
                archive_dir = ''

            full_path = f'{archive_dir}/{original_name}' if archive_dir else original_name

            # Разрешаем коллизии имён внутри одной директории
            if full_path in used_paths:
                stem = Path(original_name).stem
                suffix = Path(original_name).suffix
                i = 1
                while True:
                    candidate = f'{stem}_{i}{suffix}'
                    full_path = f'{archive_dir}/{candidate}' if archive_dir else candidate
                    if full_path not in used_paths:
                        break
                    i += 1

            used_paths.add(full_path)

            try:
                with doc.file.open('rb') as fh:
                    zf.writestr(full_path, fh.read())
            except Exception as e:
                logger.error(
                    'ZIP: не удалось добавить документ #%s (%s): %s',
                    doc.pk, doc.file.name, e,
                )

    buffer.seek(0)

    date_str = timezone.now().strftime('%Y%m%d_%H%M')
    filename = f'vetenigma_documents_{date_str}.zip'

    response = HttpResponse(buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Content-Length'] = str(len(response.content))
    return response

@login_required
def vet_profile_edit(request):
    """Редактирование профиля ветеринара: личные + профессиональные данные."""
    if request.user.role != 'vet':
        messages.error(request, 'Раздел доступен только ветеринарам.')
        return redirect('home')

    vet_profile, _ = VetProfile.objects.get_or_create(
        user=request.user,
        defaults={
            'specialization': VetProfile.Specialization.THERAPIST,
            'education': '',
            'grad_year': timezone.now().year,
            'license_number': '',
            'experience': 0,
            'clinic': '',
        },
    )

    if request.method == 'POST':
        user_form = VetUserForm(request.POST, request.FILES, instance=request.user)
        profile_form = VetProfileInfoForm(request.POST, instance=vet_profile)

        if user_form.is_valid() and profile_form.is_valid():
            user_form.save()
            profile_form.save()
            messages.success(request, 'Профиль обновлён.')
            return redirect('vet_profile_edit')
        else:
            for errs in list(user_form.errors.values()) + list(profile_form.errors.values()):
                for e in errs:
                    messages.error(request, e)
    else:
        user_form = VetUserForm(instance=request.user)
        profile_form = VetProfileInfoForm(instance=vet_profile)

    return render(request, 'vet/profile.html', {
        'user_form': user_form,
        'profile_form': profile_form,
        'vet_profile': vet_profile,
    })

@login_required
def vet_access_revoke(request, pk):
    """
    POST — владелец отзывает доступ ветеринара к своему питомцу.
    Удаляет VetAccess и связанную одобренную заявку.
    Отправляет письмо ветеринару (если у него включены уведомления).
    """
    if request.method != 'POST':
        return redirect('home')

    access = get_object_or_404(
        VetAccess.objects.select_related('vet', 'pet', 'pet__owner'),
        pk=pk,
    )
    if access.pet.owner != request.user:
        messages.error(request, 'Недостаточно прав.')
        return redirect('home')

    vet = access.vet
    pet = access.pet
    vet_name = vet.get_full_name() or vet.username

    # Удаляем доступ и связанную одобренную заявку (если была),
    # чтобы ветеринар мог отправить новую заявку.
    access.delete()
    VetAccessRequest.objects.filter(
        vet=vet, pet=pet,
        status=VetAccessRequest.Status.APPROVED,
    ).delete()

    # Уведомление ветеринару
    if vet.notify_email and vet.email:
        try:
            send_mail(
                f'Доступ к питомцу {pet.name} отозван',
                (
                    f'Здравствуйте, {vet.get_full_name() or vet.username}!\n\n'
                    f'Владелец отозвал ваш доступ к питомцу {pet.name}.\n'
                    f'Если это ошибка — свяжитесь с владельцем и отправьте новую заявку.\n\n'
                    f'— ВетЭнигма'
                ),
                settings.DEFAULT_FROM_EMAIL,
                [vet.email],
            )
        except Exception as e:
            logger.error('Не удалось отправить письмо об отзыве доступа вету %s: %s', vet.pk, e)

    messages.success(request, f'Доступ ветеринара {vet_name} к питомцу {pet.name} отозван.')
    return redirect(reverse('pet_detail', kwargs={'pk': pet.pk}))


@login_required
def vet_access_self_revoke(request, pk):
    """
    POST — ветеринар сам отказывается от доступа к питомцу.
    """
    if request.method != 'POST':
        return redirect('vet_requests_list')
    if request.user.role != 'vet':
        return redirect('home')

    access = get_object_or_404(
        VetAccess.objects.select_related('pet', 'pet__owner'),
        pk=pk, vet=request.user,
    )
    pet = access.pet
    access.delete()

    # На всякий случай чистим одобренную заявку
    VetAccessRequest.objects.filter(
        vet=request.user, pet=pet,
        status=VetAccessRequest.Status.APPROVED,
    ).delete()

    messages.success(request, f'Вы отказались от доступа к питомцу {pet.name}.')
    return redirect('vet_requests_list')