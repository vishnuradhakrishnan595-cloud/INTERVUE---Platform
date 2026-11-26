from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.html import escape

# Create your views here.

import hashlib
import uuid
import logging

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache

from rest_framework.permissions import AllowAny

from .models import GmailConnection
from .gmail_services import (
    create_google_oauth_flow,
    get_gmail_profile,
    encrypt_google_token,
    decrypt_google_token,
    send_gmail_message,
)

logger = logging.getLogger(__name__)

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.exceptions import ValidationError

from .models import EmailMessage, EmailNotification
from .serializers import (
    EmailMessageSerializer,
    VerifyEmailSerializer,
    NotificationSerializer,
)
from .services import (
    issue_email_verification,
    verify_email_otp
)


class SendVerificationOTPView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):

        try:
            issue_email_verification(request.user)

            return Response(
                {
                    "success": True,
                    "message": "Verification OTP sent to your email."
                },
                status=status.HTTP_200_OK
            )

        except ValueError as error:
            return Response(
                {"success": False, "message": str(error)},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        except Exception:
            return Response(
                {
                    "success": False,
                    "message": "Unable to send verification email."
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )


class VerifyEmailView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):

        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        success, message = verify_email_otp(
            request.user,
            serializer.validated_data["otp"]
        )

        if success:
            return Response(
                {
                    "success": True,
                    "message": message
                },
                status=status.HTTP_200_OK
            )

        return Response(
            {
                "success": False,
                "message": message
            },
            status=status.HTTP_400_BAD_REQUEST
        )


class MyNotificationsView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return EmailNotification.objects.filter(
            user=self.request.user
        )


class MarkNotificationReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, notification_id):

        try:
            notification = EmailNotification.objects.get(
                id=notification_id,
                user=request.user
            )

            notification.is_read = True
            notification.save(update_fields=["is_read"])

            return Response(
                {
                    "success": True,
                    "message": "Notification marked as read."
                },
                status=status.HTTP_200_OK
            )

        except EmailNotification.DoesNotExist:
            return Response(
                {
                    "success": False,
                    "message": "Notification not found."
                },
                status=status.HTTP_404_NOT_FOUND
            )


