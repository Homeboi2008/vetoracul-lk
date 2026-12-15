from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse


class SubscriptionRequiredMixin(LoginRequiredMixin):
    """Доступ к платному функционалу только при активной подписке или
    действующем пробном периоде. Ветеринары проходят всегда.

    Реализован через dispatch(), а не через UserPassesTestMixin, чтобы
    корректно сочетаться с представлениями, у которых уже есть свой
    test_func (например, проверка владения питомцем) — оба условия
    применяются независимо.

    При отсутствии доступа пользователь перенаправляется на страницу
    подписки с понятным уведомлением. Данные НЕ удаляются — блокируется
    только доступ.
    """

    def dispatch(self, request, *args, **kwargs):
        # Сначала авторизация (обработка анонимных пользователей).
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)

        user = request.user
        allowed = (
            user.role == 'vet'
            or user.is_staff  # администраторы/суперпользователи не ограничиваются
            or user.has_active_subscription()
        )
        if not allowed:
            if user.trial_started_at is not None:
                messages.warning(
                    request,
                    'Срок действия вашей подписки истёк. Все данные сохранены — '
                    'оплатите подписку, чтобы снова получить доступ ко всем функциям.'
                )
            else:
                messages.info(
                    request,
                    'Для доступа к этому разделу нужна подписка. Активируйте '
                    'бесплатный пробный период на 7 дней или выберите тариф.'
                )
            return redirect(reverse('subscription'))

        return super().dispatch(request, *args, **kwargs)


def subscription_required(view_func):
    """Декоратор-аналог SubscriptionRequiredMixin для function-based view."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        allowed = (
            user.role == 'vet'
            or user.is_staff
            or user.has_active_subscription()
        )
        if not allowed:
            if user.trial_started_at is not None:
                messages.warning(
                    request,
                    'Срок действия вашей подписки истёк. Все данные сохранены — '
                    'оплатите подписку, чтобы снова получить доступ ко всем функциям.'
                )
            else:
                messages.info(
                    request,
                    'Для доступа к этому разделу нужна подписка. Активируйте '
                    'бесплатный пробный период на 7 дней или выберите тариф.'
                )
            return redirect(reverse('subscription'))
        return view_func(request, *args, **kwargs)

    return _wrapped
