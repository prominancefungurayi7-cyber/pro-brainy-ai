import base64
import json
import threading
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.shared import Inches

from app import app
from models.user import AuthAttempt, db
from services import document_jobs
from services.gemini_service import GeminiGenerationError
from tests.helpers import csrf_token, register_client, run_docx_job


def sample_document():
    doc = Document()
    doc.add_heading('Introduction', level=1)
    doc.add_paragraph().add_run('Manually bold heading').bold = True
    doc.add_paragraph('Original first body paragraph for the report.')
    table = doc.add_table(rows=2, cols=1)
    table.cell(0, 0).paragraphs[0].style = 'Heading 2'
    table.cell(0, 0).paragraphs[0].text = 'Table heading'
    table.cell(1, 0).paragraphs[0].text = 'Original table body text for the report.'
    doc.add_paragraph('Original last body paragraph for the report.')
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def append(suffix):
    def rewrite(prompt, **_kwargs):
        source = json.loads(prompt.split('\n')[-1])
        return json.dumps([{'id': item['id'], 'text': item['text'] + suffix} for item in source])
    return rewrite


class DocxHumanizerTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        document_jobs.reset_local_state()
        register_client(self.client)
        self.client.get('/humanizer')

    def tearDown(self):
        document_jobs.reset_local_state()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def tool_reservations(self):
        with app.app_context():
            return AuthAttempt.query.filter_by(scope='tool').count()

    def humanize(self, content, filename='sample.docx', **fields):
        return run_docx_job(self.client, '/humanizer', fields, filename, content)

    @patch('services.humanizer_service.generate_response')
    def test_docx_preserves_order_headings_and_table(self, mock_ai):
        def rewrite(prompt, **kwargs):
            source = json.loads(prompt.split('\n')[-1])
            rewritten_text = ' '.join(item['text'] for item in source)
            self.assertNotIn('Introduction', rewritten_text)
            self.assertNotIn('Table heading', rewritten_text)
            self.assertNotIn('Manually bold heading', rewritten_text)
            self.assertIn('READ-ONLY CONTEXT', prompt)
            self.assertEqual(kwargs['config']['response_mime_type'], 'application/json')
            self.assertTrue(kwargs['raise_on_error'])
            return json.dumps([{'id': item['id'], 'text': item['text'] + ' Humanized.'} for item in source])

        mock_ai.side_effect = rewrite
        response, job, data = self.humanize(sample_document())
        self.assertEqual(response.status_code, 202)
        self.assertEqual(job['state'], 'done')
        self.assertEqual(job['filename'], 'sample_humanized.docx')
        self.assertEqual((job['rewritten'], job['paragraphs']), (3, 3))
        result = Document(BytesIO(data))
        self.assertEqual(result.paragraphs[0].text, 'Introduction')
        self.assertEqual(result.paragraphs[1].text, 'Manually bold heading')
        self.assertEqual(result.paragraphs[2].text, 'Original first body paragraph for the report. Humanized.')
        self.assertEqual(result.tables[0].cell(0, 0).text, 'Table heading')
        self.assertEqual(result.tables[0].cell(1, 0).text, 'Original table body text for the report. Humanized.')
        self.assertEqual(result.paragraphs[3].text, 'Original last body paragraph for the report. Humanized.')
        self.assertEqual(result.paragraphs[0].style.name, 'Heading 1')
        self.assertEqual(self.tool_reservations(), 1)

    @patch('services.humanizer_service.generate_response')
    def test_download_is_a_word_file_with_the_right_name(self, mock_ai):
        mock_ai.side_effect = append(' Revised.')
        response, job, _data = self.humanize(sample_document())
        download = self.client.get(job['download_url'])
        self.assertEqual(download.status_code, 200)
        self.assertIn('sample_humanized.docx', download.headers['Content-Disposition'])
        self.assertIn('wordprocessingml', download.headers['Content-Type'])

    @patch('services.humanizer_service.generate_response')
    def test_plain_form_post_goes_to_a_progress_page(self, mock_ai):
        mock_ai.side_effect = append(' Revised.')
        response = self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'file': (BytesIO(sample_document()), 'sample.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 303)
        page = self.client.get(response.headers['Location'])
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Your document is ready', page.data)
        self.assertIn(b'Download sample_humanized.docx', page.data)

    def test_other_users_cannot_see_or_download_a_job(self):
        with patch('services.humanizer_service.generate_response', side_effect=append(' Revised.')):
            _response, job, _data = self.humanize(sample_document())
        other = app.test_client()
        register_client(other, username='other', email='other@example.com')
        self.assertEqual(other.get(job['status_url']).status_code, 404)
        self.assertEqual(other.get(job['download_url']).status_code, 404)
        self.assertEqual(other.get(f"/jobs/{job['id']}/view").status_code, 404)

    def test_job_pages_require_login(self):
        response = app.test_client().get('/jobs/' + 'a' * 32)
        self.assertEqual(response.status_code, 302)

    @patch('services.humanizer_service.generate_response', side_effect=GeminiGenerationError('AI service unavailable'))
    def test_failed_job_reports_the_error_sends_no_file_and_refunds(self, _mock_ai):
        response, job, data = self.humanize(sample_document())
        self.assertEqual(response.status_code, 202)
        self.assertEqual(job['state'], 'failed')
        self.assertIn('AI service unavailable', job['error'])
        self.assertIsNone(data)
        self.assertNotIn('download_url', job)
        self.assertEqual(self.client.get(f"/jobs/{job['id']}/download").status_code, 404)
        self.assertEqual(self.tool_reservations(), 0)

    @patch('services.humanizer_service.generate_response')
    def test_docx_recovers_from_malformed_batch_by_rewriting_smaller_groups(self, mock_ai):
        def rewrite(prompt, **_kwargs):
            source = json.loads(prompt.split('\n')[-1])
            if len(source) > 1:
                return 'I cannot format this batch.'
            return json.dumps([{'id': 0, 'text': source[0]['text'] + ' Revised.'}])

        mock_ai.side_effect = rewrite
        _response, job, data = self.humanize(sample_document())
        self.assertEqual(job['state'], 'done')
        self.assertGreater(mock_ai.call_count, 1)
        result = Document(BytesIO(data))
        self.assertEqual(result.paragraphs[0].text, 'Introduction')
        self.assertEqual(result.paragraphs[2].text, 'Original first body paragraph for the report. Revised.')
        self.assertEqual(result.tables[0].cell(1, 0).text, 'Original table body text for the report. Revised.')

    def test_invalid_docx_is_rejected_before_queueing(self):
        response, job, _data = self.humanize(b'not a word document', 'broken.docx')
        self.assertEqual(response.status_code, 422)
        self.assertIn('valid .docx', job['error'])
        self.assertEqual(self.tool_reservations(), 0)

    def test_corrupt_zip_is_rejected_before_charging(self):
        response, body, _data = self.humanize(b'PK\x03\x04 broken', 'broken.docx')
        self.assertEqual(response.status_code, 422)
        self.assertIn('valid .docx', body['error'])
        self.assertEqual(self.tool_reservations(), 0)
        with app.app_context():
            from models.credit import CreditTransaction
            self.assertEqual(CreditTransaction.query.filter_by(kind='use').count(), 0)

    @patch('services.humanizer_service.generate_response')
    def test_inherited_heading_and_mixed_formatting_are_preserved(self, mock_ai):
        document = Document()
        section_style = document.styles.add_style('Custom Section', WD_STYLE_TYPE.PARAGRAPH)
        section_style.base_style = document.styles['Heading 1']
        document.add_paragraph('A custom section title', style=section_style)
        mixed = document.add_paragraph()
        mixed.add_run('This is ')
        mixed.add_run('important').bold = True
        mixed.add_run(' body text.')
        document.add_paragraph('A plain body paragraph with enough words.')
        source = BytesIO()
        document.save(source)

        def rewrite(prompt, **_kwargs):
            items = json.loads(prompt.split('\n')[-1])
            self.assertEqual([item['text'] for item in items], ['A plain body paragraph with enough words.'])
            return json.dumps([{'id': 0, 'text': 'A clearer body paragraph.'}])

        mock_ai.side_effect = rewrite
        _response, _job, data = self.humanize(source.getvalue(), 'styled.docx')
        result = Document(BytesIO(data))
        self.assertEqual(result.paragraphs[0].text, 'A custom section title')
        self.assertEqual(result.paragraphs[1].text, 'This is important body text.')
        self.assertTrue(result.paragraphs[1].runs[1].bold)
        self.assertEqual(result.paragraphs[2].text, 'A clearer body paragraph.')

    @patch('services.humanizer_service.generate_response')
    def test_oversize_docx_fails_before_any_ai_call(self, mock_ai):
        document = Document()
        for index in range(121):
            document.add_paragraph(f'Body paragraph number {index} of the long report.')
        source = BytesIO()
        document.save(source)
        response, body, _data = self.humanize(source.getvalue(), 'large.docx')
        self.assertEqual(response.status_code, 422)
        self.assertIn('Split it into smaller Word files', body['error'])
        mock_ai.assert_not_called()

    @patch('services.humanizer_service.generate_response')
    def test_images_and_text_position_survive_rewrite(self, mock_ai):
        image = base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9pLFsAAAAASUVORK5CYII='
        )
        document = Document()
        document.add_heading('Project report', level=1)
        document.add_paragraph('Ordinary body text for the project report.')
        mixed = document.add_paragraph()
        mixed.add_run('Before image. ')
        mixed.add_run().add_picture(BytesIO(image), width=Inches(.25))
        mixed.add_run(' After image.')
        document.add_paragraph('Another body paragraph for the project report.')
        source_file = BytesIO()
        document.save(source_file)

        def rewrite(prompt, **_kwargs):
            source = json.loads(prompt.split('\n')[-1])
            self.assertNotIn('Before image', prompt)
            self.assertNotIn('After image', prompt)
            return json.dumps([{'id': item['id'], 'text': item['text'] + ' Revised.'}
                               for item in source])

        mock_ai.side_effect = rewrite
        _response, _job, data = self.humanize(source_file.getvalue(), 'illustrated.docx')
        result = Document(BytesIO(data))
        self.assertEqual([paragraph.text for paragraph in result.paragraphs], [
            'Project report', 'Ordinary body text for the project report. Revised.',
            'Before image.  After image.', 'Another body paragraph for the project report. Revised.',
        ])
        self.assertEqual(len(result.inline_shapes), 1)
        with ZipFile(BytesIO(source_file.getvalue())) as before, ZipFile(BytesIO(data)) as after:
            image_name = next(name for name in before.namelist() if name.startswith('word/media/'))
            self.assertEqual(before.read(image_name), after.read(image_name))
        self.assertEqual(mock_ai.call_count, 1)


