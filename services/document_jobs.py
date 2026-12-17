"""Background processing for Word documents (humanizer and grammar fixer).

A web request only validates and queues the upload, then returns at once; the
browser polls for progress and downloads the finished file. With Redis the
job runs on the separate worker service (RQ), so long documents never tie up
web threads and many users can be served in turn. Without Redis (local
development) jobs run on a small in-process thread pool; tests can run them
inline.

Each job keeps its record, input and result in the store for
DOCUMENT_JOB_TTL_SECONDS. Only the user who submitted a job can read it.
"""

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from flask import current_app, has_app_context

from config import Config
from services.gemini_service import GeminiGenerationError
from services.humanizer_service import DocumentHumanizationError, humanize_docx_progress
from services.redis_client import get_redis

log = logging.getLogger(__name__)
QUEUE_NAME = 'documents'
JOB_TIMEOUT_SECONDS = 15 * 60
# A job whose record has not moved for this long is treated as lost (for
# example, the worker was restarted mid-job).
STALE_AFTER_SECONDS = 15 * 60
ACTIVE_STATES = ('queued', 'running')


class JobRejected(Exception):
    """The job was not queued; the message is safe to show."""


def _now():
    return time.time()


class _RedisStore:
    def __init__(self, redis, ttl):
        self.redis = redis
        self.ttl = ttl

    def save(self, record):
        self.redis.set(f"docjob:{record['id']}", json.dumps(record), ex=self.ttl)

    def get(self, job_id):
        raw = self.redis.get(f'docjob:{job_id}')
        return json.loads(raw) if raw else None

    def put_blob(self, job_id, kind, data):
        self.redis.set(f'docjob:{job_id}:{kind}', data, ex=self.ttl)

    def get_blob(self, job_id, kind):
        return self.redis.get(f'docjob:{job_id}:{kind}')

    def delete_blob(self, job_id, kind):
        self.redis.delete(f'docjob:{job_id}:{kind}')

    def active_ids(self, user_id):
        key = f'docjobs:user:{user_id}'
        self.redis.zremrangebyscore(key, 0, _now() - self.ttl)
        return [item.decode() if isinstance(item, bytes) else item
                for item in self.redis.zrange(key, 0, -1)]

    def add_active(self, user_id, job_id):
        key = f'docjobs:user:{user_id}'
        self.redis.zadd(key, {job_id: _now()})
        self.redis.expire(key, self.ttl)

    def remove_active(self, user_id, job_id):
        self.redis.zrem(f'docjobs:user:{user_id}', job_id)


class _MemoryStore:
    def __init__(self, ttl):
        self.ttl = ttl
        self.lock = threading.Lock()
        self.items = {}
        self.active = {}

    def _expire(self):
        cutoff = _now()
        for key in [k for k, (expires, _) in self.items.items() if expires < cutoff]:
            self.items.pop(key, None)

    def _put(self, key, value):
        with self.lock:
            self._expire()
            self.items[key] = (_now() + self.ttl, value)

    def _get(self, key):
        with self.lock:
            self._expire()
            item = self.items.get(key)
            return item[1] if item else None

    def save(self, record):
        self._put(f"docjob:{record['id']}", dict(record))

    def get(self, job_id):
        record = self._get(f'docjob:{job_id}')
        return dict(record) if record else None

    def put_blob(self, job_id, kind, data):
        self._put(f'docjob:{job_id}:{kind}', data)

    def get_blob(self, job_id, kind):
        return self._get(f'docjob:{job_id}:{kind}')

    def delete_blob(self, job_id, kind):
        with self.lock:
            self.items.pop(f'docjob:{job_id}:{kind}', None)

    def active_ids(self, user_id):
        with self.lock:
            cutoff = _now() - self.ttl
            jobs = self.active.setdefault(user_id, {})
            for job_id in [j for j, added in jobs.items() if added < cutoff]:
                jobs.pop(job_id)
            return list(jobs)

    def add_active(self, user_id, job_id):
        with self.lock:
            self.active.setdefault(user_id, {})[job_id] = _now()

    def remove_active(self, user_id, job_id):
        with self.lock:
            self.active.get(user_id, {}).pop(job_id, None)


_memory_store = None
_memory_lock = threading.Lock()
_executor = None
_pending = 0


def _store():
    global _memory_store
    redis = get_redis()
    if redis is not None:
        return _RedisStore(redis, Config.DOCUMENT_JOB_TTL_SECONDS)
    with _memory_lock:
        if _memory_store is None:
            _memory_store = _MemoryStore(Config.DOCUMENT_JOB_TTL_SECONDS)
        return _memory_store


