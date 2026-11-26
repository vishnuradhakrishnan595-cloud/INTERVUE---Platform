import base64
import logging
import secrets
from datetime import timedelta

import requests
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import escape

from .models import EmailMessage, EmailNotification, EmailVerification

logger = logging.getLogger(__name__)

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
BREVO_TIMEOUT_SECONDS = 15
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024


class BrevoEmailError(Exception):
    """Safe exception for Brevo delivery configuration and request failures."""


def _validate_recipient(value):
    if not isinstance(value, str) or not value.strip():
        raise BrevoEmailError("Recipient email is required.")

    try:
        validate_email(value.strip())
    except ValidationError as exc:
        raise BrevoEmailError("A valid recipient email is required.") from exc

    return value.strip()


def _normalize_recipients(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    return [_validate_recipient(item) for item in value]


def _render_email_template(title, greeting, content, action_label=None, action_url=None):
    return render_to_string(
        "notifications/email_base.html",
        {
            "title": title,
            "greeting": greeting,
            "content": content,
            "action_label": action_label,
            "action_url": action_url,
            "support_email": getattr(settings, "INTERVUE_SUPPORT_EMAIL", None),
        },
    )


def _prepare_attachment(attachment):
    """
    Accepted formats:
      - Django FieldFile / uploaded file with .name and .read()
      - dict with name/content/url? only in-memory content is supported
      - tuple (name, bytes)
    """
    if isinstance(attachment, tuple) and len(attachment) == 2:
        name, content = attachment
    elif isinstance(attachment, dict):
        name = attachment.get("name") or attachment.get("filename")
        content = attachment.get("content")
        if isinstance(content, str):
            content = content.encode("utf-8")
    else:
        name = getattr(attachment, "name", None)
        content = getattr(attachment, "read", lambda: None)()

    if not name:
        raise BrevoEmailError("Attachment name is required.")

    filename = str(name).replace("\\", "/").split("/")[-1]
    if not filename:
        raise BrevoEmailError("Attachment name is required.")

    if content is None:
        raise BrevoEmailError("Attachment content is required.")
    if hasattr(content, "getvalue"):
        content = content.getvalue()

    if not isinstance(content, (bytes, bytearray, memoryview)):
        raise BrevoEmailError("Attachment content must be binary data.")

    content = bytes(content)
    if not content:
        raise BrevoEmailError("Attachment cannot be empty.")
    if len(content) > MAX_ATTACHMENT_SIZE:
        raise BrevoEmailError("Attachment exceeds the 10 MB size limit.")

    return {"name": filename, "content": base64.b64encode(content).decode("ascii")}


def send_html_email(
    to_email,
    subject,
    html_content,
    *,
    text_content=None,
    cc=None,
    bcc=None,
    reply_to=None,
    attachments=None,
    sender_user=None,
    recipient_user=None,
    company=None,
    notification_type="general",
):
    """Send one transactional email through Brevo and return the provider response."""
    api_key = getattr(settings, "BREVO_API_KEY", "")
    sender_email = getattr(settings, "BREVO_SENDER_EMAIL", "")
    sender_name = getattr(settings, "BREVO_SENDER_NAME", "INTERVUE")

    if not api_key:
        raise BrevoEmailError("Brevo API key is not configured.")
    if not sender_email:
        raise BrevoEmailError("Brevo sender email is not configured.")

    recipient = _validate_recipient(to_email)
    recipients = _normalize_recipients(cc)
    blind_recipients = _normalize_recipients(bcc)

    message = EmailMessage.objects.create(
        sender=sender_user,
        recipient=recipient_user,
        company=company,
        sender_email=sender_email,
        recipient_email=recipient,
        subject=str(subject),
        html_content=str(html_content),
        text_content=str(text_content or ""),
        notification_type=notification_type,
        status=EmailMessage.Status.PENDING,
        reply_to=_validate_recipient(reply_to) if reply_to else "",
        cc=recipients,
        bcc=blind_recipients,
    )

    payload = {
        "sender": {"name": str(sender_name), "email": sender_email},
        "to": [{"email": recipient}],
        "subject": str(subject),
        "htmlContent": str(html_content),
    }

    if text_content:
        payload["textContent"] = str(text_content)
    if recipients:
        payload["cc"] = [{"email": email} for email in recipients]
    if blind_recipients:
        payload["bcc"] = [{"email": email} for email in blind_recipients]
    if reply_to:
        payload["replyTo"] = {"email": _validate_recipient(reply_to)}

    if attachments:
        if isinstance(attachments, (tuple, dict)):
            attachments = [attachments]
        payload["attachment"] = [_prepare_attachment(item) for item in attachments]

    headers = {
        "accept": "application/json",
        "api-key": api_key,
        "content-type": "application/json",
    }

    try:
        response = requests.post(
            BREVO_EMAIL_URL,
            headers=headers,
            json=payload,
            timeout=BREVO_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        result = response.json()
        message_id = ""
        if isinstance(result, dict):
            message_id = str(result.get("messageId") or "")
            if not message_id and isinstance(result.get("messageIds"), list):
                message_id = str(result["messageIds"][0]) if result["messageIds"] else ""
        message.status = EmailMessage.Status.ACCEPTED
        message.brevo_message_id = message_id
        message.sent_at = timezone.now()
        message.save(update_fields=["status", "brevo_message_id", "sent_at"])
        logger.info("Email accepted by Brevo for recipient %s", recipient)
        return result
    except requests.Timeout as exc:
        message.status = EmailMessage.Status.FAILED
        message.failure_details = "Brevo request timed out."
        message.save(update_fields=["status", "failure_details"])
        logger.error("Brevo email request timed out")
        raise BrevoEmailError("Brevo did not respond before the timeout.") from exc
    except requests.RequestException as exc:
        status_code = getattr(exc.response, "status_code", None)
        message.status = EmailMessage.Status.FAILED
        message.failure_details = (
            f"Brevo request failed with HTTP status {status_code}."
            if status_code
            else "Brevo request failed."
        )
        message.save(update_fields=["status", "failure_details"])
        logger.error("Brevo email request failed with status %s", status_code)
        raise BrevoEmailError("Brevo rejected or could not accept the email.") from exc


def send_email(to_email, subject, html_content, **kwargs):
    """Backward-compatible Brevo HTML email helper."""
    return send_html_email(to_email, subject, html_content, **kwargs)


def send_email_with_attachment(to_email, subject, html_content, attachments, **kwargs):
    return send_html_email(
        to_email,
        subject,
        html_content,
        attachments=attachments,
        **kwargs,
    )


def send_intervue_email(to_email, subject, message):
    """Backward-compatible helper. Routes plaintext calls through Brevo."""
    escaped_message = escape(str(message)).replace("\n", "<br>")
    html = _render_email_template(
        title=subject,
        greeting="Hello,",
        content=f"<p>{escaped_message}</p>",
    )
    return send_html_email(to_email, subject, html, text_content=str(message))


def send_notification_email(
    user,
    subject,
    message,
    notification_type="general",
    html_content=None,
    sender_user=None,
    company=None,
    attachments=None,
):
    notification = EmailNotification.objects.create(
        user=user,
        notification_type=notification_type,
        subject=subject,
        message=message,
    )

    escaped_message = escape(str(message)).replace("\n", "<br>")
    html = html_content or _render_email_template(
        title=subject,
        greeting=f"Hello {escape(user.full_name)},",
        content=f"<p>{escaped_message}</p>",
    )

    try:
        send_html_email(
            user.email,
            subject,
            html,
            text_content=str(message),
            sender_user=sender_user,
            recipient_user=user,
            company=company,
            notification_type=notification_type,
            attachments=attachments,
        )
        notification.is_sent = True
        notification.sent_at = timezone.now()
        notification.save(update_fields=["is_sent", "sent_at"])
        return notification
    except BrevoEmailError:
        raise


def send_application_confirmation_email(application):
    subject = f"Application received — {application.job.title}"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(application.candidate.full_name)},",
        content=(
            f"<p>Your application for <strong>{escape(application.job.title)}</strong> "
            f"at <strong>{escape(application.job.company.name)}</strong> was received.</p>"
        ),
    )
    return send_notification_email(
        application.candidate,
        subject,
        f"Your application for {application.job.title} was received.",
        notification_type="application",
        html_content=html,
        company=application.job.company,
    )


