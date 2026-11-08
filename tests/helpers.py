from unittest.mock import patch
from urllib.parse import urlparse


def csrf_token(client):
    with client.session_transaction() as session:
        token = session.get('_csrf_token')
    if token is None:
        client.get('/dashboard')
        with client.session_transaction() as session:
            token = session.get('_csrf_token')
    if token is None:
        client.get('/login')
        with client.session_transaction() as session:
            token = session['_csrf_token']
    return token


def register_client(client, username='testuser', email='test@example.com'):
    client.get('/register')
    with patch('services.email_verification.send_verification_email') as send_mail:
        response = client.post('/register', data={
            '_csrf_token': csrf_token(client),
            'username': username,
            'email': email,
            'password': 'securepass123',
        })
    assert response.status_code == 302, response.status_code
    assert send_mail.called
    link = send_mail.call_args.args[1]
    assert client.get(urlparse(link).path).status_code == 200
    verified = client.post('/verify-email', data={
        '_csrf_token': csrf_token(client),
        'token': urlparse(link).path.rsplit('/', 1)[1],
    })
    assert verified.status_code == 302
    logged_in = client.post('/login', data={
        '_csrf_token': csrf_token(client),
        'email': email,
        'password': 'securepass123',
    })
    assert logged_in.status_code == 302
    return response