class EmailHistoryView(ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = EmailMessageSerializer

    def get_queryset(self):
        user = self.request.user

        if user.role == "super_admin":
            return EmailMessage.objects.all()

        if user.role == "candidate":
            return EmailMessage.objects.filter(recipient=user)

        if user.company_id:
            return EmailMessage.objects.filter(company_id=user.company_id)

        return EmailMessage.objects.none()


class BrevoWebhookView(APIView):
    permission_classes = []

    def post(self, request):
        expected = getattr(__import__("django.conf").conf.settings, "BREVO_WEBHOOK_SECRET", "")
        if expected:
            supplied = request.headers.get("X-Brevo-Webhook-Secret", "")
            if supplied != expected:
                return Response({"detail": "Invalid webhook secret."}, status=403)

        events = request.data if isinstance(request.data, list) else [request.data]
        updated = 0
        for event in events:
            message_id = str(event.get("message-id") or event.get("messageId") or "")
            event_name = str(event.get("event") or "").lower()
            if message_id and event_name in ("delivered", "delivery"):
                updated += EmailMessage.objects.filter(brevo_message_id=message_id).update(
                    status="delivered",
                    delivered_at=timezone.now(),
                )
        return Response({"updated": updated}, status=200)







# =========================================================
# GOOGLE GMAIL OAUTH CONNECTION
# =========================================================

GOOGLE_OAUTH_SALT = "intervue.google.gmail.oauth"


def get_google_oauth_cache_key(state):
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    return f"google_gmail_oauth_{state_hash}"


class GoogleGmailConnectView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):

        user = request.user

        # Only company admins and HR can connect company Gmail.
        if user.role not in ["company_admin", "hr"]:
            return Response(
                {"error": "Only Company Admin and HR can connect Gmail."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if not user.company_id:
            return Response(
                {"error": "Your account is not associated with a company."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            payload = {
                "user_id": str(user.pk),
                "company_id": str(user.company_id),
                "nonce": uuid.uuid4().hex,
            }

            state = signing.dumps(payload, salt=GOOGLE_OAUTH_SALT)

            cache_key = get_google_oauth_cache_key(state)

            if not cache.add(cache_key, True, timeout=600):
                return Response(
                    {"error": "Could not initialize Google authorization. Try again."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            flow = create_google_oauth_flow(state=state)

            authorization_url, returned_state = flow.authorization_url(
                access_type="offline",
                include_granted_scopes="true",
                prompt="consent",
            )

            return Response({
                "authorization_url": authorization_url,
                "message": "Google authorization URL generated successfully.",
            })

        except Exception:
            logger.exception("Google Gmail connection initialization failed.")

            return Response(
                {"error": "Unable to start Google Gmail connection."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        
# Brevo

class GoogleGmailCallbackView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):

        state = request.query_params.get("state")

        if not state:
            return gmail_callback_redirect("Missing OAuth state.")

        try:
            payload = signing.loads(
                state,
                salt=GOOGLE_OAUTH_SALT,
                max_age=600,
            )

        except signing.BadSignature:
            return gmail_callback_redirect("Invalid or expired OAuth state.")

        cache_key = get_google_oauth_cache_key(state)

        if not cache.get(cache_key):
            return gmail_callback_redirect("OAuth state expired or already used. Try connecting again.")

        cache.delete(cache_key)

        if request.query_params.get("error"):
            return gmail_callback_redirect("Google authorization was cancelled or denied.")

        User = get_user_model()

        user = User.objects.filter(
            pk=payload["user_id"],
            is_active=True,
        ).first()

        if not user:
            return gmail_callback_redirect("The requesting user could not be found.")

        if (
            str(user.company_id) != payload["company_id"]
            or user.role not in ["company_admin", "hr"]
        ):
            return gmail_callback_redirect("Company authorization could not be verified.")

        try:
            flow = create_google_oauth_flow(state=state)

            flow.fetch_token(
                authorization_response=request.build_absolute_uri()
            )

            credentials = flow.credentials

            google_email = get_gmail_profile(credentials)

            # Preserve the previous refresh token if Google
            # does not return a new one.
            previous_connection = GmailConnection.objects.filter(
                company_id=user.company_id
            ).first()

            refresh_token = credentials.refresh_token

            if not refresh_token and previous_connection:
                refresh_token = decrypt_google_token(
                    previous_connection.refresh_token
                )

            GmailConnection.objects.update_or_create(
                company_id=user.company_id,
                defaults={
                    "connected_by": user,
                    "google_email": google_email,
                    "access_token": encrypt_google_token(
                        credentials.token
                    ),
                    "refresh_token": encrypt_google_token(
                        refresh_token
                    ),
                    "token_expiry": credentials.expiry,
                    "scopes": list(
                        credentials.scopes or []
                    ),
                    "is_active": True,
                },
            )

            return gmail_callback_redirect(connected=True)

        except Exception:
            logger.exception("Google Gmail OAuth callback failed.")

            return gmail_callback_redirect("Unable to complete Google Gmail connection.")


# =========================================================
# GOOGLE GMAIL STATUS, DISCONNECT, AND SEND
# =========================================================

GMAIL_ALLOWED_ROLES = {"company_admin", "hr"}
GMAIL_ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}
GMAIL_MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024


def _require_gmail_company_user(user):
    if user.role not in GMAIL_ALLOWED_ROLES:
        raise DjangoValidationError("Only Company Admin and HR users can manage Gmail.")
    if not user.company_id:
        raise DjangoValidationError("Your account is not associated with a company.")


class GoogleGmailStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            _require_gmail_company_user(request.user)
        except DjangoValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        connection = GmailConnection.objects.filter(
            company_id=request.user.company_id,
            is_active=True,
        ).first()

        if not connection:
            return Response({"is_connected": False, "email": None})

        return Response({
            "is_connected": True,
            "email": connection.google_email,
        })


class GoogleGmailDisconnectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            _require_gmail_company_user(request.user)
        except DjangoValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        connection = GmailConnection.objects.filter(company_id=request.user.company_id).first()
        if not connection:
            return Response({"is_connected": False, "message": "Gmail is not connected."})

        connection.is_active = False
        connection.access_token = ""
        connection.refresh_token = ""
        connection.save(update_fields=["is_active", "access_token", "refresh_token", "updated_at"])

        return Response({"is_connected": False, "message": "Gmail disconnected successfully."})


class GoogleGmailSendEmailView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            _require_gmail_company_user(request.user)
        except DjangoValidationError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_403_FORBIDDEN)

        connection = GmailConnection.objects.filter(
            company_id=request.user.company_id,
            is_active=True,
        ).first()
        if not connection:
            return Response(
                {"error": "Company Gmail is not connected. Connect Gmail before sending."},
                status=status.HTTP_409_CONFLICT,
            )

        recipient_email = str(request.data.get("recipient_email") or "").strip()
        recipient_name = str(request.data.get("recipient_name") or "").strip()
        subject = str(request.data.get("subject") or "").strip()
        message = str(request.data.get("message") or "").strip()

        if not recipient_email:
            return Response({"error": "Recipient email is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_email(recipient_email)
        except DjangoValidationError:
            return Response({"error": "A valid recipient email is required."}, status=status.HTTP_400_BAD_REQUEST)

        if not subject:
            return Response({"error": "Subject is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not message:
            return Response({"error": "Email message is required."}, status=status.HTTP_400_BAD_REQUEST)

        attachment = request.FILES.get("attachment")
        if attachment:
            filename = str(attachment.name).replace("\\", "/").split("/")[-1].lower()
            import os
            extension = os.path.splitext(filename)[1]
            if extension not in GMAIL_ALLOWED_EXTENSIONS:
                return Response(
                    {"error": "Attachment must be a PDF, DOC, or DOCX file."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if attachment.size <= 0:
                return Response({"error": "Attachment cannot be empty."}, status=status.HTTP_400_BAD_REQUEST)
            if attachment.size > GMAIL_MAX_ATTACHMENT_SIZE:
                return Response({"error": "Attachment exceeds the 10 MB size limit."}, status=status.HTTP_400_BAD_REQUEST)

        if any(ch in recipient_name for ch in "\r\n"):
            return Response({"error": "Recipient name is invalid."}, status=status.HTTP_400_BAD_REQUEST)

        message_record = EmailMessage.objects.create(
            sender=request.user,
            company=request.user.company,
            sender_email=connection.google_email,
            recipient_email=recipient_email,
            subject=subject,
            html_content=escape(message).replace("\n", "<br>"),
            text_content=message,
            notification_type="manual_gmail",
            status=EmailMessage.Status.PENDING,
        )

        try:
            result = send_gmail_message(
                connection,
                recipient_email,
                subject,
                message,
                recipient_name=recipient_name,
                attachment=attachment,
            )
            message_id = str(result.get("id") or "")
            message_record.status = EmailMessage.Status.ACCEPTED
            message_record.sent_at = timezone.now()
            message_record.brevo_message_id = message_id
            message_record.save(update_fields=["status", "sent_at", "brevo_message_id"])

            return Response({
                "success": True,
                "message": "Email sent successfully.",
                "message_id": message_id,
            })
        except Exception:
            logger.exception("Manual Gmail send failed for company %s", request.user.company_id)
            message_record.status = EmailMessage.Status.FAILED
            message_record.failure_details = "Gmail API delivery failed."
            message_record.save(update_fields=["status", "failure_details"])
            return Response(
                {"success": False, "error": "Unable to send the email through Gmail. Check the connection and try again."},
                status=status.HTTP_502_BAD_GATEWAY,
            )


def gmail_callback_redirect(error=None, connected=False):
    from urllib.parse import quote

    frontend_url = str(getattr(settings, "FRONTEND_URL", "http://localhost:5173")).rstrip("/")
    if error:
        return HttpResponseRedirect(
            f"{frontend_url}/email-integration?gmail_error={quote(str(error))}"
        )
    if connected:
        return HttpResponseRedirect(f"{frontend_url}/email-integration?gmail=connected")
    return HttpResponseRedirect(f"{frontend_url}/email-integration")
