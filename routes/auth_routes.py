from flask import Blueprint, flash, make_response, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from models.user import User, db
from services.auth_security import (
    clear_login_attempts, issue_device_cookie, known_device_token,
    record_failed_login, record_signup, signup_allowed, too_many_login_attempts,
    verification_request_allowed, record_verification_request,
)
from services.email_verification import (
    EmailDeliveryError, confirm_verification, is_email_verified,
    issue_verification, valid_verification,
)

auth_bp = Blueprint('auth', __name__)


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
        if too_many_login_attempts(email):
            flash('Too many login attempts. Please try again in 15 minutes.', 'danger')
            return render_template('auth/login.html'), 429
        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password, password):
            clear_login_attempts(email)
            if not is_email_verified(user):
                session.clear()
                session['pending_email'] = email
                if verification_request_allowed(email):
                    try:
                        if issue_verification(user):
                            record_verification_request(email)
                    except EmailDeliveryError:
                        flash('Email delivery is temporarily unavailable. Please try resending shortly.', 'danger')
                flash('Confirm your email before signing in. Check your inbox for the verification link.', 'warning')
                return redirect(url_for('auth.verification_pending'))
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
    if (
        len(username) > 100 or len(email) > 150 or len(password) > 1024
        or email.count('@') != 1 or any(char.isspace() or ord(char) < 32 for char in email)
        or not all(email.split('@')) or '.' not in email.rsplit('@', 1)[1]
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
    user = User(username=username, email=email, password=generate_password_hash(password))
    db.session.add(user)
    db.session.flush()
    record_signup(user, token)
    session.clear()
    session['pending_email'] = email
    try:
        issue_verification(user)
        record_verification_request(email)
        flash('Account created. Check your email for a verification link before logging in.', 'success')
    except EmailDeliveryError:
        flash('Account created, but the verification email could not be sent. Please try resending shortly.', 'danger')
    return redirect(url_for('auth.verification_pending'))


@auth_bp.route('/verification-pending')
def verification_pending():
    return render_template('auth/verification_pending.html', pending_email=session.get('pending_email', ''))


@auth_bp.route('/resend-verification', methods=['POST'])
def resend_verification():
    email = (request.form.get('email') or '').strip().lower()
    if email and len(email) <= 150 and verification_request_allowed(email):
        record_verification_request(email)
        user = User.query.filter_by(email=email).first()
        if user and not is_email_verified(user):
            try:
                issue_verification(user)
            except EmailDeliveryError:
                pass
    flash('If this account needs verification, a link will be sent when eligible. Check your inbox and spam folder.', 'success')
    return redirect(url_for('auth.verification_pending'))


@auth_bp.route('/verify-email/<token>')
def verify_email_link(token):
    if not valid_verification(token):
        flash('This verification link is invalid or expired. Request a new one.', 'danger')
        return redirect(url_for('auth.verification_pending'))
    response = make_response(render_template('auth/verify_email.html', token=token))
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Cache-Control'] = 'no-store'
    return response


@auth_bp.route('/verify-email', methods=['POST'])
def verify_email():
    if confirm_verification(request.form.get('token', '')):
        session.clear()
        flash('Email verified. You can now log in.', 'success')
        return redirect(url_for('auth.login'))
    flash('This verification link is invalid or expired. Request a new one.', 'danger')
    return redirect(url_for('auth.verification_pending'))


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    session.clear()
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))
