import hashlib
import os
import secrets
from datetime import datetime, timedelta
from html import escape

from flask import current_app, request

from backend.extensions import db
from backend.models.email_change import EmailChangeRequest
from backend.email_service import send_email, EmailNotConfigured, EmailSendError


LINK_MINUTES = 60

# Limits per email ADDRESS, so signups cannot be used to flood one inbox
PER_ADDRESS_HOURLY_LIMIT = 3
PER_ADDRESS_DAILY_LIMIT = 6


def _public_base_url():
    configured = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    return configured or request.host_url.rstrip("/")


def send_signup_verification(user, email):
    """Email a confirmation link to a new account's address.

    The address is only saved on the account after the link is clicked, using
    the same confirmation page as the profile "change email" feature.

    Returns "sent", "limited", "not_configured" or "failed".
    The account itself is never affected by the result.
    """
    now = datetime.utcnow()

    sent_last_hour = EmailChangeRequest.query.filter(
        EmailChangeRequest.new_email == email,
        EmailChangeRequest.created_at > now - timedelta(hours=1),
    ).count()

    sent_last_day = EmailChangeRequest.query.filter(
        EmailChangeRequest.new_email == email,
        EmailChangeRequest.created_at > now - timedelta(hours=24),
    ).count()

    if (
        sent_last_hour >= PER_ADDRESS_HOURLY_LIMIT
        or sent_last_day >= PER_ADDRESS_DAILY_LIMIT
    ):
        return "limited"

    token = secrets.token_urlsafe(32)

    db.session.add(EmailChangeRequest(
        user_id=user.id,
        new_email=email,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        created_at=now,
        expires_at=now + timedelta(minutes=LINK_MINUTES),
    ))
    db.session.flush()

    link = f"{_public_base_url()}/api/profile/email/confirm?token={token}"

    text_body = (
        f"Welcome to Aether Forge, {user.username}!\n\n"
        "Please confirm your email address so you can reset your password "
        "if you ever forget it:\n\n"
        f"{link}\n\n"
        f"The link is valid for {LINK_MINUTES} minutes. If you did not "
        "create this account, ignore this email.\n"
    )
    html_body = (
        f"<p>Welcome to Aether Forge, {escape(user.username)}!</p>"
        "<p>Please confirm your email address so you can reset your "
        "password if you ever forget it.</p>"
        f'<p><a href="{link}">Confirm my email</a></p>'
        f"<p>The link is valid for {LINK_MINUTES} minutes. If you did not "
        "create this account, ignore this email.</p>"
    )

    try:
        send_email(
            email,
            "Confirm your Aether Forge email",
            text_body,
            html_body,
        )
    except EmailNotConfigured:
        db.session.rollback()
        current_app.logger.error("Signup email not sent: provider not configured.")
        return "not_configured"
    except EmailSendError:
        db.session.rollback()
        return "failed"

    db.session.commit()
    return "sent"
