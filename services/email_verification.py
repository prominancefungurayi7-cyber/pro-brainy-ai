import hashlib
import json
import logging
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib import error, request

from flask import current_app

from models.user import EmailVerification, db


TOKEN_LIFETIME = timedelta(hours=24)
RESEND_COOLDOWN = timedelta(seconds=60)


class EmailDeliveryError(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _token_hash(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def is_email_verified(user):
    record = EmailVerification.query.filter_by(user_id=user.id).first()
    return bool(record and record.verified_at)


def send_verification_email(recipient, link):
    config = current_app.config
    provider = config['EMAIL_PROVIDER']
    sender = config['SMTP_EMAIL'] if provider == 'smtp' else config['EMAIL_SENDER']
    if not sender:
        raise EmailDeliveryError('Email delivery is not configured.')

    body = (
        'Welcome to Pro Brainy AI.\n\n'
        'Open the link below, then confirm your email address to activate your account:\n'
        f'{link}\n\n'
        'This link expires in 24 hours. If you did not create this account, ignore this email.\n'
    )
    if provider == 'brevo':
        _send_with_brevo(sender, recipient, body)
    elif provider == 'smtp':
        _send_with_smtp(sender, recipient, body)
    else:
        raise EmailDeliveryError('Email delivery provider is not configured.')


def _send_with_brevo(sender, recipient, body):
    api_key = current_app.config['BREVO_API_KEY']
    if not api_key:
        raise EmailDeliveryError('Email delivery is not configured.')
    payload = json.dumps({
        'sender': {'name': 'Pro Brainy AI', 'email': sender},
        'to': [{'email': recipient}],
        'subject': 'Verify your Pro Brainy AI email',
        'textContent': body,
    }).encode('utf-8')
    send_request = request.Request(
        'https://api.brevo.com/v3/smtp/email',
        data=payload,
        headers={
            'api-key': api_key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        },
        method='POST',
    )
    try:
        with request.urlopen(send_request, timeout=12) as response:
            if response.status != 201:
                raise EmailDeliveryError('Verification email could not be sent. Please try again shortly.')
    except (error.HTTPError, error.URLError, OSError, TimeoutError) as exc:
        logging.getLogger(__name__).warning('Verification email API failed: %s', type(exc).__name__)
        raise EmailDeliveryError('Verification email could not be sent. Please try again shortly.') from exc


def _send_with_smtp(sender, recipient, body):
    config = current_app.config
    password = config['SMTP_KEY']
    if not password or not config['SMTP_EMAIL']:
        raise EmailDeliveryError('Email delivery is not configured.')

    message = EmailMessage()
    message['Subject'] = 'Verify your Pro Brainy AI email'
    message['From'] = sender
    message['To'] = recipient
    message.set_content(body)
    host = config['SMTP_HOST']
    port = config['SMTP_PORT']
    context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=12, context=context) as server:
                server.login(sender, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=12) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(sender, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logging.getLogger(__name__).warning('Verification email delivery failed: %s', type(exc).__name__)
        raise EmailDeliveryError('Verification email could not be sent. Please try again shortly.') from exc


def issue_verification(user):
    record = EmailVerification.query.filter_by(user_id=user.id).first()
    if record and record.verified_at:
        return False
    now = _now()
    if record and record.sent_at and now - record.sent_at < RESEND_COOLDOWN:
        return False
    if record is None:
        record = EmailVerification(user_id=user.id)
        db.session.add(record)

    token = secrets.token_urlsafe(32)
    record.token_hash = _token_hash(token)
    record.expires_at = now + TOKEN_LIFETIME
    record.sent_at = now
    db.session.commit()

    base_url = current_app.config['PUBLIC_BASE_URL']
    link = f'{base_url}/verify-email/{token}'
    try:
        send_verification_email(user.email, link)
    except EmailDeliveryError:
        record.token_hash = None
        record.expires_at = None
        record.sent_at = None
        db.session.commit()
        raise
    return True


def valid_verification(token):
    if not token or len(token) > 128:
        return None
    record = EmailVerification.query.filter_by(token_hash=_token_hash(token)).first()
    if not record or record.verified_at or not record.expires_at or record.expires_at < _now():
        return None
    return record


def confirm_verification(token):
    record = valid_verification(token)
    if not record:
        return False
    record.verified_at = _now()
    record.token_hash = None
    record.expires_at = None
    db.session.commit()
    return True
