from django.urls import path

from .views import (
    EmailHistoryView,
    SendVerificationOTPView,
    VerifyEmailView,
    MyNotificationsView,
    MarkNotificationReadView,
    BrevoWebhookView,
    GoogleGmailConnectView,
    GoogleGmailCallbackView,
    GoogleGmailStatusView,
    GoogleGmailDisconnectView,
    GoogleGmailSendEmailView,
)

urlpatterns = [
    path(
        "send-otp/",
        SendVerificationOTPView.as_view(),
        name="send-verification-otp"
    ),

    path(
        "verify-email/",
        VerifyEmailView.as_view(),
        name="verify-email"
    ),

    path(
        "my-notifications/",
        MyNotificationsView.as_view(),
        name="my-notifications"
    ),

    path(
        "mark-read/<int:notification_id>/",
        MarkNotificationReadView.as_view(),
        name="mark-notification-read"
    ),

    path(
        "email-history/",
        EmailHistoryView.as_view(),
        name="email-history"
    ),

    path(
        "brevo-webhook/",
        BrevoWebhookView.as_view(),
        name="brevo-webhook"
    ),

    path(
        "google/connect/",
        GoogleGmailConnectView.as_view(),
        name="google-gmail-connect"
    ),

    path(
        "google/callback/",
        GoogleGmailCallbackView.as_view(),
        name="google-gmail-callback"
    ),

    path(
        "google/status/",
        GoogleGmailStatusView.as_view(),
        name="google-gmail-status"
    ),

    path(
        "google/disconnect/",
        GoogleGmailDisconnectView.as_view(),
        name="google-gmail-disconnect"
    ),

    path(
        "google/send-email/",
        GoogleGmailSendEmailView.as_view(),
        name="google-gmail-send-email"
    ),
]