class EmphasisInSentenceTests(unittest.TestCase):
    """A paragraph with a bold or italic phrase mid-sentence is rewritten, not skipped."""

    def document(self):
        doc = Document()
        paragraph = doc.add_paragraph('The current repository is a ')
        paragraph.add_run('Flask prototype').italic = True
        paragraph.add_run(' implemented as one application, not a set of separate services.')
        output = BytesIO()
        doc.save(output)
        return output.getvalue()

    def run_with(self, answer):
        from services.humanizer_service import humanize_docx

        prompts = []

        def fake(prompt, **_kwargs):
            prompts.append(prompt)
            source = json.loads(prompt.split('\n')[-1])
            return json.dumps([{'id': item['id'], 'text': answer(item['text'])} for item in source])

        with patch('services.humanizer_service.generate_response', side_effect=fake):
            result = humanize_docx(self.document())
        paragraph = Document(result).paragraphs[0]
        return prompts, paragraph

    def test_the_emphasised_phrase_keeps_its_formatting_and_the_rest_is_rewritten(self):
        prompts, paragraph = self.run_with(lambda text: text.replace(
            'The current repository is a', 'Right now the repository is a').replace(
            'not a set of separate services', 'rather than a group of separate services'))
        self.assertIn('\u27e6Flask prototype\u27e7', prompts[0])
        self.assertEqual(paragraph.text, 'Right now the repository is a Flask prototype implemented '
                                         'as one application, rather than a group of separate services.')
        italic = [run.text for run in paragraph.runs if run.italic and run.text]
        self.assertEqual(italic, ['Flask prototype'])
        self.assertNotIn('\u27e6', paragraph.text)

    def test_a_rewrite_that_changes_the_emphasised_phrase_is_not_used(self):
        with self.assertRaises(Exception):
            # Every attempt drops the marks, so nothing safe is found.
            self.run_with(lambda text: text.replace('\u27e6', '').replace('\u27e7', ''))


