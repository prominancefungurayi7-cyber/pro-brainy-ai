"""Logging and error tracking (Sentry) for the web app and the document worker.

Users' writing must never leave the app in an error report, so Sentry is set
up without request bodies, local variables, cookies or user details.
"""

import logging
import sys

_configured = False


def _scrub(event, _hint):
    request = event.get('request') or {}
    for key in ('data', 'cookies', 'query_string'):
        request.pop(key, None)
    headers = request.get('headers') or {}
    for name in list(headers):
        if name.lower() in ('cookie', 'authorization', 'x-csrf-token'):
            headers.pop(name, None)
    event.pop('user', None)
    return event


def init_observability(app=None, *, service='web'):
    global _configured
    if _configured:
        return
    _configured = True
    from config import Config

    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(
            '%(asctime)s %(levelname)s [%(name)s] %(message)s'
        ))
        root.addHandler(handler)
    root.setLevel(getattr(logging, str(Config.LOG_LEVEL).upper(), logging.INFO))

    if not Config.SENTRY_DSN or Config.TESTING:
        return
    import sentry_sdk

    sentry_sdk.init(
        dsn=Config.SENTRY_DSN,
        environment=Config.SENTRY_ENVIRONMENT,
        server_name=service,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size='never',
        traces_sample_rate=0.0,
        before_send=_scrub,
    )
    sentry_sdk.set_tag('service', service)
