import base64
import logging
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders
from mimetypes import guess_type

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build


logger = logging.getLogger(__name__)


# =========================================================
# GOOGLE TOKEN ENCRYPTION
# =========================================================

def get_token_cipher():
    encryption_key = settings.GOOGLE_TOKEN_ENCRYPTION_KEY

    if not encryption_key:
        raise ValueError("GOOGLE_TOKEN_ENCRYPTION_KEY is not configured.")

    try:
        return Fernet(encryption_key.encode())
    except Exception as error:
        raise ValueError("Invalid Google token encryption key.") from error


def encrypt_google_token(token):
    if not token:
        return ""

    cipher = get_token_cipher()
    encrypted_token = cipher.encrypt(token.encode("utf-8"))

    return encrypted_token.decode("utf-8")


def decrypt_google_token(encrypted_token):
    if not encrypted_token:
        return ""

    cipher = get_token_cipher()

    try:
        decrypted_token = cipher.decrypt(encrypted_token.encode("utf-8"))
        return decrypted_token.decode("utf-8")

    except InvalidToken as error:
        logger.exception("Google token decryption failed.")
        raise ValueError("Unable to decrypt Google token.") from error


# =========================================================
# GOOGLE OAUTH
# =========================================================

def create_google_oauth_flow(state=None):

    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise ValueError("Google OAuth credentials are not configured.")

    client_config = {
        "web": {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.GOOGLE_REDIRECT_URI],
        }
    }

    flow = Flow.from_client_config(
        client_config,
        scopes=settings.GOOGLE_GMAIL_SCOPES,
        state=state,
    )

    flow.redirect_uri = settings.GOOGLE_REDIRECT_URI

    return flow


# =========================================================
# GMAIL PROFILE
# =========================================================

def get_gmail_profile(credentials):
    """Get the verified email address from Google's OpenID token."""

    if not credentials.id_token:
        raise ValueError("Google did not return an ID token.")

    user_info = id_token.verify_oauth2_token(
        credentials.id_token,
        GoogleRequest(),
        settings.GOOGLE_CLIENT_ID,
    )

    email = user_info.get("email")

    if not email or not user_info.get("email_verified"):
        raise ValueError("Google account email could not be verified.")

    return email


# =========================================================
# GMAIL SEND API
# =========================================================

def get_refreshed_gmail_credentials(connection):
    access_token = decrypt_google_token(connection.access_token)
    refresh_token = decrypt_google_token(connection.refresh_token)

    if not refresh_token:
        raise ValueError("The Gmail connection is missing its refresh token.")

    credentials = Credentials(
        token=access_token or None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        scopes=settings.GOOGLE_GMAIL_SCOPES,
    )

    if not credentials.valid:
        credentials.refresh(GoogleRequest())
        connection.access_token = encrypt_google_token(credentials.token)
        connection.token_expiry = credentials.expiry
        connection.save(update_fields=["access_token", "token_expiry", "updated_at"])

    return credentials


def send_gmail_message(connection, recipient_email, subject, message, recipient_name="", attachment=None):
    credentials = get_refreshed_gmail_credentials(connection)

    mime_message = MIMEMultipart()
    mime_message["To"] = f'{recipient_name} <{recipient_email}>' if recipient_name else recipient_email
    mime_message["From"] = connection.google_email
    mime_message["Subject"] = subject

    mime_message.attach(MIMEText(message, "plain", "utf-8"))

    if attachment:
        filename = getattr(attachment, "name", "attachment")
        content_type, _ = guess_type(filename)
        if content_type:
            maintype, subtype = content_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"

        attachment.seek(0)
        payload = attachment.read()
        attachment_part = MIMEBase(maintype, subtype)
        attachment_part.set_payload(payload)
        encoders.encode_base64(attachment_part)
        attachment_part.add_header("Content-Disposition", "attachment", filename=filename)
        mime_message.attach(attachment_part)

    raw = base64.urlsafe_b64encode(mime_message.as_bytes()).decode("ascii")
    gmail = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    return gmail.users().messages().send(userId="me", body={"raw": raw}).execute()
