"""Credit packs and Paynow payments.

Users buy prepaid packs of word credits (no subscription, no expiry). Credits
are only added after a verified status poll to Paynow confirms the full
amount, never on the strength of a browser redirect or an unsigned callback,
and each payment is credited once (see services.credits.grant).
"""

import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import current_app, url_for

from models.payment import Payment
from models.user import User, db
from services import credits as credit_service
from services.paynow_client import FAILED_STATUSES, PAID_STATUSES, PaynowClient, PaynowError

# Express payments made without leaving the site, with the number prefixes
# each accepts. EcoCash sends a PIN prompt to the phone; InnBucks returns a
# code the customer approves in the InnBucks app. The Paynow web page is not
# used: customers never leave the site.
MOBILE_METHODS = {'ecocash': ('077', '078'), 'innbucks': ('07',)}
PAYMENT_METHODS = tuple(MOBILE_METHODS)
# Paynow's test-mode numbers. While an integration is in test mode Paynow
# reports these as paid without moving money, so only an unlimited (owner)
# account may use them, to try the checkout.
PAYNOW_TEST_NUMBERS = frozenset({'0771111111', '0772222222', '0773333333', '0774444444'})
STATUS_CHECK_SECONDS = 5
STOP_CHECKING_AFTER = timedelta(days=1)
MAX_OPEN_PAYMENTS_PER_HOUR = 5

log = logging.getLogger(__name__)


class BillingError(ValueError):
    """A safe, actionable message for the user."""


def _now():
    return datetime.now(timezone.utc)


