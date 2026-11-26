from rest_framework import serializers

from .models import EmailMessage, EmailNotification


class VerifyEmailSerializer(serializers.Serializer):
    otp = serializers.CharField(
        min_length=6,
        max_length=6
    )

    def validate_otp(self, value):
        if not value.isdigit():
            raise serializers.ValidationError(
                "OTP must contain only numbers."
            )
        return value


class NotificationSerializer(serializers.ModelSerializer):

    class Meta:
        model = EmailNotification
        fields = [
            "id",
            "notification_type",
            "subject",
            "message",
            "is_read",
            "is_sent",
            "created_at",
            "sent_at",
        ]
        read_only_fields = fields


class EmailMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailMessage
        fields = [
            "id",
            "sender_email",
            "recipient_email",
            "subject",
            "notification_type",
            "status",
            "brevo_message_id",
            "reply_to",
            "cc",
            "bcc",
            "failure_details",
            "created_at",
            "sent_at",
            "delivered_at",
        ]
        read_only_fields = fields
