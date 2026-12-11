"""Gunicorn settings for the web service.

Word documents run on the separate worker service, so web requests are short.
Text tools can still wait up to a minute on the AI, hence threads and the
120 second timeout.
"""

import os

bind = f"0.0.0.0:{os.getenv('PORT', '5000')}"
workers = int(os.getenv('WEB_CONCURRENCY', 2))
worker_class = 'gthread'
threads = int(os.getenv('GUNICORN_THREADS', 4))
timeout = 120
graceful_timeout = 30
keepalive = 5
# Recycle workers now and then to keep memory flat.
max_requests = 1000
max_requests_jitter = 100
accesslog = '-'