def reset_local_state():
    """Tests: stop and forget in-process jobs."""
    global _memory_store, _executor, _pending
    executor = None
    with _memory_lock:
        _memory_store = None
        _pending = 0
        executor = _executor
        _executor = None
    if executor is not None:
        executor.shutdown(wait=True)


def is_stale(record):
    return (record.get('state') in ACTIVE_STATES
            and _now() - record.get('updated_at', 0) > STALE_AFTER_SECONDS)


def _active_count(store, user_id):
    count = 0
    for job_id in store.active_ids(user_id):
        record = store.get(job_id)
        if record and record.get('state') in ACTIVE_STATES and not is_stale(record):
            count += 1
        else:
            store.remove_active(user_id, job_id)
    return count


def _queue_length():
    redis = get_redis()
    if redis is not None:
        from rq import Queue

        return Queue(QUEUE_NAME, connection=redis).count
    return _pending


def submit_document_job(*, user_id, tool, content, download_name, mode=None, thorough=False,
                        reservation_id=None, credit_charge_id=None, kind='docx'):
    """Queue a background job. Returns the job id or raises JobRejected.

    kind 'docx': content is the uploaded Word file. kind 'ppt': content is the
    JSON of the presentation request.
    """
    if kind == 'docx' and not content.startswith(b'PK'):
        raise JobRejected('Please upload a valid .docx file.')
    config = current_app.config
    store = _store()
    limit = config['DOCUMENT_JOBS_PER_USER']
    if _active_count(store, user_id) >= limit:
        raise JobRejected(
            f'You already have {limit} documents processing. Please wait for one to finish.'
        )
    if _queue_length() >= config['DOCUMENT_QUEUE_LIMIT']:
        raise JobRejected('Document processing is busy. Please try again in a few minutes.')

    job_id = uuid.uuid4().hex
    record = {
        'id': job_id, 'user_id': user_id, 'tool': tool, 'mode': mode, 'kind': kind,
        'message': None, 'summary': None,
        'thorough': bool(thorough), 'filename': download_name, 'state': 'queued',
        'percent': 0, 'processed': 0, 'total': 0, 'rewritten': None, 'paragraphs': None,
        'error': None, 'reservation_id': reservation_id, 'credit_charge_id': credit_charge_id,
        'credits': _charged_credits(credit_charge_id), 'refunded': False,
        'created_at': _now(), 'updated_at': _now(),
    }
    store.put_blob(job_id, 'input', content)
    store.save(record)
    store.add_active(user_id, job_id)

    if config['DOCUMENT_JOBS_INLINE']:
        run_document_job(job_id)
    elif get_redis() is not None:
        from rq import Queue

        Queue(QUEUE_NAME, connection=get_redis()).enqueue(
            'services.document_jobs.run_document_job', job_id,
            job_id=job_id, job_timeout=JOB_TIMEOUT_SECONDS,
            result_ttl=0, failure_ttl=Config.DOCUMENT_JOB_TTL_SECONDS,
        )
    else:
        _submit_local(current_app._get_current_object(), job_id)
    return job_id


def _submit_local(app, job_id):
    global _executor, _pending
    with _memory_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=app.config['DOCUMENT_JOB_WORKERS'],
                                           thread_name_prefix='document-job')
        _pending += 1

    def run():
        global _pending
        with _memory_lock:
            _pending -= 1
        with app.app_context():
            run_document_job(job_id)

    _executor.submit(run)


def get_job(job_id, user_id):
    """The job record if it exists and belongs to user_id, else None."""
    if not isinstance(job_id, str) or len(job_id) != 32 or not job_id.isalnum():
        return None
    record = _store().get(job_id)
    if record is None or record.get('user_id') != user_id:
        return None
    if is_stale(record):
        # The worker died mid-job. Refunds are idempotent, so racing pollers
        # cannot return the credits twice.
        refunded = _refund(record)
        message = 'The document stopped unexpectedly. Please try again.'
        if refunded and record.get('credits'):
            message += ' Your credits have been returned.'
        record.update(state='failed', error=message, refunded=bool(refunded) or record.get('refunded'))
        _store().save(record)
    return record


def get_result(job_id, user_id):
    record = get_job(job_id, user_id)
    if record is None or record.get('state') != 'done':
        return None, None
    return record, _store().get_blob(job_id, 'result')


