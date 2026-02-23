"""
Google Workspace service account authentication with domain-wide delegation.

Required env vars:
  GOOGLE_SERVICE_ACCOUNT_JSON  — absolute path to service account key JSON file
  GOOGLE_WORKSPACE_ADMIN_EMAIL — impersonated super-admin email (e.g. admin@yourdomain.com)
"""
import json
import os

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.domain",
    "https://www.googleapis.com/auth/admin.directory.user",
    "https://www.googleapis.com/auth/gmail.settings.sharing",
]


def _credentials():
    key_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    admin_email = os.environ.get("GOOGLE_WORKSPACE_ADMIN_EMAIL")

    if not key_path:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON env var is not set")
    if not admin_email:
        raise RuntimeError("GOOGLE_WORKSPACE_ADMIN_EMAIL env var is not set")

    creds = service_account.Credentials.from_service_account_file(
        key_path, scopes=SCOPES
    )
    return creds.with_subject(admin_email)


def admin_service():
    """Returns an authenticated Admin SDK Directory API service."""
    return build("admin", "directory_v1", credentials=_credentials())


def gmail_service(user_email: str):
    """Returns a Gmail API service impersonating a specific user (for DKIM)."""
    key_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    admin_email = os.environ.get("GOOGLE_WORKSPACE_ADMIN_EMAIL")

    if not key_path or not admin_email:
        raise RuntimeError(
            "GOOGLE_SERVICE_ACCOUNT_JSON and GOOGLE_WORKSPACE_ADMIN_EMAIL must be set"
        )

    creds = service_account.Credentials.from_service_account_file(
        key_path,
        scopes=["https://www.googleapis.com/auth/gmail.settings.sharing"],
    )
    # Impersonate the specified user for Gmail API access
    delegated = creds.with_subject(user_email)
    return build("gmail", "v1", credentials=delegated)
