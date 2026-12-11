import secrets

from flask import Blueprint, flash, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy.exc import IntegrityError
from services.credits import grant_signup_bonus
from werkzeug.security import check_password_hash, generate_password_hash

from commands import owner_login
from models.user import User, db
from services.auth_security import (
    clear_login_attempts, issue_device_cookie, known_device_token,
    record_failed_login, record_signup, signup_allowed, too_many_login_attempts,
)

auth_bp = Blueprint('auth', __name__)
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(32))


def _valid_registration_email(email):
    if len(email) > 150 or email.count('@') != 1:
        return False
    local, domain = email.rsplit('@', 1)
    return bool(
        local and domain and '.' in domain
        and not domain.startswith('.') and not domain.endswith('.')
        and '..' not in domain
        and not any(char.isspace() or ord(char) < 32 for char in email)
    )


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.dashboard'))
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        if not email or not password:
            flash('Email and password are required.', 'danger')
            return redirect(url_for('auth.login'))
        # Older accounts may have been created with less strict address validation.
        if len(email) > 150 or len(password) > 1024:
            flash('Invalid login credentials. Please try again.', 'danger')
            return redirect(url_for('auth.login'))
        if too_many_login_attempts(email):
            flash('Too many login attempts. Please try again in 15 minutes.', 'danger')
            return render_template('auth/login.html'), 429
        user = User.query.filter_by(email=email).first()
        valid_password = check_password_hash(user.password if user else _DUMMY_PASSWORD_HASH, password)
        if not (user and valid_password):
            # The owner's details in the server settings always work, even
            # after a free host has emptied the database.
            owner = owner_login(email, password)
            if owner is not None:
                user, valid_password = owner, True
        if user and valid_password:
            clear_login_attempts(email)
            session.clear()
            session.permanent = True
            login_user(user, remember=True)
            flash('Welcome back!', 'success')
            return redirect(url_for('dashboard.dashboard'))
        record_failed_login(email)
        flash('Invalid login credentials. Please try again.', 'danger')
        return redirect(url_for('auth.login'))
    return render_template('auth/login.html')


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.dashboard'))
    if request.method == 'GET':
        response = make_response(render_template('auth/register.html'))
        if not known_device_token():
            issue_device_cookie(response)
        return response
    username = (request.form.get('username') or '').strip()
    email = (request.form.get('email') or '').strip().lower()
    password = request.form.get('password') or ''
    if not username or not email or not password:
        flash('Username, email, and password are required.', 'danger')
        return redirect(url_for('auth.register'))
    if len(password) < 12:
        flash('Password must be at least 12 characters long.', 'danger')
        return redirect(url_for('auth.register'))
    if request.form.get('accept_terms') != 'on':
        flash('Please accept the Terms of Service and Privacy Policy to create an account.', 'danger')
        return redirect(url_for('auth.register'))
    if (
        len(username) > 100 or len(password) > 1024 or not _valid_registration_email(email)
        or any(ord(char) < 32 for char in username)
    ):
        flash('Please check your account details and try again.', 'danger')
        return redirect(url_for('auth.register'))
    token = known_device_token()
    if not token or not signup_allowed(token, username):
        flash('Registration limit reached. Please use an existing account or contact support.', 'danger')
        return redirect(url_for('auth.register'))
    if User.query.filter_by(email=email).first():
        flash('Please use an existing account or a different email address.', 'warning')
        return redirect(url_for('auth.register'))
    try:
        user = User(username=username, email=email, password=generate_password_hash(password))
        db.session.add(user)
        db.session.flush()
        record_signup(user, token)
    except IntegrityError:
        db.session.rollback()
        flash('Please check your account details and try again.', 'danger')
        return redirect(url_for('auth.register'))
    grant_signup_bonus(user.id)
    session.clear()
    session.permanent = True
    login_user(user, remember=True)
    flash('Account created successfully.', 'success')
    return redirect(url_for('dashboard.dashboard'))


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    session.clear()
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('home'))
