"""Minimal Paynow (Zimbabwe) client: web checkout, EcoCash and InnBucks express
payments, status polls.

Follows Paynow's integration protocol: fields are posted form-encoded and
signed with a SHA-512 hash of their values, in the order sent, followed by
the integration key. Unlike the official SDK, every call has a timeout and the
hash of every reply is checked, including status polls, before it is trusted.
"""

import hashlib
import hmac
import re
from decimal import Decimal
from urllib.parse import parse_qsl, urlparse

import requests

INITIATE_URL = 'https://www.paynow.co.zw/interface/initiatetransaction'
MOBILE_URL = 'https://www.paynow.co.zw/interface/remotetransaction'
TIMEOUT_SECONDS = 15
# Paynow statuses meaning the money has been received.
PAID_STATUSES = {'paid', 'awaiting delivery', 'delivered'}
FAILED_STATUSES = {'cancelled', 'failed', 'disputed', 'refunded'}


class PaynowError(Exception):
    """A payment could not be started or checked. The message is safe to show."""


class PaynowClient:
    def __init__(self, integration_id, integration_key, session=None):
        self.integration_id = str(integration_id)
        self.integration_key = str(integration_key).strip()
        self.http = session or requests

    def _hash(self, values):
        joined = ''.join(str(value) for value in values) + self.integration_key
        return hashlib.sha512(joined.encode('utf-8')).hexdigest().upper()

    def _signed_reply(self, text):
        pairs = parse_qsl(text or '', keep_blank_values=True)
        data = {key.lower(): value for key, value in pairs}
        status = data.get('status', '').strip().lower()
        if not status:
            raise PaynowError('The payment provider sent an unreadable reply.')
        if status == 'error':
            # Paynow does not sign error replies.
            raise PaynowError(data.get('error') or 'The payment provider rejected the request.')
        received = data.get('hash', '')
        expected = self._hash(value for key, value in pairs if key.lower() != 'hash')
        if not received or not hmac.compare_digest(received.upper(), expected):
            raise PaynowError('The payment provider reply could not be verified.')
        return data

    def _post(self, url, data=None):
        try:
            response = self.http.post(url, data=data or {}, timeout=TIMEOUT_SECONDS)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise PaynowError('The payment provider could not be reached. Please try again.') from exc
        return self._signed_reply(response.text)

    def initiate(self, *, reference, amount, description, auth_email, return_url, result_url,
                 phone=None, method=None):
        """Start a payment. Returns (browser_url or None, poll_url, details dict)."""
        fields = [
            ('id', self.integration_id),
            ('reference', reference),
            ('amount', f'{Decimal(amount):.2f}'),
            ('additionalinfo', description),
            ('returnurl', return_url),
            ('resulturl', result_url),
            ('authemail', auth_email or ''),
        ]
        if method:
            fields += [('phone', phone), ('method', method)]
        fields.append(('status', 'Message'))
        fields.append(('hash', self._hash(value for _, value in fields)))
        data = self._post(MOBILE_URL if method else INITIATE_URL, dict(fields))
        poll_url = data.get('pollurl', '')
        if not _is_paynow_url(poll_url):
            raise PaynowError('The payment provider sent an invalid status link.')
        browser_url = data.get('browserurl') or None
        if browser_url and not _is_paynow_url(browser_url):
            raise PaynowError('The payment provider sent an invalid payment link.')
        return browser_url, poll_url, {
            'text': data.get('instructions') or '',
            # InnBucks: the customer approves this code in the InnBucks app.
            'code': re.sub(r'[^0-9A-Za-z]', '', data.get('authorizationcode') or '')[:40],
            'expires': (data.get('authorizationexpires') or '')[:40],
        }

    def status(self, poll_url):
        """Return the verified status: dict with status, amount, reference, paynowreference."""
        if not _is_paynow_url(poll_url):
            raise PaynowError('Invalid payment status link.')
        data = self._post(poll_url)
        return {
            'status': data.get('status', '').strip().lower(),
            'amount': data.get('amount', ''),
            'reference': data.get('reference', ''),
            'paynowreference': data.get('paynowreference', ''),
        }


def _is_paynow_url(url):
    parsed = urlparse(url or '')
    host = (parsed.hostname or '').lower()
    return parsed.scheme == 'https' and (host == 'paynow.co.zw' or host.endswith('.paynow.co.zw'))