def run_document_job(job_id):
    """Worker entry point. Runs inside the Flask app context."""
    if has_app_context():
        return _run(job_id)
    from app import app
    from models.user import db

    with app.app_context():
        # RQ runs each job in a forked child: never reuse the parent's
        # database connections.
        if db.engine.url.get_backend_name() != 'sqlite':
            db.engine.dispose(close=False)
        return _run(job_id)


def _charged_credits(charge_id):
    if charge_id is None:
        return None
    from models.credit import CreditTransaction
    from models.user import db

    entry = db.session.get(CreditTransaction, charge_id)
    return -entry.delta if entry is not None else None


def _refund(record):
    """Give back the request slot and the credits of a failed job."""
    from models.user import db
    from services.auth_security import refund_tool_reservation
    from services.credits import refund as refund_credits

    try:
        if record.get('reservation_id') is not None:
            refund_tool_reservation(record['reservation_id'])
        if record.get('credit_charge_id') is not None:
            return refund_credits(record['credit_charge_id'], 'Document job failed')
    except Exception:
        db.session.rollback()
        log.exception('Could not refund a failed document job')
    return False


def _refund_kept(record, result):
    """Return the credits for paragraphs kept as written. Never fails the job."""
    from models.user import db
    from services.credits import refund_part

    try:
        return refund_part(record.get('credit_charge_id'), result.get('unchanged_words', 0),
                           result.get('billed_words', 0), 'Paragraphs kept as written were not charged')
    except Exception:
        db.session.rollback()
        log.exception('Could not return credits for kept paragraphs')
        return 0


def _run_presentation(job_id, record, content, store, save):
    from services.ppt_service import build_presentation_progress

    params = json.loads(content.decode('utf-8'))
    updates = build_presentation_progress(
        params['topic'], params['audience'], params['slides'], params['detail_level'],
        include_images=params['include_images'],
        report=lambda percent, message: save(percent=percent, message=message),
    )
    for update in updates:
        if update['type'] == 'progress':
            save(percent=update['percent'], message=update.get('message'))
        elif update['type'] == 'result':
            store.put_blob(job_id, 'result', update['file'].getvalue())
            parts = [f"{update['slides']} slides"]
            if update['examples']:
                parts.append(f"{update['examples']} worked examples")
            if params['include_images']:
                parts.append(f"{update['images']} images with captions" if update['images']
                             else 'no suitable openly licensed images were found')
            save(state='done', percent=100, message=None,
                 summary='Your presentation is ready: ' + ', '.join(parts) + '.')
            log.info('Presentation job %s done (%s slides, %s images)',
                     job_id, update['slides'], update['images'])
    if record['state'] != 'done':
        raise RuntimeError('presentation generator ended without a result')


def _run(job_id):
    store = _store()
    record = store.get(job_id)
    if record is None:
        return
    content = store.get_blob(job_id, 'input')

    def save(**changes):
        record.update(changes, updated_at=_now())
        store.save(record)

    def fail(message):
        refunded = _refund(record)
        if refunded and record.get('credits'):
            message += ' Your credits have been returned.'
        save(state='failed', error=message, refunded=bool(refunded))

    try:
        if content is None:
            fail('The upload expired before it could be processed. Please try again.')
            return
        save(state='running', percent=1)
        if record.get('kind') == 'ppt':
            _run_presentation(job_id, record, content, store, save)
            return
        for update in humanize_docx_progress(content, record['thorough'], record['mode']):
            if update['type'] == 'progress':
                save(percent=update['percent'], processed=update.get('processed', 0),
                     total=update.get('total', 0))
            elif update['type'] == 'result':
                store.put_blob(job_id, 'result', update['file'].getvalue())
                returned = _refund_kept(record, update)
                save(state='done', percent=100, rewritten=update.get('rewritten'),
                     paragraphs=update.get('paragraphs'), returned_credits=returned)
                log.info('Document job %s done (%s/%s paragraphs changed)',
                         job_id, update.get('rewritten'), update.get('paragraphs'))
        if record['state'] != 'done':
            fail('The document could not be completed. Please try again.')
    except (DocumentHumanizationError, GeminiGenerationError) as exc:
        fail(str(exc))
    except Exception:
        log.exception('Document job %s failed', job_id)
        fail('The document could not be completed. Please try again.')
    finally:
        store.delete_blob(job_id, 'input')
        store.remove_active(record['user_id'], job_id)
