import os

os.environ.setdefault('FLASK_TESTING', '1')
os.environ.setdefault('SECRET_KEY', 'test-secret-key')
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')
# Tool tests should not run out of credits; tests/test_credits.py sets its
# own balances.
os.environ.setdefault('FREE_SIGNUP_CREDITS', '1000000')
