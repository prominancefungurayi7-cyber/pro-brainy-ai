"""Admin commands: `flask --app app users ...` and `flask --app app credits ...`.

There is deliberately no web page for these. Run them from a shell on the
server (Render: the service's Shell tab) or locally against the database.
"""

import os

import click
from flask.cli import AppGroup
from werkzeug.security import check_password_hash, generate_password_hash

from models.user import User, db
from services import credits as credit_service


def _user(email):
    user = User.query.filter_by(email=email.strip().lower()).first()
    if user is None:
        raise click.ClickException(f'No account uses {email}.')
    return user


def _claim_existing():
    return os.getenv('OWNER_CLAIM_EXISTING', '').strip().lower() in {'1', 'true', 'yes'}


def _password_matches(stored_hash, password):
    """Exact match, or the same password with stray spaces from copy-paste removed."""
    return any(candidate and check_password_hash(stored_hash, candidate)
               for candidate in dict.fromkeys((password, password.strip())))


def ensure_owner(email, username, password, claim_existing=False):
    """Create the owner account, or mark an existing one unlimited.

    An existing account is only upgraded if the password matches, so someone
    who registered the owner's email first cannot gain unlimited credits.
    ``claim_existing`` skips that check: the server admin (who alone can set
    OWNER_CLAIM_EXISTING) confirms they created the account with that email.
    Returns a short description of what happened.
    """
    email = email.strip().lower()
    password = password or ''
    user = User.query.filter_by(email=email).first()
    if user is None:
        if len(password.strip()) < 12:
            raise click.ClickException('The owner password must be at least 12 characters.')
        user = User(username=username.strip() or email.split('@')[0], email=email,
                    password=generate_password_hash(password.strip()), unlimited=True)
        db.session.add(user)
        db.session.commit()
        return 'created'
    if not claim_existing and not _password_matches(user.password, password):
        raise click.ClickException(
            'An account with this email exists but OWNER_PASSWORD does not match its password. '
            'It was not changed. If you created that account yourself, set '
            'OWNER_CLAIM_EXISTING=true (or run `users set-unlimited EMAIL`).'
        )
    if not user.unlimited:
        user.unlimited = True
        db.session.commit()
        return 'upgraded'
    return 'unchanged'


def owner_login(email, password):
    """The owner account if email and password match OWNER_EMAIL and OWNER_PASSWORD, else None.

    Lets the owner sign in even when the database was emptied (a free host that
    resets its disk): the account is created, or repaired, as unlimited with
    the password from the environment. Only the server admin can set those
    variables, so matching them proves the person is the owner.
    """
    import hmac

    owner_email = os.getenv('OWNER_EMAIL', '').strip().lower()
    owner_password = os.getenv('OWNER_PASSWORD', '')
    if not owner_email or len(owner_password.strip()) < 12 or not password:
        return None
    email_matches = hmac.compare_digest(email.strip().lower().encode(), owner_email.encode())
    password_matches = any(
        hmac.compare_digest(password.encode(), candidate.encode())
        for candidate in dict.fromkeys((owner_password, owner_password.strip()))
    )
    if not (email_matches and password_matches):
        return None
    user = User.query.filter_by(email=owner_email).first()
    if user is None:
        username = os.getenv('OWNER_USERNAME', '').strip() or owner_email.split('@')[0]
        if User.query.filter_by(username=username).first() is not None:
            username = f"{owner_email.split('@')[0]}-owner"
        user = User(username=username, email=owner_email,
                    password=generate_password_hash(password), unlimited=True)
        db.session.add(user)
    else:
        user.unlimited = True
        if not check_password_hash(user.password, password):
            user.password = generate_password_hash(password)
    db.session.commit()
    return user


def owner_configured():
    """True when the environment asks for an owner account."""
    return bool(os.getenv('OWNER_EMAIL', '').strip()
                and (os.getenv('OWNER_PASSWORD') or _claim_existing()))


def ensure_owner_quietly(logger):
    """Start-up version of ensure-owner: never stops the app from booting."""
    from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

    try:
        result = ensure_owner(os.environ['OWNER_EMAIL'], os.getenv('OWNER_USERNAME', ''),
                              os.getenv('OWNER_PASSWORD', ''), claim_existing=_claim_existing())
        # Logged as a warning so it always appears in the hosting logs.
        logger.warning('Owner account %s: %s is unlimited', result, os.environ['OWNER_EMAIL'].strip().lower())
    except IntegrityError:
        db.session.rollback()  # another worker created it at the same moment
    except (OperationalError, ProgrammingError):
        db.session.rollback()  # tables not migrated yet; `flask release` handles it
    except click.ClickException as exc:
        db.session.rollback()
        logger.warning('Owner account not set up: %s', exc.message)


def register_commands(app):
    users = AppGroup('users', help='Manage accounts.')
    credits = AppGroup('credits', help='Inspect and adjust credit balances.')

    @app.cli.command('release')
    def release_command():
        """Deploy step: apply database migrations, then ensure the owner account."""
        from flask_migrate import upgrade

        upgrade()
        _ensure_owner_from_env()

    def _ensure_owner_from_env():
        if not owner_configured():
            click.echo('OWNER_EMAIL/OWNER_PASSWORD not set: skipping owner account.')
            return
        result = ensure_owner(os.environ['OWNER_EMAIL'], os.getenv('OWNER_USERNAME', ''),
                              os.getenv('OWNER_PASSWORD', ''), claim_existing=_claim_existing())
        click.echo(f'Owner account {result}.')

    @users.command('ensure-owner')
    def ensure_owner_command():
        """Create or upgrade the owner from OWNER_EMAIL, OWNER_USERNAME, OWNER_PASSWORD.

        Does nothing when the variables are not set, so it is safe in a deploy step.
        """
        _ensure_owner_from_env()

    @users.command('create-owner')
    @click.option('--email', prompt=True)
    @click.option('--username', prompt=True)
    @click.password_option()
    def create_owner_command(email, username, password):
        """Create or upgrade an unlimited owner account (prompts for the password)."""
        click.echo(f'Owner account {ensure_owner(email, username, password)}.')

    @users.command('set-unlimited')
    @click.argument('email')
    @click.option('--off', is_flag=True, help='Remove unlimited credits instead.')
    def set_unlimited(email, off):
        """Give an existing account unlimited credits (or remove them with --off)."""
        user = _user(email)
        user.unlimited = not off
        db.session.commit()
        click.echo(f'{user.email}: unlimited={user.unlimited}')

    @credits.command('show')
    @click.argument('email')
    def show(email):
        """Balance and the last 20 changes for an account."""
        user = _user(email)
        balance = 'unlimited' if user.unlimited else f'{user.credits:,}'
        click.echo(f'{user.email}: {balance} credits (ledger total {credit_service.ledger_balance(user.id):,})')
        for entry in credit_service.recent_transactions(user.id):
            click.echo(f'  {entry.created_at:%Y-%m-%d %H:%M} {entry.kind:<12} {entry.delta:+,} '
                       f'-> {entry.balance_after:,} {entry.tool or ""} {entry.note or ""}')

    @credits.command('add')
    @click.argument('email')
    @click.argument('amount', type=int)
    @click.option('--note', default='Manual adjustment')
    def add(email, amount, note):
        """Add (or with a negative AMOUNT, remove) credits, e.g. for a support refund."""
        user = _user(email)
        credit_service.grant(user.id, amount, 'adjust', note=note)
        db.session.refresh(user)
        click.echo(f'{user.email}: {user.credits:,} credits')

    app.cli.add_command(users)
    app.cli.add_command(credits)
