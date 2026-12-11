import json
import unittest
from io import BytesIO
from unittest.mock import patch

from docx import Document

from app import app
from models.user import db
from services.humanizer_service import humanize_text
from services.gemini_service import GeminiGenerationError
from tests.helpers import csrf_token, register_client


class HumanizerQualityTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    @patch('services.humanizer_service.generate_response')
    def test_retries_changed_facts_and_selects_valid_candidate(self, mock_ai):
        mock_ai.side_effect = ['The report was finished in 3 days.',
                               'We finished the report in 2 days.']
        result = humanize_text('The report was finished in 2 days.')
        self.assertEqual(result, 'We finished the report in 2 days.')
        self.assertEqual(mock_ai.call_count, 2)

    @patch('services.humanizer_service.generate_response')
    def test_thorough_mode_compares_two_safe_candidates(self, mock_ai):
        mock_ai.side_effect = ['Furthermore, it is important to note that we finished in 2 days.',
                               'We finished in 2 days.']
        result = humanize_text('The task was finished in 2 days.', thorough=True)
        self.assertEqual(result, 'We finished in 2 days.')
        self.assertEqual(mock_ai.call_count, 2)

    @patch('services.humanizer_service.generate_response')
    def test_unchanged_first_answer_gets_one_more_rewrite_attempt(self, mock_ai):
        source = 'The task was finished in 2 days.'
        mock_ai.side_effect = [source, 'We finished the task in 2 days.']
        self.assertEqual(humanize_text(source), 'We finished the task in 2 days.')
        self.assertEqual(mock_ai.call_count, 2)

    def test_voice_feature_is_gone(self):
        page = self.client.get('/humanizer').data
        self.assertNotIn(b'voice', page.lower())
        self.assertEqual(self.client.post('/humanizer/voice', data={
            '_csrf_token': csrf_token(self.client), 'writing_samples': 'x' * 200,
        }).status_code, 404)

    @patch('services.humanizer_service.generate_response')
    def test_pasted_text_is_kept_in_the_box_after_an_error(self, mock_ai):
        mock_ai.side_effect = GeminiGenerationError('AI is busy. Please try again later.')
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client), 'text': 'My draft about 2 rivers.',
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn(b'My draft about 2 rivers.</textarea>', response.data)

    @patch('services.humanizer_service.generate_response')
    def test_docx_retries_changed_number_and_keeps_heading(self, mock_ai):
        document = Document()
        document.add_heading('Results', level=1)
        document.add_paragraph('We finished in 2 days.')
        output = BytesIO()
        document.save(output)

        def rewrite(prompt, **_kwargs):
            source = json.loads(prompt.split('\n')[-1])
            number = '3' if mock_ai.call_count == 1 else '2'
            return json.dumps([{'id': item['id'], 'text': f'We completed it in {number} days.'}
                               for item in source])

        mock_ai.side_effect = rewrite
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'file': (BytesIO(output.getvalue()), 'results.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_ai.call_count, 2)
        result = Document(BytesIO(response.data))
        self.assertEqual(result.paragraphs[0].text, 'Results')
        self.assertEqual(result.paragraphs[1].text, 'We completed it in 2 days.')

    @patch('services.humanizer_service.generate_response')
    def test_docx_retries_an_unchanged_body_paragraph(self, mock_ai):
        document = Document()
        document.add_heading('Summary', level=1)
        document.add_paragraph('The plan was discussed by the team.')
        source = BytesIO()
        document.save(source)
        mock_ai.side_effect = [
            json.dumps([{'id': 0, 'text': 'The plan was discussed by the team.'}]),
            json.dumps([{'id': 0, 'text': 'The team discussed the plan.'}]),
        ]
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'file': (BytesIO(source.getvalue()), 'summary.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_ai.call_count, 2)
        result = Document(BytesIO(response.data))
        self.assertEqual(result.paragraphs[0].text, 'Summary')
        self.assertEqual(result.paragraphs[1].text, 'The team discussed the plan.')

    @patch('services.humanizer_service.generate_response')
    def test_thorough_docx_compares_two_independent_rewrites(self, mock_ai):
        document = Document()
        document.add_heading('Results', level=1)
        document.add_paragraph('The task was finished in 2 days.')
        source = BytesIO()
        document.save(source)
        mock_ai.side_effect = [
            json.dumps([{'id': 0, 'text': 'Furthermore, the task was completed in 2 days.'}]),
            json.dumps([{'id': 0, 'text': 'We finished the task in 2 days.'}]),
        ]
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'quality': 'thorough',
            'file': (BytesIO(source.getvalue()), 'results.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 200)
        # Two separate full rewrites (no combined two-answer response to cut short),
        # then one targeted revision is skipped because the winner has no tells.
        self.assertEqual(mock_ai.call_count, 2)
        self.assertIn('different, equally faithful', mock_ai.call_args_list[1].args[0])
        result = Document(BytesIO(response.data))
        self.assertEqual(result.paragraphs[0].text, 'Results')
        self.assertEqual(result.paragraphs[1].text, 'We finished the task in 2 days.')

    @patch('services.humanizer_service.time.sleep')
    @patch('services.humanizer_service.generate_response')
    def test_thorough_docx_retries_short_rate_limit_once(self, mock_ai, sleep):
        document = Document()
        document.add_paragraph('The task was finished in 2 days.')
        source = BytesIO()
        document.save(source)
        mock_ai.side_effect = [
            GeminiGenerationError('AI is busy. Please retry in about 2 seconds.'),
            json.dumps([{'id': 0, 'text': 'We finished the task in 2 days.'}]),
            json.dumps([{'id': 0, 'text': 'The team finished the task in 2 days.'}]),
        ]
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'quality': 'thorough',
            'file': (BytesIO(source.getvalue()), 'results.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_ai.call_count, 3)
        sleep.assert_called_once_with(2)

if __name__ == '__main__':
    unittest.main()
