import os
import hmac
import secrets

from flask import Flask, abort, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import LoginManager, current_user
from flask_migrate import Migrate
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from models.payment import Payment  # noqa: F401  (registers the table)
from models.credit import CreditTransaction  # noqa: F401
from models.user import User, db
from services.auth_security import refund_tool_reservation, reserve_tool_use
from services.credits import refund as refund_credits
from services.gemini_service import is_gemini_configured
from services.observability import init_observability
from services.redis_client import redis_ok

app = Flask(__name__)
app.config.from_object(Config)
init_observability(app)
# Render terminates TLS in front of the app; trust its scheme header so
# generated links use https.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)

PROTECTED_BLUEPRINTS = {
    'humanizer', 'detector', 'grammar', 'essay', 'composition',
    'summarizer', 'resume', 'ppt', 'jobs',
}

if (
    not app.config['DEBUG']
    and not app.config['TESTING']
    and app.config['SECRET_KEY'] == 'dev-only-change-me-before-production'
):
    raise RuntimeError(
        'Set a strong SECRET_KEY environment variable before running in production.'
    )

db.init_app(app)
migrate = Migrate(app, db, render_as_batch=True)

login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message_category = 'warning'
login_manager.init_app(app)


# Downloads of text already produced do not call the AI or use a tool credit.
QUOTA_FREE_ENDPOINTS = {
    'humanizer.humanizer_download', 'grammar.grammar_download', 'resume.resume_download',
}
# Paynow's server-to-server result notice cannot carry a form token; the
# handler trusts nothing in it and re-checks the payment with Paynow.
CSRF_EXEMPT_ENDPOINTS = {'billing.paynow_result'}


@app.context_processor
def inject_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_urlsafe(32)
    return {'csrf_token': session['_csrf_token']}


@app.before_request
def forward_old_addresses():
    # Runs first: a visitor on a retired address goes to the same page on the
    # main site. /health stays local so the hosting check keeps passing.
    target = app.config.get('SITE_REDIRECTS', {}).get((request.host or '').split(':')[0].lower())
    if target and request.path != '/health':
        path = request.full_path if request.query_string else request.path
        return redirect(target + path, code=301 if request.method in ('GET', 'HEAD') else 308)
    return None


@app.before_request
def protect_tools_and_forms():
    if request.blueprint in PROTECTED_BLUEPRINTS and not current_user.is_authenticated:
        return login_manager.unauthorized()
    if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and request.endpoint not in CSRF_EXEMPT_ENDPOINTS:
        expected = session.get('_csrf_token', '')
        supplied = request.form.get('_csrf_token', '') or request.headers.get('X-CSRF-Token', '')
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            abort(400, description='Invalid form token. Refresh the page and try again.')
    if request.blueprint in PROTECTED_BLUEPRINTS and request.method == 'POST':
        if request.endpoint not in QUOTA_FREE_ENDPOINTS:
            if not is_gemini_configured():
                abort(503, description='AI tools are temporarily unavailable.')
            reservation_id = reserve_tool_use(current_user.id)
            if reservation_id is None:
                abort(429, description='Tool limit reached. Please try again later.')
            g.tool_reservation_id = reservation_id


@app.after_request
def finalize_tool_reservation(response):
    succeeded = response.status_code < 400 and (
        getattr(g, 'tool_generated', False) or getattr(g, 'tool_deferred', False)
    )
    reservation_id = getattr(g, 'tool_reservation_id', None)
    if reservation_id and not succeeded:
        refund_tool_reservation(reservation_id)
    charge_id = getattr(g, 'credit_charge_id', None)
    if charge_id and not succeeded:
        try:
            refund_credits(charge_id, 'The request did not complete')
        except Exception:
            db.session.rollback()
            app.logger.exception('Could not refund credits for charge %s', charge_id)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    if app.config['SESSION_COOKIE_SECURE']:
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if request.endpoint != 'static' and (
        current_user.is_authenticated or response.mimetype == 'text/html'
    ):
        response.headers['Cache-Control'] = 'no-store'
    return response


@login_manager.user_loader
def load_user(user_id):
    if user_id is None:
        return None
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


