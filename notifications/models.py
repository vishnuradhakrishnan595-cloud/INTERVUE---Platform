from django.db import models

# Create your models here.

from django.conf import settings
from django.db import models


class EmailVerification(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_verifications"
    )

    otp_hash = models.CharField(max_length=255)

    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    attempts = models.PositiveIntegerField(default=0)
    is_verified = models.BooleanField(default=False)
    is_used = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Email OTP - {self.user.email}"


class EmailNotification(models.Model):

    NOTIFICATION_TYPES = [
        ("general", "General"),
        ("registration", "Registration"),
        ("interview", "Interview"),
        ("application", "Application"),
        ("assessment", "Assessment"),
        ("offer", "Offer"),
        ("system", "System"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_notifications"
    )

    notification_type = models.CharField(
        max_length=40,
        choices=NOTIFICATION_TYPES,
        default="general"
    )

    subject = models.CharField(max_length=255)
    message = models.TextField()

    is_read = models.BooleanField(default=False)
    is_sent = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject} - {self.user.email}"


class EmailMessage(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted by Brevo"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Failed"

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sent_email_messages",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="received_email_messages",
    )
    company = models.ForeignKey(
        "accounts.Company",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="email_messages",
    )

    sender_email = models.EmailField()
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=255)
    html_content = models.TextField(blank=True)
    text_content = models.TextField(blank=True)
    notification_type = models.CharField(max_length=40, default="general", db_index=True)

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    brevo_message_id = models.CharField(max_length=255, blank=True, db_index=True)
    reply_to = models.EmailField(blank=True)
    cc = models.JSONField(default=list, blank=True)
    bcc = models.JSONField(default=list, blank=True)
    failure_details = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "-created_at"]),
            models.Index(fields=["company", "-created_at"]),
            models.Index(fields=["sender", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.subject} -> {self.recipient_email} ({self.status})"



# =========================================================
# GMAIL CONNECTION
# =========================================================

class GmailConnection(models.Model):

    company = models.OneToOneField(
        "accounts.Company",
        on_delete=models.CASCADE,
        related_name="gmail_connection"
    )

    connected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gmail_connections"
    )

    google_email = models.EmailField()

    # These tokens must be encrypted before being stored.
    access_token = models.TextField(blank=True)
    refresh_token = models.TextField(blank=True)

    token_expiry = models.DateTimeField(
        null=True,
        blank=True
    )

    scopes = models.JSONField(
        default=list,
        blank=True
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Gmail Connection"
        verbose_name_plural = "Gmail Connections"

    def __str__(self):
        return f"{self.google_email} - {self.company.name}"
