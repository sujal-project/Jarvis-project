"""
Gmail — read the latest email, or send one. Uses a one-time OAuth token
(see oauth_setup.py) rather than a service account, since a personal Gmail
account (not a company Google Workspace account) can't grant a service
account access directly.
"""
import os
import base64
from email.mime.text import MIMEText

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

TOKEN_PATH = os.getenv("GMAIL_TOKEN_PATH", "token.json")


def _get_service():
    if not os.path.exists(TOKEN_PATH):
        return None
    creds = Credentials.from_authorized_user_file(TOKEN_PATH)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        with open(TOKEN_PATH, "w") as f:
            f.write(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def get_latest_email_summary() -> str:
    service = _get_service()
    if not service:
        return "Email isn't set up yet, sir — run oauth_setup.py first."
    results = service.users().messages().list(userId="me", maxResults=1, labelIds=["INBOX"]).execute()
    messages = results.get("messages", [])
    if not messages:
        return "No emails in your inbox, sir."
    msg = service.users().messages().get(userId="me", id=messages[0]["id"], format="metadata",
                                          metadataHeaders=["From", "Subject"]).execute()
    headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
    snippet = msg.get("snippet", "")
    return f"From {headers.get('From', 'unknown')}: \"{headers.get('Subject', '(no subject)')}\" — {snippet}"


def send_email(to: str, subject: str, body: str) -> str:
    service = _get_service()
    if not service:
        return "Email isn't set up yet, sir — run oauth_setup.py first."
    message = MIMEText(body)
    message["to"] = to
    message["subject"] = subject
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
    return f"Sent, sir — to {to}."
