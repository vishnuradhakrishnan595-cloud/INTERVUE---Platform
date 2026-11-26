from unittest.mock import Mock, patch

from django.test import TestCase, override_settings

from accounts.models import User

from .models import EmailMessage, EmailVerification
from .services import (
    BrevoEmailError,
    MAX_ATTACHMENT_SIZE,
    issue_email_verification,
    send_email,
    send_email_with_attachment,
)


@override_settings(
    BREVO_API_KEY="test-api-key",
    BREVO_SENDER_EMAIL="sender@intervue.example",
    BREVO_SENDER_NAME="INTERVUE",
)
class BrevoEmailServiceTests(TestCase):
    @patch("notifications.services.requests.post")
    def test_send_email_builds_brevo_payload(self, post):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"messageId": "test-message-id"}
        post.return_value = response

        result = send_email(
            "candidate@example.com",
            "Test subject",
            "<p>Hello</p>",
            cc=["hr@example.com"],
            reply_to="hr@example.com",
            text_content="Hello",
        )

        self.assertEqual(result["messageId"], "test-message-id")
        post.assert_called_once()
        call = post.call_args
        self.assertEqual(call.kwargs["timeout"], 15)
        self.assertEqual(call.kwargs["headers"]["api-key"], "test-api-key")
        payload = call.kwargs["json"]
        self.assertEqual(payload["to"], [{"email": "candidate@example.com"}])
        self.assertEqual(payload["cc"], [{"email": "hr@example.com"}])
        self.assertEqual(payload["replyTo"], {"email": "hr@example.com"})

    @override_settings(BREVO_API_KEY="")
    def test_missing_api_key_is_safe_error(self):
        with self.assertRaises(BrevoEmailError):
            send_email("candidate@example.com", "Subject", "<p>Body</p>")

    def test_invalid_recipient_is_rejected(self):
        with self.assertRaises(BrevoEmailError):
            send_email("not-an-email", "Subject", "<p>Body</p>")

    def test_attachment_size_is_limited(self):
        oversized = ("offer.pdf", b"x" * (MAX_ATTACHMENT_SIZE + 1))
        with self.assertRaises(BrevoEmailError):
            send_email_with_attachment(
                "candidate@example.com",
                "Offer",
                "<p>Offer attached</p>",
                [oversized],
            )

    @patch("notifications.services.requests.post", side_effect=__import__("requests").Timeout())
    def test_timeout_is_converted_to_service_error(self, post):
        with self.assertRaises(BrevoEmailError):
            send_email("candidate@example.com", "Subject", "<p>Body</p>")

    @patch("notifications.services.requests.post")
    def test_otp_delivery_uses_brevo_and_preserves_record(self, post):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"messageId": "otp-message"}
        post.return_value = response

        user = User.objects.create_user(
            email="otp@example.com",
            password="StrongPassword123!",
            first_name="OTP",
        )

        self.assertTrue(issue_email_verification(user))

        verification = EmailVerification.objects.get(user=user, is_used=False)
        self.assertFalse(verification.is_verified)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["to"], [{"email": "otp@example.com"}])
        self.assertIn("Verify Your INTERVUE Account", payload["subject"])
        self.assertIn("verification OTP", payload["textContent"])


@override_settings(
    BREVO_API_KEY="test-api-key",
    BREVO_SENDER_EMAIL="sender@intervue.example",
    BREVO_SENDER_NAME="INTERVUE",
)
class EmailMessageTrackingTests(TestCase):
    @patch("notifications.services.requests.post")
    def test_successful_submission_is_accepted_and_records_message_id(self, post):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"messageId": "tracked-message-id"}
        post.return_value = response

        send_email("tracked@example.com", "Tracked subject", "<p>Tracked</p>")

        message = EmailMessage.objects.get(recipient_email="tracked@example.com")
        self.assertEqual(message.status, EmailMessage.Status.ACCEPTED)
        self.assertEqual(message.brevo_message_id, "tracked-message-id")
        self.assertIsNotNone(message.sent_at)

    @patch("notifications.services.requests.post", side_effect=__import__("requests").Timeout())
    def test_timeout_is_recorded_as_failed(self, post):
        with self.assertRaises(BrevoEmailError):
            send_email("failed@example.com", "Failed subject", "<p>Failed</p>")

        message = EmailMessage.objects.get(recipient_email="failed@example.com")
        self.assertEqual(message.status, EmailMessage.Status.FAILED)
        self.assertIn("timed out", message.failure_details)


@override_settings(BREVO_API_KEY="test-key", BREVO_SENDER_EMAIL="sender@intervue.example")
class RecruitmentEmailHelperTests(TestCase):
    def setUp(self):
        from accounts.models import Company, User

        self.company = Company.objects.create(name="Recruitment Email Company", email="company@example.com")
        self.candidate = User.objects.create_user(
            email="candidate-recruitment@example.com",
            password="StrongPassword123!",
            first_name="Candidate",
            role="candidate",
        )
        self.interviewer = User.objects.create_user(
            email="interviewer@example.com",
            password="StrongPassword123!",
            first_name="Interviewer",
            role="interviewer",
            company=self.company,
        )

    @patch("notifications.services.requests.post")
    def test_application_status_helper(self, post):
        from recruitment.models import Application, Job
        from .services import send_application_status_email

        job = Job.objects.create(company=self.company, title="Python Engineer", description="Build APIs")
        application = Application.objects.create(job=job, candidate=self.candidate, status="applied")
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"messageId": "application-status"}
        post.return_value = response

        send_application_status_email(application, "shortlisted")

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["to"], [{"email": self.candidate.email}])
        self.assertIn("shortlisted", payload["htmlContent"].lower())

    @patch("notifications.services.requests.post")
    def test_interview_invitation_helper(self, post):
        from datetime import timedelta
        from django.utils import timezone
        from recruitment.models import Application, Job
        from interviews.models import Interview
        from .services import send_interview_invitation_email

        job = Job.objects.create(company=self.company, title="Backend Engineer", description="Django services")
        application = Application.objects.create(job=job, candidate=self.candidate, status="interview")
        interview = Interview.objects.create(
            application=application,
            round_type="technical",
            title="Technical round",
            interviewer=self.interviewer,
            scheduled_at=timezone.now() + timedelta(days=1),
        )
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"messageId": "interview-invite"}
        post.return_value = response

        send_interview_invitation_email(interview)

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["to"], [{"email": self.candidate.email}])
        self.assertIn("Interview invitation", payload["subject"])
