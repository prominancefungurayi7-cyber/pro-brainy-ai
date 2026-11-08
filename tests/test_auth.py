import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import urlparse

from app import app
from models.user import EmailVerification, SignupSignal, User, db
from services.email_verification import EmailDeliveryError, send_verification_email
from tests.helpers import csrf_token, register_client


class AuthRouteTests(unittest.TestCase):
    def setUp(self):
        self.mail_patcher = patch('services.email_verification.send_verification_email')
        self.mock_send = self.mail_patcher.start()
        self.client = app.test_client()
        self.client.get('/register')
        with app.app_context():
            db.create_all()

    def tearDown(self):
        self.mail_patcher.stop()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def test_register_login_and_logout_flow(self):
        register_response = self.client.post(
            '/register',
            data={
                'username': 'testuser',
                'email': 'test@example.com',
                'password': 'securepass123',
                '_csrf_token': csrf_token(self.client),
            },
            follow_redirects=False,
        )
        self.assertEqual(register_response.status_code, 302)

        with app.app_context():
            user = User.query.filter_by(email='test@example.com').first()
            self.assertIsNotNone(user)
            self.assertEqual(user.username, 'testuser')

        dashboard_response = self.client.get('/dashboard', follow_redirects=False)
        self.assertEqual(dashboard_response.status_code, 302)

        link = self.mock_send.call_args.args[1]
        token = urlparse(link).path.rsplit('/', 1)[1]
        self.assertEqual(self.client.get(urlparse(link).path).status_code, 200)
        verify_response = self.client.post('/verify-email', data={
            '_csrf_token': csrf_token(self.client), 'token': token,
        })
        self.assertEqual(verify_response.status_code, 302)
        self.assertEqual(self.client.get(urlparse(link).path).status_code, 302)

        login_response = self.client.post('/login', data={
            '_csrf_token': csrf_token(self.client),
            'email': 'test@example.com', 'password': 'securepass123',
        })
        self.assertEqual(login_response.status_code, 302)
        self.assertEqual(self.client.get('/dashboard').status_code, 200)

        logout_response = self.client.post('/logout', data={'_csrf_token': csrf_token(self.client)}, follow_redirects=False)
        self.assertEqual(logout_response.status_code, 302)

        protected_response = self.client.get('/dashboard', follow_redirects=False)
        self.assertEqual(protected_response.status_code, 302)

    def test_register_rejects_short_password(self):
        response = self.client.post(
            '/register',
            data={
                'username': 'testuser',
                'email': 'short@example.com',
                'password': 'short',
                '_csrf_token': csrf_token(self.client),
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Password must be at least 12 characters long.', response.data)

    def test_login_with_invalid_credentials(self):
        response = self.client.post(
            '/login',
            data={'email': 'missing@example.com', 'password': 'wrongpassword', '_csrf_token': csrf_token(self.client)},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Invalid login credentials', response.data)

    def test_tool_requires_login(self):
        for path in ('/humanizer', '/detector', '/grammar', '/essay', '/composition', '/summarizer', '/resume', '/ppt'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn('/login', response.headers['Location'])

    def test_one_login_opens_every_tool_and_restores_a_lost_session_cookie(self):
        self.client.environ_base['wsgi.url_scheme'] = 'https'
        register_client(self.client, username='Member', email='member@example.com')
        self.assertIsNotNone(self.client.get_cookie('remember_token'))
        self.client.delete_cookie('session')
        for path in ('/dashboard', '/humanizer', '/detector', '/grammar', '/essay',
                     '/composition', '/summarizer', '/resume', '/ppt'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        logout = self.client.post('/logout', data={'_csrf_token': csrf_token(self.client)})
        self.assertEqual(logout.status_code, 302)
        self.assertEqual(self.client.get('/humanizer').status_code, 302)

    def test_remember_cookie_is_secure_when_sessions_are_secure(self):
        self.client.environ_base['wsgi.url_scheme'] = 'https'
        register_client(self.client, username='Secure Member', email='secure@example.com')
        self.client.post('/logout', data={'_csrf_token': csrf_token(self.client)})
        with patch.dict(app.config, {
            'SESSION_COOKIE_SECURE': True, 'REMEMBER_COOKIE_SECURE': True,
        }):
            response = self.client.post('/login', data={
                '_csrf_token': csrf_token(self.client),
                'email': 'secure@example.com', 'password': 'securepass123',
            })
        remember_header = next(header for header in response.headers.getlist('Set-Cookie')
                               if header.startswith('remember_token='))
        session_header = next(header for header in response.headers.getlist('Set-Cookie')
                              if header.startswith('session='))
        self.assertIn('Secure', remember_header)
        self.assertIn('HttpOnly', remember_header)
        self.assertIn('SameSite=Lax', remember_header)
        self.assertIn('Secure', session_header)
        self.assertIn('Expires=', session_header)
    def test_login_session_opens_every_tool_without_reauthenticating(self):
        register_client(self.client, username='Member', email='member@example.com')
        for _ in range(2):
            for path in ('/', '/dashboard', '/humanizer', '/detector', '/grammar',
                         '/essay', '/composition', '/summarizer', '/resume', '/ppt'):
                with self.subTest(path=path):
                    response = self.client.get(path, follow_redirects=(path == '/'))
                    self.assertEqual(response.status_code, 200)
                    with self.client.session_transaction() as user_session:
                        self.assertIsNotNone(user_session.get('_user_id'))

    def test_secure_login_cookie_keeps_user_signed_in_across_tools(self):
        secure_client = app.test_client()
        secure_client.environ_base['wsgi.url_scheme'] = 'https'
        with patch.dict(app.config, {'SESSION_COOKIE_SECURE': True}):
            register_client(secure_client, username='Secure Member', email='secure@example.com')
            for path in ('/humanizer', '/grammar', '/dashboard', '/humanizer'):
                with self.subTest(path=path):
                    response = secure_client.get(path, follow_redirects=False)
                    self.assertEqual(response.status_code, 200)

    def test_no_services_are_shown_before_login(self):
        self.assertEqual(self.client.get('/').status_code, 302)
        for path in ('/login', '/register', '/verification-pending'):
            with self.subTest(path=path):
                body = self.client.get(path).data
                self.assertNotIn(b'Writing tools', body)
                self.assertNotIn(b'/humanizer', body)

    def test_post_requires_csrf_token(self):
        response = self.client.post('/register', data={
            'username': 'missingtoken', 'email': 'missing@example.com', 'password': 'securepass123',
        })
        self.assertEqual(response.status_code, 400)

    def test_same_name_on_same_browser_is_blocked(self):
        self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': 'Same Name', 'email': 'one@example.com', 'password': 'securepass123',
        })
        self.client.get('/register')
        response = self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': '  same   name ', 'email': 'two@example.com', 'password': 'securepass123',
        }, follow_redirects=True)
        self.assertIn(b'Registration limit reached', response.data)
        with app.app_context():
            self.assertEqual(User.query.count(), 1)

    def test_login_is_throttled_after_repeated_failures(self):
        for _ in range(5):
            response = self.client.post('/login', data={
                '_csrf_token': csrf_token(self.client),
                'email': 'absent@example.com', 'password': 'wrong-password',
            })
            self.assertEqual(response.status_code, 302)
        response = self.client.post('/login', data={
            '_csrf_token': csrf_token(self.client),
            'email': 'absent@example.com', 'password': 'wrong-password',
        })
        self.assertEqual(response.status_code, 429)

    def test_browser_signup_limit(self):
        for index in range(3):
            response = self.client.post('/register', data={
                '_csrf_token': csrf_token(self.client),
                'username': f'Person {index}',
                'email': f'person{index}@example.com',
                'password': 'securepass123',
            })
            self.assertEqual(response.status_code, 302)
            self.client.get('/register')
        response = self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': 'Person 4', 'email': 'person4@example.com',
            'password': 'securepass123',
        }, follow_redirects=True)
        self.assertIn(b'Registration limit reached', response.data)

    def test_same_name_across_browsers_is_flagged_not_blocked(self):
        self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': 'Common Name', 'email': 'first@example.com',
            'password': 'securepass123',
        })
        other = app.test_client()
        other.get('/register')
        response = other.post('/register', data={
            '_csrf_token': csrf_token(other),
            'username': 'common  name', 'email': 'second@example.com',
            'password': 'securepass123',
        })
        self.assertEqual(response.status_code, 302)
        with app.app_context():
            self.assertEqual(User.query.count(), 2)
            self.assertTrue(SignupSignal.query.filter_by(user_id=2).one().duplicate_name_seen)

    def test_expired_verification_link_cannot_activate_account(self):
        self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': 'Expires', 'email': 'expires@example.com',
            'password': 'securepass123',
        })
        link = self.mock_send.call_args.args[1]
        token = urlparse(link).path.rsplit('/', 1)[1]
        with app.app_context():
            record = EmailVerification.query.one()
            record.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
            db.session.commit()
        self.assertEqual(self.client.get(urlparse(link).path).status_code, 302)
        response = self.client.post('/verify-email', data={
            '_csrf_token': csrf_token(self.client), 'token': token,
        })
        self.assertEqual(response.status_code, 302)
        with app.app_context():
            self.assertIsNone(EmailVerification.query.one().verified_at)

    def test_email_delivery_failure_keeps_account_locked(self):
        self.mock_send.side_effect = EmailDeliveryError('SMTP unavailable')
        response = self.client.post('/register', data={
            '_csrf_token': csrf_token(self.client),
            'username': 'No Mail', 'email': 'nomail@example.com',
            'password': 'securepass123',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get('/dashboard').status_code, 302)
        with app.app_context():
            self.assertIsNone(EmailVerification.query.one().verified_at)

    def test_brevo_sends_verification_over_https(self):
        response = MagicMock()
        response.__enter__.return_value.status = 201
        with app.app_context(), patch.dict(app.config, {
            'EMAIL_PROVIDER': 'brevo',
            'EMAIL_SENDER': 'verified@example.com',
            'BREVO_API_KEY': 'test-key',
        }), patch('services.email_verification.request.urlopen', return_value=response) as urlopen:
            send_verification_email('member@example.com', 'https://example.com/verify-email/token')
        outgoing = urlopen.call_args.args[0]
        self.assertEqual(outgoing.full_url, 'https://api.brevo.com/v3/smtp/email')
        self.assertEqual(outgoing.get_header('Api-key'), 'test-key')
        payload = json.loads(outgoing.data)
        self.assertEqual(payload['sender']['email'], 'verified@example.com')
        self.assertEqual(payload['to'], [{'email': 'member@example.com'}])
        self.assertIn('https://example.com/verify-email/token', payload['textContent'])

    def test_brevo_rejects_failed_delivery_without_exposing_key(self):
        with app.app_context(), patch.dict(app.config, {
            'EMAIL_PROVIDER': 'brevo',
            'EMAIL_SENDER': 'verified@example.com',
            'BREVO_API_KEY': 'test-key',
        }), patch('services.email_verification.request.urlopen', side_effect=HTTPError(
            'https://api.brevo.com/v3/smtp/email', 401, 'Unauthorized', None, None,
        )):
            with self.assertRaises(EmailDeliveryError) as caught:
                send_verification_email('member@example.com', 'https://example.com/verify-email/token')
        self.assertNotIn('test-key', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