def _aware(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def credit_packs():
    """Packs on sale, cheapest first: {code: {name, price, credits, per_thousand}}."""
    packs = {}
    for item in current_app.config['CREDIT_PACKS']:
        try:
            code, price, credits = (part.strip() for part in item.split(':'))
            price = Decimal(price).quantize(Decimal('0.01'))
            credits = int(credits)
        except (ValueError, InvalidOperation) as exc:
            raise RuntimeError(f'CREDIT_PACKS entry {item!r} must look like starter:5.00:30000') from exc
        if (not re.fullmatch(r'[a-z0-9_]{1,20}', code) or code == CUSTOM_PACK
                or price <= 0 or credits <= 0):
            raise RuntimeError(f'CREDIT_PACKS entry {item!r} is not valid')
        packs[code] = {
            'code': code, 'name': code.replace('_', ' ').title(), 'price': price,
            'credits': credits,
            'per_thousand': (price * 1000 / credits).quantize(Decimal('0.001')),
        }
    return dict(sorted(packs.items(), key=lambda pair: pair[1]['price']))


def public_base_url():
    url = current_app.config.get('PUBLIC_BASE_URL') or (os.getenv('RENDER_EXTERNAL_URL') or '').rstrip('/')
    if url and '://' not in url:
        url = 'https://' + url      # "example.onrender.com" typed without the scheme
    return url or None


def missing_billing_settings():
    """Names of the settings still needed before checkout can open."""
    config = current_app.config
    missing = [name for name in ('PAYNOW_INTEGRATION_ID', 'PAYNOW_INTEGRATION_KEY') if not config.get(name)]
    if not public_base_url():
        missing.append('PUBLIC_BASE_URL')
    return missing


def billing_enabled():
    config = current_app.config
    return bool(config.get('PAYNOW_INTEGRATION_ID') and config.get('PAYNOW_INTEGRATION_KEY')
                and public_base_url())


def _client():
    config = current_app.config
    return PaynowClient(config['PAYNOW_INTEGRATION_ID'], config['PAYNOW_INTEGRATION_KEY'])


def normalize_phone(phone, method):
    digits = re.sub(r'[\s\-()]', '', phone or '')
    if digits.startswith('+263'):
        digits = '0' + digits[4:]
    elif digits.startswith('263'):
        digits = '0' + digits[3:]
    if not re.fullmatch(r'07\d{8}', digits):
        raise BillingError('Enter a Zimbabwe mobile number such as 0771234567.')
    if not digits.startswith(MOBILE_METHODS[method]):
        raise BillingError('Enter an EcoCash number (077 or 078) to pay with EcoCash.')
    return digits


CUSTOM_PACK = 'custom'


def custom_amount_settings():
    """{'min', 'max', 'per_usd'} for buying any amount of credits."""
    config = current_app.config
    return {
        'min': Decimal(str(config['CUSTOM_MIN_USD'])).quantize(Decimal('0.01')),
        'max': Decimal(str(config['CUSTOM_MAX_USD'])).quantize(Decimal('0.01')),
        'per_usd': int(config['CUSTOM_CREDITS_PER_USD']),
    }


def custom_pack(amount):
    """A pack for a custom dollar amount, or BillingError. Credits are worked out here, never sent."""
    settings = custom_amount_settings()
    text = str(amount or '').strip().lstrip('$').strip()
    if not re.fullmatch(r'\d{1,6}(?:\.\d{1,2})?', text):
        raise BillingError('Enter an amount in dollars, such as 1 or 2.50.')
    price = Decimal(text).quantize(Decimal('0.01'))
    if not settings['min'] <= price <= settings['max']:
        raise BillingError(f"Enter an amount from ${settings['min']:.2f} to ${settings['max']:.2f}.")
    return {'code': CUSTOM_PACK, 'name': 'Custom', 'price': price,
            'credits': int(price * settings['per_usd'])}


def start_payment(user, pack_code, method, phone=None, amount=None):
    """Create a payment and send it to Paynow. Returns (payment, browser_url, instructions)."""
    if not billing_enabled():
        raise BillingError('Payments are not available yet.')
    if pack_code == CUSTOM_PACK:
        pack = custom_pack(amount)
    else:
        pack = credit_packs().get(pack_code)
    if pack is None:
        raise BillingError('Choose a credit pack to buy.')
    if method not in PAYMENT_METHODS:
        raise BillingError('Choose EcoCash or InnBucks to pay.')
    phone = normalize_phone(phone, method) if method in MOBILE_METHODS else None
    if phone in PAYNOW_TEST_NUMBERS and not user.unlimited:
        raise BillingError('Enter your own mobile number to pay.')
    recent = Payment.query.filter(
        Payment.user_id == user.id, Payment.created_at >= _now() - timedelta(hours=1),
    ).count()
    if recent >= MAX_OPEN_PAYMENTS_PER_HOUR:
        raise BillingError('Too many payment attempts. Please wait a while and try again.')

    payment = Payment(
        user_id=user.id, reference='PB' + secrets.token_hex(8).upper(), pack=pack_code,
        credits=pack['credits'], amount_cents=int(pack['price'] * 100), method=method,
        phone=phone, status='created',
    )
    db.session.add(payment)
    db.session.commit()

    base = public_base_url()
    config = current_app.config
    try:
        browser_url, poll_url, details = _client().initiate(
            reference=payment.reference,
            amount=pack['price'],
            description=f"{config['BUSINESS_NAME']} {pack['credits']:,} credits",
            # Express payments must carry an email; Paynow test mode only
            # accepts the merchant's own.
            auth_email=config.get('PAYNOW_AUTH_EMAIL') or user.email,
            return_url=base + url_for('billing.payment_return', reference=payment.reference),
            result_url=base + url_for('billing.paynow_result'),
            phone=phone,
            method=method,
        )
    except PaynowError as exc:
        payment.status = 'failed'
        payment.provider_status = 'not started'
        db.session.commit()
        log.warning('Paynow refused payment %s: %s', payment.reference, exc)
        raise BillingError(f'The payment could not be started: {exc}') from exc
    payment.poll_url = poll_url
    payment.status = 'sent'
    db.session.commit()
    if method == 'innbucks' and not details.get('code'):
        payment.status = 'failed'
        db.session.commit()
        raise BillingError('InnBucks did not return a payment code. Please try again or pay with EcoCash.')
    return payment, browser_url, details


def refresh_payment(reference, force=False):
    """Check a payment with Paynow and grant access once it is paid. Returns the payment."""
    payment = Payment.query.filter_by(reference=reference).with_for_update().first()
    if payment is None:
        db.session.rollback()
        return None
    now = _now()
    checked = _aware(payment.checked_at)
    if (
        payment.status not in ('sent',) or not payment.poll_url
        or (not force and checked and now - checked < timedelta(seconds=STATUS_CHECK_SECONDS))
        or now - _aware(payment.created_at) > STOP_CHECKING_AFTER
    ):
        db.session.rollback()
        return payment
    payment.checked_at = now
    try:
        status = _client().status(payment.poll_url)
    except PaynowError as exc:
        log.warning('Paynow status check failed for %s: %s', payment.reference, exc)
        db.session.commit()
        return payment
    payment.provider_status = status['status'][:40]
    payment.provider_reference = (status['paynowreference'] or payment.provider_reference or '')[:64]
    if status['status'] in PAID_STATUSES:
        try:
            paid_cents = int((Decimal(status['amount']) * 100).quantize(Decimal('1')))
        except (InvalidOperation, ValueError):
            paid_cents = -1
        owner = db.session.get(User, payment.user_id)
        if payment.phone in PAYNOW_TEST_NUMBERS and not (owner and owner.unlimited):
            # A test-mode "payment": no money moved, so no credits.
            log.error('Refused test-number payment %s for user %s', payment.reference, payment.user_id)
            payment.status = 'failed'
        elif status['reference'] != payment.reference or paid_cents < payment.amount_cents:
            log.error('Paynow paid status did not match payment %s (amount %s, reference %s)',
                      payment.reference, status['amount'], status['reference'])
            payment.status = 'failed'
        else:
            payment.status = 'paid'
            payment.paid_at = now
            if not payment.granted:
                payment.granted = True
                # Commits the payment and the credits together. The ledger's
                # unique (kind, reference) stops a second grant.
                reference, provider_reference = payment.reference, payment.provider_reference
                if not credit_service.grant(payment.user_id, payment.credits, 'purchase',
                                            reference=reference,
                                            note=f'Paynow {provider_reference or reference}'):
                    # Already credited (or the account is gone): record the
                    # payment as settled without adding credits again.
                    log.error('Payment %s was paid but no credits were added now', reference)
                    payment = Payment.query.filter_by(reference=reference).first()
                    payment.status, payment.paid_at, payment.granted = 'paid', now, True
                    payment.provider_reference = provider_reference
                    db.session.commit()
                return payment
    elif status['status'] in FAILED_STATUSES:
        payment.status = 'cancelled' if status['status'] == 'cancelled' else 'failed'
    db.session.commit()
    return payment
