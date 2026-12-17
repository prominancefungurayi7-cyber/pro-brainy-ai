"""Redis-backed queue and shared state, observability scrubbing, and limits."""

import json
import unittest
from io import BytesIO
from unittest.mock import patch

import fakeredis
from docx import Document
from rq import Queue, SimpleWorker

from app import app
from models.user import db
from services import document_jobs, gemini_service
from services.observability import _scrub
from services.redis_client import use_redis
from tests.helpers import csrf_token, register_client


def word_file():
    document = Document()
    document.add_paragraph('The canteen opens at seven and closes after the last lunch order.')
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def append_revised(prompt, **_kwargs):
    items = json.loads(prompt.split('\n')[-1])
    return json.dumps([{'id': item['id'], 'text': item['text'] + ' Revised.'} for item in items])


class RedisQueueTests(unittest.TestCase):
    def setUp(self):
        self.redis = fakeredis.FakeStrictRedis()
        use_redis(self.redis)
        self.addCleanup(use_redis, None)
        self.previous = app.config['DOCUMENT_JOBS_INLINE']
        app.config['DOCUMENT_JOBS_INLINE'] = False
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)

    def tearDown(self):
        app.config['DOCUMENT_JOBS_INLINE'] = self.previous
        document_jobs.reset_local_state()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    @patch('services.humanizer_service.generate_response', side_effect=append_revised)
    def test_word_job_goes_through_the_rq_queue_and_worker(self, _mock_ai):
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'file': (BytesIO(word_file()), 'notes.docx'),
        }, content_type='multipart/form-data', headers={'Accept': 'application/json'})
        self.assertEqual(response.status_code, 202)
        job = response.get_json()
        self.assertEqual(job['state'], 'queued')
        queue = Queue(document_jobs.QUEUE_NAME, connection=self.redis)
        self.assertEqual(queue.count, 1)

        SimpleWorker([queue], connection=self.redis).work(burst=True)

        done = self.client.get(job['status_url']).get_json()
        self.assertEqual(done['state'], 'done')
        self.assertEqual((done['rewritten'], done['paragraphs']), (1, 1))
        result = Document(BytesIO(self.client.get(done['download_url']).data))
        self.assertTrue(result.paragraphs[0].text.endswith('Revised.'))
        # The upload itself is deleted once processed; the result is kept.
        self.assertIsNone(self.redis.get(f"docjob:{job['id']}:input"))
        self.assertGreater(self.redis.ttl(f"docjob:{job['id']}:result"), 0)

    def test_queue_limit_turns_new_jobs_away(self):
        previous = app.config['DOCUMENT_QUEUE_LIMIT']
        app.config['DOCUMENT_QUEUE_LIMIT'] = 0
        try:
            response = self.client.post('/humanizer', data={
                '_csrf_token': csrf_token(self.client),
                'file': (BytesIO(word_file()), 'notes.docx'),
            }, content_type='multipart/form-data', headers={'Accept': 'application/json'})
        finally:
            app.config['DOCUMENT_QUEUE_LIMIT'] = previous
        self.assertEqual(response.status_code, 429)
        self.assertIn('busy', response.get_json()['error'])

    def test_health_reports_the_queue(self):
        self.assertEqual(self.client.get('/health').get_json()['queue'], 'ok')

    def test_model_cooldown_is_shared_through_redis(self):
        # Earlier tests may leave in-process cooldowns behind; start clean.
        gemini_service._cooldown_until.clear()
        self.addCleanup(gemini_service._cooldown_until.clear)
        first = gemini_service.MODELS[0]
        gemini_service._mark_overloaded(first)
        self.assertEqual(gemini_service._models_in_order()[-1], first)
        self.assertGreater(self.redis.ttl('gemini:cooldown:' + first), 0)
        self.assertEqual(gemini_service._cooldown_until, {})


class GeminiModelChoiceTests(unittest.TestCase):
    def test_default_models_are_the_available_flash_lite_models(self):
        # gemini-2.5-flash now routes to 3.5 Flash-Lite and 2.5 Flash-Lite is
        # closed to new keys; 3.6/3.8 Flash double in price in January 2027.
        self.assertEqual(gemini_service.MODELS, ['gemini-3.5-flash-lite', 'gemini-3.1-flash-lite'])

    def test_thinking_is_minimal_where_supported(self):
        lite = gemini_service._model_config('gemini-3.5-flash-lite', {'max_output_tokens': 100})
        self.assertEqual(lite['thinking_config'], {'thinking_level': 'minimal'})
        flash = gemini_service._model_config('gemini-3.8-flash', None)
        self.assertEqual(flash['thinking_config'], {'thinking_level': 'low'})


class ErrorReportScrubbingTests(unittest.TestCase):
    def test_user_text_cookies_and_identity_are_removed(self):
        event = {
            'request': {'data': {'text': 'my private essay'}, 'cookies': {'session': 'x'},
                        'query_string': 'q=secret',
                        'headers': {'Cookie': 'session=x', 'X-CSRF-Token': 't', 'Accept': 'text/html'}},
            'user': {'email': 'person@example.com'},
        }
        cleaned = _scrub(event, None)
        self.assertNotIn('data', cleaned['request'])
        self.assertNotIn('cookies', cleaned['request'])
        self.assertNotIn('query_string', cleaned['request'])
        self.assertEqual(cleaned['request']['headers'], {'Accept': 'text/html'})
        self.assertNotIn('user', cleaned)


if __name__ == '__main__':
    unittest.main()