from routes.admin_routes import admin_bp
from routes.auth_routes import auth_bp
from routes.composition_routes import composition_bp
from routes.credit_routes import credits_bp
from routes.dashboard_routes import dashboard_bp
from routes.detector_routes import detector_bp
from routes.essay_routes import essay_bp
from routes.grammar_routes import grammar_bp
from routes.humanizer_routes import humanizer_bp
from routes.jobs_routes import jobs_bp
from routes.legal_routes import legal_bp
from routes.payment_routes import billing_bp
from routes.ppt_routes import ppt_bp
from routes.resume_routes import resume_bp
from routes.summarizer_routes import summarizer_bp

app.register_blueprint(humanizer_bp)
app.register_blueprint(detector_bp)
app.register_blueprint(grammar_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(essay_bp)
app.register_blueprint(summarizer_bp)
app.register_blueprint(resume_bp)
app.register_blueprint(ppt_bp)
app.register_blueprint(composition_bp)
app.register_blueprint(jobs_bp)
app.register_blueprint(billing_bp)
app.register_blueprint(legal_bp)
app.register_blueprint(credits_bp)
app.register_blueprint(admin_bp)

from commands import register_commands  # noqa: E402

register_commands(app)


if app.config['AUTO_CREATE_TABLES']:
    with app.app_context():
        db.create_all()

from commands import ensure_owner_quietly, owner_configured  # noqa: E402

if owner_configured() and not app.config['TESTING']:
    # Also done by `flask release`; repeated here so the owner account exists
    # on any deployment, even one whose deploy step was not configured.

    with app.app_context():
        ensure_owner_quietly(app.logger)


@app.context_processor
def inject_credits():
    if not current_user.is_authenticated:
        return {}
    from services.billing_service import billing_enabled
    from services.credits import balance_of, client_rates, price_text

    return {'credit_balance': balance_of(current_user), 'credit_rates': client_rates(),
            'billing_enabled': billing_enabled(), 'tool_price': price_text}


@app.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.dashboard'))
    return redirect(url_for('auth.login'))


@app.route('/health')
def health():
    checks = {'gemini': 'configured' if is_gemini_configured() else 'missing_api_key'}
    try:
        db.session.execute(text('SELECT 1'))
        checks['database'] = 'ok'
    except Exception:
        db.session.rollback()
        app.logger.exception('Database health check failed')
        checks['database'] = 'unavailable'
    queue = redis_ok()
    checks['queue'] = 'in_process' if queue is None else ('ok' if queue else 'unavailable')
    # Which payment settings are still missing (names only, never values).
    from services.billing_service import missing_billing_settings
    missing = missing_billing_settings()
    checks['payments'] = 'ready' if not missing else 'missing ' + ', '.join(missing)
    healthy = (checks['gemini'] == 'configured' and checks['database'] == 'ok'
               and checks['queue'] != 'unavailable')
    return jsonify({'status': 'ok' if healthy else 'unavailable', **checks}), (200 if healthy else 503)


_ERROR_TITLES = {
    400: 'Something was wrong with that request',
    413: 'That file is too large',
    429: 'Please slow down',
}
_ERROR_DEFAULTS = {
    400: 'Refresh the page and try again.',
    413: 'Upload a file of {limit} MB or smaller.',
    429: 'You have reached the tool limit for now. Please try again later.',
}


def _wants_json():
    accept = request.headers.get('Accept', '')
    return (
        'application/json' in accept or 'text/event-stream' in accept
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )


@app.errorhandler(400)
@app.errorhandler(413)
@app.errorhandler(429)
def client_error(error):
    code = getattr(error, 'code', 400) or 400
    default = _ERROR_DEFAULTS[code].format(
        limit=max(1, app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024))
    )
    # Werkzeug fills a generic description; only show ones this app wrote.
    description = getattr(error, 'description', None)
    message = description if description and description != type(error).description else default
    if _wants_json():
        return jsonify({'error': message}), code
    return render_template('errors/error.html', title=_ERROR_TITLES[code], message=message), code


@app.errorhandler(404)
def page_not_found(error):
    return render_template('errors/404.html'), 404


@app.errorhandler(500)
def server_error(error):
    return render_template('errors/500.html'), 500


@app.errorhandler(503)
def service_unavailable(error):
    return render_template('errors/503.html'), 503


if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=app.config['DEBUG'])
