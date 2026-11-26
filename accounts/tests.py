from unittest.mock import patch

from rest_framework.test import APITestCase


PWD = "StrongPassword123!"


class AccountEmailIntegrationTests(APITestCase):
    @patch("accounts.views.send_welcome_email")
    def test_candidate_registration_sends_welcome_email(self, send_welcome):
        response = self.client.post("/api/auth/register/candidate/", {
            "email": "candidate-email@example.com",
            "password": PWD,
            "first_name": "Test",
        }, format="json")

        self.assertEqual(response.status_code, 201, response.data)
        send_welcome.assert_called_once()

    @patch("accounts.views.send_company_registration_confirmation")
    def test_company_registration_sends_confirmation_email(self, send_company):
        response = self.client.post("/api/auth/register/company/", {
            "company_name": "Email Test Company",
            "company_email": "company@example.com",
            "email": "company-admin@example.com",
            "password": PWD,
            "first_name": "Admin",
        }, format="json")

        self.assertEqual(response.status_code, 201, response.data)
        send_company.assert_called_once()

    @patch("accounts.views.send_welcome_email")
    @patch("accounts.views.send_password_change_confirmation")
    def test_password_change_sends_confirmation_email(self, send_password_confirmation, send_welcome):
        registration = self.client.post("/api/auth/register/candidate/", {
            "email": "password-email@example.com",
            "password": PWD,
            "first_name": "Password",
        }, format="json")
        self.assertEqual(registration.status_code, 201, registration.data)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {registration.data['access']}")
        response = self.client.post("/api/auth/change-password/", {
            "old_password": PWD,
            "new_password": "NewStrongPassword123!",
        }, format="json")

        self.assertEqual(response.status_code, 200, response.data)
        send_password_confirmation.assert_called_once()

    @patch("accounts.views.send_welcome_email")
    def test_registration_still_succeeds_when_email_fails(self, send_welcome):
        from accounts.views import BrevoEmailError

        send_welcome.side_effect = BrevoEmailError("Brevo unavailable")
        response = self.client.post("/api/auth/register/candidate/", {
            "email": "email-failure@example.com",
            "password": PWD,
            "first_name": "Failure",
        }, format="json")

        self.assertEqual(response.status_code, 201, response.data)