def send_application_status_email(application, new_status):
    status_messages = {
        "screening": "Your application is being screened.",
        "shortlisted": "Congratulations! You have been shortlisted.",
        "assessment": "A coding assessment has been assigned to you.",
        "interview": "You have moved to the interview stage.",
        "final_review": "Your application is in final review.",
        "selected": "Great news! You have been selected.",
        "rejected": "Thank you for applying. We will not be moving forward at this time.",
        "withdrawn": "Your application has been withdrawn.",
        "hired": "Welcome aboard! Your hiring is confirmed.",
    }
    body = status_messages.get(new_status)
    if not body:
        return None
    subject = f"Application update — {application.job.title}"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(application.candidate.full_name)},",
        content=f"<p>{escape(body)}</p>",
    )
    return send_notification_email(
        application.candidate,
        subject,
        body,
        notification_type="application",
        html_content=html,
        company=application.job.company,
    )


def send_interview_invitation_email(interview):
    application = interview.application
    subject = f"Interview invitation — {application.job.title}"
    details = f"{interview.get_round_type_display()} round scheduled for {timezone.localtime(interview.scheduled_at):%d %b %Y %H:%M}."
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(application.candidate.full_name)},",
        content=(
            f"<p>{escape(details)}</p>"
            f"<p>Duration: {interview.duration_minutes} minutes</p>"
            + (f"<p>Meeting link: {escape(interview.meeting_link)}</p>" if interview.meeting_link else "")
        ),
    )
    return send_notification_email(
        application.candidate,
        subject,
        details,
        notification_type="interview",
        html_content=html,
        sender_user=interview.created_by,
        company=application.job.company,
    )


