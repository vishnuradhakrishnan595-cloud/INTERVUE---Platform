from django.contrib import admin

from .models import EmailMessage, EmailNotification, EmailVerification


@admin.register(EmailVerification)
class EmailVerificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "created_at",
        "expires_at",
        "attempts",
        "is_verified",
        "is_used",
    )
    list_filter = ("is_verified", "is_used")
    search_fields = ("user__email",)


@admin.register(EmailNotification)
class EmailNotificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "subject",
        "notification_type",
        "is_sent",
        "is_read",
        "created_at",
    )
    list_filter = (
        "notification_type",
        "is_sent",
        "is_read",
    )
    search_fields = ("user__email", "subject")


@admin.register(EmailMessage)
class EmailMessageAdmin(admin.ModelAdmin):
    list_display = (
        "subject",
        "recipient_email",
        "notification_type",
        "status",
        "brevo_message_id",
        "created_at",
        "sent_at",
    )
    list_filter = ("status", "notification_type", "company")
    search_fields = ("subject", "recipient_email", "sender_email", "brevo_message_id")
    readonly_fields = (
        "brevo_message_id",
        "failure_details",
        "sent_at",
        "delivered_at",
        "created_at",
    )