class BackgroundQueueTests(unittest.TestCase):
    """Jobs run off the request thread; per-user limits protect capacity."""

    def setUp(self):
        self.previous = {key: app.config[key] for key in ('DOCUMENT_JOBS_INLINE', 'DOCUMENT_JOBS_PER_USER')}
        app.config['DOCUMENT_JOBS_INLINE'] = False
        app.config['DOCUMENT_JOBS_PER_USER'] = 1
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        document_jobs.reset_local_state()
        register_client(self.client)
        self.release = threading.Event()
        self.started = threading.Event()

    def tearDown(self):
        self.release.set()
        app.config.update(self.previous)
        document_jobs.reset_local_state()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def slow_ai(self, prompt, **_kwargs):
        self.started.set()
        self.assertTrue(self.release.wait(5))
        return append(' Revised.')(prompt)

    def submit(self):
        return self.client.post('/humanizer', data={
            '_csrf_token': csrf_token(self.client),
            'file': (BytesIO(sample_document()), 'sample.docx'),
        }, content_type='multipart/form-data', headers={'Accept': 'application/json'})

    def wait_for(self, status_url, state):
        # Generous: shared CI machines can be slow to run the background job.
        for _ in range(400):
            job = self.client.get(status_url).get_json()
            if job['state'] == state:
                return job
            threading.Event().wait(0.05)
        self.fail(f'job did not reach {state}: {job}')

    @patch('services.humanizer_service.generate_response')
    def test_submit_returns_at_once_and_the_job_finishes_in_the_background(self, mock_ai):
        mock_ai.side_effect = self.slow_ai
        response = self.submit()
        self.assertEqual(response.status_code, 202)
        status_url = response.get_json()['status_url']
        self.assertTrue(self.started.wait(5))
        self.assertIn(self.client.get(status_url).get_json()['state'], ('queued', 'running'))
        self.release.set()
        job = self.wait_for(status_url, 'done')
        self.assertEqual(self.client.get(job['download_url']).status_code, 200)

    @patch('services.humanizer_service.generate_response')
    def test_a_user_over_their_job_limit_is_told_to_wait_and_not_charged(self, mock_ai):
        mock_ai.side_effect = self.slow_ai
        first = self.submit()
        self.assertEqual(first.status_code, 202)
        second = self.submit()
        self.assertEqual(second.status_code, 429)
        self.assertIn('already have 1 documents processing', second.get_json()['error'])
        with app.app_context():
            self.assertEqual(AuthAttempt.query.filter_by(scope='tool').count(), 1)
        self.release.set()
        self.wait_for(first.get_json()['status_url'], 'done')
        self.assertEqual(self.submit().status_code, 202)


if __name__ == '__main__':
    unittest.main()
