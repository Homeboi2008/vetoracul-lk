from django.urls import path
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.views import (
    PasswordResetDoneView, PasswordResetCompleteView
)
from . import views



urlpatterns = [
    # Главная
    path('', views.home_view, name='home'),

    # Аутентификация
    path('register/', views.RegisterView.as_view(), name='register'),
    path('register/vet/', views.vet_register_redirect, name='register_vet'),
    path('register/vet/<uuid:token>/', views.vet_register_by_token, name='vet_register_by_token'),
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', views.CustomLogoutView.as_view(), name='logout'),
    path('verify-email/', views.VerifyEmailView.as_view(), name='verify_email'),
    path('resend-code/', views.ResendCodeView.as_view(), name='resend_code'),
    path('profile/', views.ProfileView.as_view(), name='profile'),

    # Сброс пароля
    path('password-reset/', views.CustomPasswordResetView.as_view(), name='password_reset'),
    path('password-reset/done/', PasswordResetDoneView.as_view(
        template_name='auth/password_reset_done.html'), name='password_reset_done'),
    path('password-reset/<uidb64>/<token>/', views.CustomPasswordResetConfirmView.as_view(),
         name='password_reset_confirm'),
    path('password-reset/complete/', PasswordResetCompleteView.as_view(
        template_name='auth/password_reset_complete.html'), name='password_reset_complete'),

    # Питомцы
    path('pets/', views.PetListView.as_view(), name='pet_list'),
    path('pets/add/', views.PetCreateView.as_view(), name='pet_add'),
    path('pets/<int:pk>/', views.PetDetailView.as_view(), name='pet_detail'),
    path('pets/<int:pk>/edit/', views.PetUpdateView.as_view(), name='pet_edit'),
    path('pets/<int:pk>/delete/', views.PetDeleteView.as_view(), name='pet_delete'),

    # Диагнозы
    path('pets/<int:pet_pk>/diagnosis/add/', views.DiagnosisCreateView.as_view(), name='diagnosis_add'),
    path('diagnosis/<int:pk>/edit/', views.DiagnosisUpdateView.as_view(), name='diagnosis_edit'),
    path('diagnosis/<int:pk>/delete/', views.DiagnosisDeleteView.as_view(), name='diagnosis_delete'),

    # Документы
    path('pets/<int:pet_pk>/document/add/', views.DocumentCreateView.as_view(), name='document_add'),
    path('document/<int:pk>/edit/', views.DocumentUpdateView.as_view(), name='document_edit'),

    # Напоминания
    path('pets/<int:pet_pk>/reminder/add/', views.ReminderCreateView.as_view(), name='reminder_add'),
    path('reminder/<int:pk>/edit/', views.ReminderUpdateView.as_view(), name='reminder_edit'),
    path('reminder/<int:pk>/delete/', views.ReminderDeleteView.as_view(), name='reminder_delete'),

    # Кабинет / Папки
    path('cabinet/', views.FolderListView.as_view(), name='folder_list'),
    path('cabinet/folder/create/', views.FolderCreateView.as_view(), name='folder_create'),
    path('cabinet/folder/<int:pk>/', views.FolderDetailView.as_view(), name='folder_detail'),
    path('cabinet/folder/<int:pk>/edit/', views.FolderUpdateView.as_view(), name='folder_edit'),
    path('cabinet/folder/<int:pk>/delete/', views.FolderDeleteView.as_view(), name='folder_delete'),
    path('cabinet/trash/', views.TrashListView.as_view(), name='trash'),
    path('cabinet/trash/<int:pk>/restore/', views.DocumentRestoreView.as_view(), name='document_restore'),
    path('cabinet/trash/<int:pk>/delete/', views.DocumentPermanentDeleteView.as_view(), name='document_permanent_delete'),
    path('document/<int:pk>/delete/', views.DocumentSoftDeleteView.as_view(), name='document_soft_delete'),

    # Подписка
    path('subscription/', views.SubscriptionView.as_view(), name='subscription'),
    path('subscription/trial/start/', views.StartTrialView.as_view(), name='start_trial'),
    path('subscription/create/', views.CreateSubscriptionView.as_view(), name='create_subscription'),
    path('subscription/auto-renew/', views.ToggleAutoRenewView.as_view(), name='toggle_auto_renew'),
    path('subscription/card/delete/', views.DeleteSavedCardView.as_view(), name='delete_saved_card'),
    # Оплата ЮKassa: возврат пользователя и вебхук событий по платежам
    path('payment/status/<str:label>/', views.payment_status, name='payment_status'),
    path('payments/yookassa/notify/', views.yookassa_notify, name='yookassa_notify'),

    # Ветеринар
    path('vet/', views.VetDashboardView.as_view(), name='vet_dashboard'),
    path('vet/patient/<int:pk>/', views.VetPatientCardView.as_view(), name='vet_patient_card'),
    path('vet/patient/<int:pet_pk>/record/add/', views.VetMedicalRecordCreateView.as_view(), name='vet_medical_record_add'),
    
    path('document/<int:pk>/share/', views.document_share, name='document_share'),
    path('share/<uuid:token>/', views.document_public, name='document_public'),
    path('document/<int:pk>/unshare/', views.document_unshare, name='document_unshare'),
    path('document/<int:pk>/move/', views.document_move, name='document_move'),
    
    path('api/users/search/', views.user_search, name='user_search'),
    
    path('profile/update/', views.profile_update, name='profile_update'),
    path('profile/photo/delete/', views.profile_photo_delete, name='profile_photo_delete'),
    path('profile/notifications/', views.notification_settings_update, name='notification_settings_update'),
    
        # Ветеринар: поиск пациента и заявки
    path('vet/search/', views.vet_patient_search, name='vet_patient_search'),
    path('vet/pet/<int:pet_pk>/request/', views.vet_request_access, name='vet_request_access'),
    path('vet/requests/', views.vet_requests_list, name='vet_requests_list'),

    # Владелец: ответ на заявку
    path('vet-access/<int:pk>/<str:action>/', views.vet_access_respond, name='vet_access_respond'),

    # Обновление статуса прошедшего напоминания из уведомлений
    path('reminder/<int:pk>/update-status/', views.reminder_update_status, name='reminder_update_status'),
    path('notifications/clear/', views.clear_notifications, name='clear_notifications'),
    
        # Панель администратора — приглашения ветеринаров
    path('admin-panel/vet-invites/', views.admin_vet_invites, name='admin_vet_invites'),
    path('admin-panel/vet-invites/<int:pk>/revoke/', views.admin_vet_invites_revoke, name='admin_vet_invites_revoke'),
    path('resend-code-by-email/', views.ResendCodeByEmailView.as_view(), name='resend_code_by_email'),

    path('consent', views.consent, name='consent'),
    path('disclaimer', views.disclaimer, name='disclaimer'),
    path('cookies', views.cookies, name='cookies'),
    path('offer', views.offer, name='offer'),
    path('terms', views.terms, name='terms'),
    path('privacy', views.privacy, name='privacy'),
    path('help', views.help_page, name='help'),
    path('admin-panel/pet/<int:pk>/export-pdf/', views.pet_export_pdf, name='pet_export_pdf'),
    path('admin-panel/pets/', views.admin_pets_list, name='admin_pets_list'),
    path('documents/download-all/', views.documents_zip_download, name='documents_zip_download'),
    path('vet/profile/', views.vet_profile_edit, name='vet_profile_edit'),
    path('vet-access/<int:pk>/revoke/', views.vet_access_revoke, name='vet_access_revoke'),
    path('vet-access/<int:pk>/self-revoke/', views.vet_access_self_revoke, name='vet_access_self_revoke'),
]