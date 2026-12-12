"""Paynow client signatures and the credit pack payment flow."""

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from app import app
from models.payment import Payment
from models.credit import CreditTransaction
from models.user import User, db
from services.billing_service import BillingError, credit_packs, normalize_phone
from services.credits import ledger_balance
from services.paynow_client import PaynowClient, PaynowError
from tests.helpers import csrf_token, register_client

KEY = 'test-integration-key'
POLL_URL = 'https://www.paynow.co.zw/Interface/CheckPayment/?guid=abc'


def signed(fields, key=KEY):
    values = ''.join(str(value) for _, value in fields) + key
    digest = hashlib.sha512(values.encode()).hexdigest().upper()
    return urlencode(list(fields) + [('hash', digest)])


class FakeHttp:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def post(self, url, data=None, timeout=None):
        self.calls.append((url, data, timeout))
        return SimpleNamespace(text=self.replies.pop(0), raise_for_status=lambda: None)


class PaynowClientTests(unittest.TestCase):
    def test_initiate_signs_the_request_and_verifies_the_reply(self):
        http = FakeHttp(signed([('status', 'Ok'), ('browserurl', 'https://www.paynow.co.zw/Payment/x'),
                                ('pollurl', POLL_URL)]))
        client = PaynowClient('1234', KEY, session=http)
        browser, poll, _ = client.initiate(
            reference='PB1', amount='5', description='Pro', auth_email='a@b.co',
            return_url='https://app/r', result_url='https://app/n',
        )
        self.assertEqual((browser, poll), ('https://www.paynow.co.zw/Payment/x', POLL_URL))
        url, data, timeout = http.calls[0]
        self.assertTrue(url.endswith('/initiatetransaction'))
        self.assertEqual(timeout, 15)
        self.assertEqual(data['amount'], '5.00')
        expected = hashlib.sha512(
            ('1234PB15.00Prohttps://app/rhttps://app/na@b.coMessage' + KEY).encode()
        ).hexdigest().upper()
        self.assertEqual(data['hash'], expected)

    def test_mobile_payment_uses_the_remote_endpoint_with_phone_and_method(self):
        http = FakeHttp(signed([('status', 'Ok'), ('instructions', 'Dial *151#'), ('pollurl', POLL_URL)]))
        PaynowClient('1', KEY, session=http).initiate(
            reference='PB2', amount='5', description='Pro', auth_email='a@b.co',
            return_url='r', result_url='n', phone='0771111111', method='ecocash',
        )
        url, data, _ = http.calls[0]
        self.assertTrue(url.endswith('/remotetransaction'))
        self.assertEqual((data['phone'], data['method']), ('0771111111', 'ecocash'))

    def test_innbucks_reply_gives_the_authorisation_code(self):
        http = FakeHttp(signed([('status', 'Ok'), ('pollurl', POLL_URL), ('authorizationcode', '987 654 321'),
                                ('authorizationexpires', '13-Dec-2026 10:30')]))
        _, _, details = PaynowClient('1', KEY, session=http).initiate(
            reference='PB3', amount='5', description='Pro', auth_email='a@b.co',
            return_url='r', result_url='n', phone='0712345678', method='innbucks',
        )
        self.assertEqual((details['code'], details['expires']), ('987654321', '13-Dec-2026 10:30'))

    def test_a_reply_with_a_wrong_hash_is_rejected(self):
        reply = signed([('status', 'Paid'), ('amount', '5.00'), ('reference', 'PB1')], key='other-key')
        with self.assertRaisesRegex(PaynowError, 'could not be verified'):
            PaynowClient('1', KEY, session=FakeHttp(reply)).status(POLL_URL)

    def test_an_unsigned_paid_status_is_rejected(self):
        with self.assertRaises(PaynowError):
            PaynowClient('1', KEY, session=FakeHttp('status=Paid&amount=5.00')).status(POLL_URL)

    def test_error_replies_carry_the_provider_message(self):
        with self.assertRaisesRegex(PaynowError, 'Invalid amount'):
            PaynowClient('1', KEY, session=FakeHttp('status=Error&error=Invalid+amount')).initiate(
                reference='PB', amount='5', description='x', auth_email='', return_url='r', result_url='n')

    def test_poll_urls_outside_paynow_are_refused(self):
        http = FakeHttp()
        with self.assertRaises(PaynowError):
            PaynowClient('1', KEY, session=http).status('https://evil.example/paynow.co.zw')
        self.assertEqual(http.calls, [])

    def test_zimbabwe_numbers_are_normalised_and_checked_against_the_network(self):
        self.assertEqual(normalize_phone('+263 77 123 4567', 'ecocash'), '0771234567')
        self.assertEqual(normalize_phone('0781234567', 'ecocash'), '0781234567')
        with self.assertRaisesRegex(BillingError, 'EcoCash'):
            normalize_phone('0712345678', 'ecocash')
        with self.assertRaises(BillingError):
            normalize_phone('12345', 'ecocash')