def send_interview_assignment_email(interview):
    if not interview.interviewer:
        return None
    application = interview.application
    subject = f"Interview assigned — {application.candidate.full_name}"
    details = f"You are assigned to the {interview.get_round_type_display()} round for {application.job.title}."
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(interview.interviewer.full_name)},",
        content=(
            f"<p>{escape(details)}</p>"
            f"<p>Scheduled: {timezone.localtime(interview.scheduled_at):%d %b %Y %H:%M}</p>"
        ),
    )
    return send_notification_email(
        interview.interviewer,
        subject,
        details,
        notification_type="interview",
        html_content=html,
        sender_user=interview.created_by,
        company=application.job.company,
    )


def send_interview_reschedule_email(interview):
    application = interview.application
    for recipient in (application.candidate, interview.interviewer):
        if recipient:
            subject = "Interview rescheduled"
            details = f"The {interview.get_round_type_display()} interview is now scheduled for {timezone.localtime(interview.scheduled_at):%d %b %Y %H:%M}."
            html = _render_email_template(
                title=subject,
                greeting=f"Hello {escape(recipient.full_name)},",
                content=f"<p>{escape(details)}</p>",
            )
            send_notification_email(
                recipient,
                subject,
                details,
                notification_type="interview",
                html_content=html,
                sender_user=interview.created_by,
                company=application.job.company,
            )


def send_interview_cancellation_email(interview):
    application = interview.application
    for recipient in (application.candidate, interview.interviewer):
        if recipient:
            subject = "Interview cancelled"
            details = f"The {interview.get_round_type_display()} interview has been cancelled."
            html = _render_email_template(
                title=subject,
                greeting=f"Hello {escape(recipient.full_name)},",
                content=f"<p>{escape(details)}</p>",
            )
            send_notification_email(
                recipient,
                subject,
                details,
                notification_type="interview",
                html_content=html,
                sender_user=interview.created_by,
                company=application.job.company,
            )


def send_welcome_email(user):
    subject = "Welcome to INTERVUE"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {user.full_name},",
        content=(
            "<p>Welcome to INTERVUE - Intelligent Hiring Platform.</p>"
            "<p>Your account has been created successfully.</p>"
        ),
    )
    return send_notification_email(
        user=user,
        subject=subject,
        message="Welcome to INTERVUE - Intelligent Hiring Platform.",
        notification_type="registration",
    )


