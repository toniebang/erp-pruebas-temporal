from django.urls import path

from . import (
    dashboard_access,
    dashboard_activity,
    invitations,
    memberships,
    notices,
    password_reset,
    profile,
    two_factor_views,
    views,
)

urlpatterns = [
    path("notices/", notices.NoticesView.as_view(), name="notices"),
    path("health/", views.HealthView.as_view(), name="health"),
    path("auth/login/", views.LoginView.as_view(), name="auth-login"),
    path("auth/refresh/", views.RefreshView.as_view(), name="auth-refresh"),
    path("auth/logout/", views.LogoutView.as_view(), name="auth-logout"),
    path("auth/logout-all/", views.LogoutAllView.as_view(), name="auth-logout-all"),
    # Contraseña olvidada y cambio de contraseña (apps.core.password_reset).
    path(
        "auth/password/forgot/",
        password_reset.PasswordForgotView.as_view(),
        name="password-forgot",
    ),
    path("auth/password/reset/", password_reset.PasswordResetView.as_view(), name="password-reset"),
    path(
        "auth/password/change/",
        password_reset.PasswordChangeView.as_view(),
        name="password-change",
    ),
    # Verificación en dos pasos (apps.core.two_factor).
    path(
        "auth/login/verify/", two_factor_views.LoginVerifyView.as_view(), name="auth-login-verify"
    ),
    path("auth/2fa/", two_factor_views.TwoFactorView.as_view(), name="two-factor"),
    path("auth/2fa/setup/", two_factor_views.TwoFactorSetupView.as_view(), name="two-factor-setup"),
    path(
        "auth/2fa/confirm/",
        two_factor_views.TwoFactorConfirmView.as_view(),
        name="two-factor-confirm",
    ),
    path(
        "auth/2fa/recovery-codes/",
        two_factor_views.TwoFactorRecoveryCodesView.as_view(),
        name="two-factor-recovery-codes",
    ),
    path(
        "auth/2fa/disable/",
        two_factor_views.TwoFactorDisableView.as_view(),
        name="two-factor-disable",
    ),
    path(
        "auth/2fa/forget-devices/",
        two_factor_views.TwoFactorForgetDevicesView.as_view(),
        name="two-factor-forget-devices",
    ),
    path(
        "memberships/<int:pk>/reset-two-factor/",
        memberships.MemberResetTwoFactor.as_view(),
        name="membership-reset-two-factor",
    ),
    path("me/", views.MeView.as_view(), name="me"),
    path("me/name/", profile.ProfileNameView.as_view(), name="me-name"),
    path("memberships/", memberships.MemberList.as_view(), name="membership-list"),
    path("memberships/<int:pk>/", memberships.MemberDetail.as_view(), name="membership-detail"),
    # Acceso al dashboard de Inicio (D-186): solo administradores.
    path(
        "memberships/<int:pk>/dashboard-access/",
        dashboard_access.DashboardAccessView.as_view(),
        name="membership-dashboard-access",
    ),
    # Columna de actividad del dashboard (D-187, P-C1): solo administradores.
    path(
        "dashboard/activity/",
        dashboard_activity.DashboardActivityView.as_view(),
        name="dashboard-activity",
    ),
    path("invitations/", invitations.InvitationListView.as_view(), name="invitation-list"),
    path(
        "invitations/lookup/",
        invitations.InvitationLookupView.as_view(),
        name="invitation-lookup",
    ),
    path(
        "invitations/accept/",
        invitations.InvitationAcceptView.as_view(),
        name="invitation-accept",
    ),
    path(
        "invitations/<int:pk>/",
        invitations.InvitationDetailView.as_view(),
        name="invitation-detail",
    ),
    path(
        "invitations/<int:pk>/resend/",
        invitations.InvitationResendView.as_view(),
        name="invitation-resend",
    ),
    path("audit-log/", views.AuditLogListView.as_view(), name="audit-log"),
    path("audit-log/people/", views.AuditLogPeopleView.as_view(), name="audit-log-people"),
]