class FakeGateway:
    def __init__(self):
        self.status_reply = {'status': 'sent', 'amount': '5.00', 'reference': '', 'paynowreference': '99'}
        self.started = []

    def initiate(self, **kwargs):
        self.started.append(kwargs)
        code = '123456789' if kwargs.get('method') == 'innbucks' else ''
        return ('https://www.paynow.co.zw/Payment/x' if not kwargs.get('method') else None,
                POLL_URL, {'text': 'Approve on your phone', 'code': code, 'expires': '13-Dec-2026 10:30'})

    def status(self, poll_url):
        return dict(self.status_reply)


class BillingFlowTests(unittest.TestCase):
    def setUp(self):
        self.previous = {key: app.config.get(key) for key in (
            'PAYNOW_INTEGRATION_ID', 'PAYNOW_INTEGRATION_KEY', 'PUBLIC_BASE_URL', 'FREE_SIGNUP_CREDITS')}
        app.config.update(PAYNOW_INTEGRATION_ID='1234', PAYNOW_INTEGRATION_KEY=KEY,
                          PUBLIC_BASE_URL='https://probrainy.example', FREE_SIGNUP_CREDITS=1000)
        self.gateway = FakeGateway()
        patcher = patch('services.billing_service._client', return_value=self.gateway)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)

    def tearDown(self):
        app.config.update(self.previous)
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def checkout(self, method='ecocash', phone='0771234567', pack='starter', **extra):
        return self.client.post('/billing/checkout', data={
            '_csrf_token': csrf_token(self.client), 'pack': pack, 'method': method, 'phone': phone,
            **extra,
        })

    def pay(self, response, amount='5.00'):
        reference = response.headers['Location'].rstrip('/').split('/')[-1]
        self.gateway.status_reply.update(status='paid', reference=reference, amount=amount)
        return reference

    def user(self):
        return User.query.filter_by(email='test@example.com').one()

    def test_default_packs_start_at_five_dollars_and_get_cheaper_per_credit(self):
        with app.app_context():
            packs = list(credit_packs().values())
        self.assertEqual([str(pack['price']) for pack in packs], ['5.00', '10.00', '20.00', '50.00'])
        self.assertEqual([pack['credits'] for pack in packs], [30000, 65000, 140000, 400000])
        per_thousand = [pack['per_thousand'] for pack in packs]
        self.assertEqual(per_thousand, sorted(per_thousand, reverse=True))

    def test_pricing_page_shows_balance_packs_prices_and_activity(self):
        page = self.client.get('/pricing')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'You have <strong>1,000</strong> credits', page.data)
        self.assertIn(b'$5.00', page.data)
        self.assertIn(b'30,000 credits', page.data)
        self.assertIn(b'EcoCash', page.data)
        self.assertIn(b'AI Humanizer (Deep)', page.data)
        self.assertIn(b'Free credits', page.data)

    def test_pricing_without_credentials_hides_checkout(self):
        app.config['PAYNOW_INTEGRATION_KEY'] = None
        page = self.client.get('/pricing')
        self.assertIn(b'Online payments are not available yet', page.data)
        self.assertNotIn(b'Pay with EcoCash</button>', page.data)
        self.assertIn(b'Payments not available yet', page.data)  # the bar still shows why
        self.assertNotIn(b'PAYNOW_INTEGRATION_KEY', page.data)  # only the owner sees settings
        self.assertEqual(self.checkout().status_code, 302)
        with app.app_context():
            self.assertEqual(Payment.query.count(), 0)

    def test_owner_is_told_which_payment_settings_are_missing(self):
        app.config['PAYNOW_INTEGRATION_KEY'] = None
        with app.app_context():
            user = User.query.one()
            user.unlimited = True
            db.session.commit()
        page = self.client.get('/pricing').get_data(as_text=True)
        self.assertIn('PAYNOW_INTEGRATION_KEY', page)
        self.assertNotIn('PAYNOW_INTEGRATION_ID,', page)

    def test_ecocash_is_the_default_and_the_paynow_page_is_not_offered(self):
        page = self.client.get('/pricing').get_data(as_text=True)
        self.assertIn('value="ecocash" checked', page)
        self.assertIn('value="innbucks"', page)
        self.assertNotIn('value="web"', page)
        self.assertIn('Pay with EcoCash', page)

    def test_innbucks_payment_shows_the_code_and_app_link(self):
        response = self.checkout(method='innbucks', phone='0712345678')
        started = self.gateway.started[0]
        self.assertEqual((started['method'], started['phone']), ('innbucks', '0712345678'))
        page = self.client.get(response.headers['Location']).get_data(as_text=True)
        self.assertIn('123456789', page)
        self.assertIn('com.innbucks.customer://purchase?paymentToken=123456789', page)
        self.assertIn('13-Dec-2026 10:30', page)

    def test_express_payments_never_send_the_customer_to_a_login_page(self):
        app.config['PAYNOW_AUTH_EMAIL'] = 'merchant@example.com'
        try:
            response = self.checkout()
        finally:
            app.config['PAYNOW_AUTH_EMAIL'] = None
        self.assertEqual(self.gateway.started[0]['auth_email'], 'merchant@example.com')
        self.assertEqual(self.gateway.started[0]['method'], 'ecocash')
        self.assertIn('/billing/payments/', response.headers['Location'])
        self.assertNotIn('paynow.co.zw', response.headers['Location'])

    def test_a_custom_amount_from_one_dollar_buys_credits_at_the_starter_rate(self):
        page = self.client.get('/pricing').get_data(as_text=True)
        self.assertIn('value="custom"', page)
        self.assertIn('Every $1 buys 6,000 credits', page)
        # The checkout script is loaded once, at the end of the page, not in the title.
        self.assertEqual(page.count('js/checkout.js'), 1)
        self.assertNotIn('<script', page.split('<title>')[1].split('</title>')[0])

        response = self.checkout(pack='custom', amount='1', credits='999999')
        self.assertEqual(response.status_code, 302)
        started = self.gateway.started[0]
        self.assertEqual(str(started['amount']), '1.00')
        self.assertIn('6,000 credits', started['description'])
        reference = self.pay(response, amount='1.00')
        self.client.get(f'/billing/payments/{reference}/status')
        with app.app_context():
            payment = Payment.query.filter_by(reference=reference).one()
            self.assertEqual((payment.pack, payment.credits, payment.amount_cents), ('custom', 6000, 100))
            self.assertEqual(self.user().credits, 7000)

    def test_custom_amounts_out_of_range_or_malformed_are_refused(self):
        for amount in ('0.99', '0', '500.01', '-5', 'abc', '1.234', '', '1e3'):
            with self.subTest(amount=amount):
                response = self.checkout(pack='custom', amount=amount)
                self.assertIn('/pricing', response.headers['Location'])
        self.assertEqual(self.gateway.started, [])
        self.checkout(pack='custom', amount='$2.50')
        self.assertEqual(str(self.gateway.started[0]['amount']), '2.50')
        self.assertIn('15,000 credits', self.gateway.started[0]['description'])

    def test_only_ecocash_and_innbucks_are_offered(self):
        page = self.client.get('/pricing').get_data(as_text=True)
        self.assertIn('value="ecocash"', page)
        self.assertIn('InnBucks', page)
        self.assertNotIn('OneMoney', page)
        self.assertNotIn('value="onemoney"', page)
        # A forged OneMoney checkout is refused without contacting Paynow.
        self.checkout(method='onemoney', phone='0712345678')
        self.assertEqual(self.gateway.started, [])

    def test_mobile_payment_waits_then_adds_the_pack_credits(self):
        response = self.checkout()
        self.assertEqual(response.status_code, 302)
        self.assertIn('/billing/payments/PB', response.headers['Location'])
        started = self.gateway.started[0]
        self.assertEqual((started['method'], started['phone']), ('ecocash', '0771234567'))
        self.assertEqual(str(started['amount']), '5.00')
        self.assertIn('30,000 credits', started['description'])
        self.assertTrue(started['result_url'].startswith('https://probrainy.example/'))
        waiting = self.client.get(response.headers['Location'])
        self.assertIn(b'Waiting for your payment', waiting.data)
        reference = self.pay(response)
        # The waiting page just checked; Paynow is asked at most every 5 seconds.
        with app.app_context():
            payment = Payment.query.filter_by(reference=reference).one()
            self.assertIsNotNone(payment.checked_at)
            payment.checked_at = None
            db.session.commit()
        status = self.client.get(f'/billing/payments/{reference}/status').get_json()
        self.assertEqual(status, {'reference': reference, 'status': 'paid', 'paid': True, 'done': True})
        with app.app_context():
            user = self.user()
            self.assertEqual(user.credits, 31000)
            self.assertEqual(ledger_balance(user.id), 31000)
        page = self.client.get(f'/billing/payments/{reference}')
        self.assertIn(b'30,000 credits were added', page.data)
        self.assertIn(b'31,000 credits', self.client.get('/dashboard').data)

    def test_a_paid_payment_is_credited_only_once(self):
        reference = self.pay(self.checkout())
        self.client.get(f'/billing/payments/{reference}/status')
        self.client.post('/billing/paynow/result', data={'reference': reference})
        self.client.get(f'/billing/return/{reference}')
        with app.app_context():
            Payment.query.filter_by(reference=reference).one().status = 'sent'
            db.session.commit()
        self.client.post('/billing/paynow/result', data={'reference': reference})
        with app.app_context():
            self.assertEqual(self.user().credits, 31000)
            self.assertEqual(CreditTransaction.query.filter_by(kind='purchase').count(), 1)
            self.assertEqual(Payment.query.one().status, 'paid')

    def test_bigger_packs_add_their_credits(self):
        reference = self.pay(self.checkout(pack='pro'), amount='50.00')
        self.client.post('/billing/paynow/result', data={'reference': reference})
        with app.app_context():
            self.assertEqual(self.user().credits, 401000)

    def test_unknown_pack_is_refused(self):
        response = self.checkout(pack='free')
        self.assertIn(b'Choose a credit pack', self.client.get(response.headers['Location']).data)
        self.assertEqual(self.gateway.started, [])

    def test_underpayment_or_wrong_reference_never_adds_credits(self):
        for change in ({'amount': '0.50'}, {'reference': 'PBSOMEONEELSE'}):
            with self.subTest(change=change):
                response = self.checkout()
                self.pay(response)
                self.gateway.status_reply.update(change)
                reference = response.headers['Location'].split('/')[-1]
                status = self.client.get(f'/billing/payments/{reference}/status').get_json()
                self.assertEqual(status['status'], 'failed')
        with app.app_context():
            self.assertEqual(self.user().credits, 1000)
            self.assertEqual(CreditTransaction.query.filter_by(kind='purchase').count(), 0)

    def test_cancelled_payment_is_reported(self):
        response = self.checkout()
        reference = response.headers['Location'].split('/')[-1]
        self.gateway.status_reply.update(status='cancelled', reference=reference)
        page = self.client.get(f'/billing/payments/{reference}')
        self.assertIn(b'was not completed', page.data)

    def test_paynow_test_numbers_cannot_buy_free_credits(self):
        response = self.checkout(phone='0771111111')
        self.assertTrue(response.headers['Location'].endswith('/pricing'))
        self.assertEqual(self.gateway.started, [])
        page = self.client.get('/pricing').get_data(as_text=True)
        self.assertIn('Enter your own mobile number to pay.', page)

    def test_a_test_number_payment_already_started_is_not_credited(self):
        reference = self.pay(self.checkout())
        with app.app_context():
            Payment.query.filter_by(reference=reference).one().phone = '0771111111'
            db.session.commit()
        self.client.get(f'/billing/payments/{reference}')
        with app.app_context():
            self.assertEqual(Payment.query.one().status, 'failed')
            self.assertEqual(self.user().credits, 1000)

    def test_the_owner_may_use_test_numbers_to_try_checkout(self):
        with app.app_context():
            self.user().unlimited = True
            db.session.commit()
        self.checkout(phone='0771111111')
        self.assertEqual(self.gateway.started[0]['phone'], '0771111111')

    def test_the_paynow_web_page_is_never_used_even_from_an_old_form(self):
        response = self.checkout(method='web', phone='')
        self.assertTrue(response.headers['Location'].endswith('/pricing'))
        self.assertEqual(self.gateway.started, [])

    def test_paynow_result_notice_needs_no_form_token_and_trusts_only_the_poll(self):
        reference = self.checkout().headers['Location'].split('/')[-1]
        anonymous = app.test_client()
        response = anonymous.post('/billing/paynow/result', data={
            'reference': reference, 'status': 'Paid', 'amount': '5.00', 'hash': 'forged',
        })
        self.assertEqual(response.status_code, 200)
        with app.app_context():
            self.assertEqual(Payment.query.one().status, 'sent')
            self.assertEqual(self.user().credits, 1000)

    def test_other_users_cannot_view_a_payment(self):
        reference = self.checkout().headers['Location'].split('/')[-1]
        other = app.test_client()
        register_client(other, username='other', email='other@example.com')
        self.assertEqual(other.get(f'/billing/payments/{reference}').status_code, 404)
        self.assertEqual(other.get(f'/billing/payments/{reference}/status').status_code, 404)

    def test_invalid_phone_shows_an_error_without_contacting_paynow(self):
        response = self.checkout(phone='0712345678')
        page = self.client.get(response.headers['Location'])
        self.assertIn(b'EcoCash number (077 or 078)', page.data)
        self.assertEqual(self.gateway.started, [])


if __name__ == '__main__':
    unittest.main()