def issue_email_verification(user):
    now = timezone.now()
    latest = EmailVerification.objects.filter(user=user, is_used=False).first()

    if latest and now - latest.created_at < timedelta(seconds=60):
        raise ValueError("Please wait 60 seconds before requesting another OTP.")

    otp = f"{secrets.randbelow(1000000):06d}"
    EmailVerification.objects.create(
        user=user,
        otp_hash=make_password(otp),
        expires_at=now + timedelta(minutes=10),
    )

    subject = "Verify Your INTERVUE Account"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {user.full_name},",
        content=(
            "<p>Use the verification code below:</p>"
            f'<div style="font-size:32px;font-weight:800;letter-spacing:8px;margin:20px 0">{otp}</div>'
            "<p>This OTP is valid for 10 minutes. Do not share it with anyone.</p>"
        ),
    )

    send_html_email(
        user.email,
        subject,
        html,
        text_content=f"Your INTERVUE verification OTP is {otp}. It is valid for 10 minutes.",
    )
    return True


def verify_email_otp(user, otp):
    verification = EmailVerification.objects.filter(
        user=user,
        is_used=False,
        is_verified=False,
    ).first()

    if not verification:
        return False, "No active verification request found."

    if verification.expires_at < timezone.now():
        verification.is_used = True
        verification.save(update_fields=["is_used"])
        return False, "OTP has expired. Please request a new OTP."

    if verification.attempts >= 5:
        verification.is_used = True
        verification.save(update_fields=["is_used"])
        return False, "Too many incorrect attempts. Request a new OTP."

    if not check_password(otp, verification.otp_hash):
        verification.attempts += 1
        verification.save(update_fields=["attempts"])
        return False, "Invalid OTP."

    verification.is_verified = True
    verification.is_used = True
    verification.save(update_fields=["is_verified", "is_used"])

    if hasattr(user, "is_email_verified"):
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])

    return True, "Email verified successfully."


def send_password_change_confirmation(user):
    subject = "Your INTERVUE password was changed"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(user.full_name)},",
        content=(
            "<p>Your INTERVUE account password was changed successfully.</p>"
            "<p>If you did not make this change, contact your administrator immediately.</p>"
        ),
    )
    return send_notification_email(
        user=user,
        subject=subject,
        message="Your INTERVUE account password was changed successfully.",
        notification_type="system",
        html_content=html,
    )


def send_company_registration_confirmation(user):
    company_name = user.company.name if user.company else "your company"
    subject = f"Company registration received — {company_name}"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(user.full_name)},",
        content=(
            f"<p><strong>{escape(company_name)}</strong> is now registered on INTERVUE.</p>"
            "<p>Your company administrator account is ready to use.</p>"
        ),
    )
    return send_notification_email(
        user=user,
        subject=subject,
        message=f"{company_name} is now registered on INTERVUE.",
        notification_type="registration",
        html_content=html,
    )


def send_offer_letter_email(offer, pdf_bytes):
    application = offer.application
    subject = f"Offer letter — {offer.position}"
    html = _render_email_template(
        title=subject,
        greeting=f"Hello {escape(application.candidate.full_name)},",
        content=(
            f"<p><strong>{escape(application.job.company.name)}</strong> has offered you the position of "
            f"<strong>{escape(offer.position)}</strong>.</p>"
            f"<p>Salary: {escape(str(offer.currency))} {escape(str(offer.salary))}</p>"
            f"<p>Joining date: {escape(offer.joining_date.isoformat())}</p>"
            "<p>Your offer letter is attached to this email.</p>"
        ),
    )
    return send_notification_email(
        application.candidate,
        subject,
        f"You have received an offer for {offer.position}.",
        notification_type="offer",
        html_content=html,
        sender_user=offer.created_by,
        company=application.job.company,
        attachments=[(f"offer_{application.pk}.pdf", pdf_bytes)],
    )

