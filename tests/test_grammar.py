"""Grammar Fixer: light corrections only, file uploads return a corrected document,
and Word documents keep labels, short fragments and report what changed."""

import json
import unittest
from io import BytesIO
from unittest.mock import patch

from docx import Document

from app import app
from models.user import AuthAttempt, db
from services.grammar_service import fix_grammar
from services.humanizer_service import DocumentHumanizationError, humanize_docx_progress, humanize_text
from services.writing_style import introduced_tells, is_light_correction
from tests.helpers import csrf_token, register_client, run_docx_job


def docx_bytes(build):
    document = Document()
    build(document)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def echo_batch(suffix):
    def rewrite(prompt, **_kwargs):
        items = json.loads(prompt.split('\n')[-1])
        return json.dumps([{'id': item['id'], 'text': item['text'] + suffix} for item in items])
    return rewrite


class CorrectionCheckTests(unittest.TestCase):
    def test_a_real_correction_is_light(self):
        self.assertTrue(is_light_correction(
            'The results was clear and the team have agreed to continue the work.',
            'The results were clear and the team has agreed to continue the work.',
        ))

    def test_a_rewrite_in_new_words_is_not_a_correction(self):
        self.assertFalse(is_light_correction(
            'The results was clear and the team have agreed to continue the work.',
            'Given these clear findings, everyone decided that the project should keep going.',
        ))

    def test_added_ai_wording_is_detected_but_existing_wording_is_allowed(self):
        source = 'We need a robust plan for the rollout next month.'
        self.assertEqual(introduced_tells(source, 'We need a robust plan for the rollout next month.'), [])
        self.assertIn('crucial', introduced_tells('We need a plan.', 'It is crucial that we have a plan.'))
        self.assertFalse(is_light_correction(
            'The team finish the report on time.',
            'Moreover, the team finished the report on time.',
        ))


class FixGrammarServiceTests(unittest.TestCase):
    @patch('services.humanizer_service.generate_response')
    def test_correct_text_comes_back_unchanged_without_retries(self, mock_ai):
        text = 'The report is finished and the figures are correct.'
        mock_ai.return_value = text
        self.assertEqual(fix_grammar(text), text)
        self.assertEqual(mock_ai.call_count, 1)

    @patch('services.humanizer_service.generate_response')
    def test_ai_style_wording_is_rejected_and_retried_with_the_reason(self, mock_ai):
        mock_ai.side_effect = [
            'Furthermore, the team delved into the report and finished it on time.',
            'The team finished the report on time.',
        ]
        self.assertEqual(fix_grammar('The team finish the report on time.'),
                         'The team finished the report on time.')
        retry_prompt = mock_ai.call_args_list[1].args[0]
        self.assertIn('added wording the writer did not use', retry_prompt)
        self.assertIn('furthermore', retry_prompt.casefold())

    @patch('services.humanizer_service.generate_response')
    def test_a_full_rewrite_is_never_returned(self, mock_ai):
        mock_ai.return_value = 'Our group wrapped up every part of the document before the deadline arrived.'
        with self.assertRaises(DocumentHumanizationError):
            fix_grammar('The team finish the report on time last week.')

    @patch('services.humanizer_service.generate_response')
    def test_changed_numbers_are_rejected(self, mock_ai):
        mock_ai.return_value = 'We has 4 days left.'.replace('has', 'have')
        with self.assertRaises(DocumentHumanizationError):
            fix_grammar('We has 3 days left.')

    @patch('services.humanizer_service.generate_response')
    def test_text_result_counts_corrected_paragraphs(self, mock_ai):
        mock_ai.return_value = 'The first line is correct here.\n\nThe second line was wrong before.'
        result = fix_grammar('The first line is correct here.\n\nThe second line were wrong before.')
        self.assertEqual((result.changed_paragraphs, result.total_paragraphs), (1, 2))


class HumanizeTextCountTests(unittest.TestCase):
    @patch('services.humanizer_service.generate_response')
    def test_short_lines_are_kept_and_changes_are_counted(self, mock_ai):
        mock_ai.return_value = ('Key Findings Revised\n\n'
                                'Most of the people we asked liked the new timetable a lot.')
        result = humanize_text('Key Findings\n\n'
                               'The majority of respondents liked the new timetable very much.')
        self.assertTrue(result.startswith('Key Findings\n\n'))
        self.assertEqual((result.changed_paragraphs, result.total_paragraphs), (1, 2))


class WordUnitTests(unittest.TestCase):
    @patch('services.humanizer_service.generate_response')
    def test_bold_label_is_kept_and_only_its_text_is_rewritten(self, mock_ai):
        def build(document):
            paragraph = document.add_paragraph()
            paragraph.add_run('Purpose:').bold = True
            paragraph.add_run(' The system lets students order meals before the lunch break.')

        seen = []

        def rewrite(prompt, **_kwargs):
            items = json.loads(prompt.split('\n')[-1])
            seen.extend(items)
            return json.dumps([{'id': item['id'], 'text': 'Students can order meals ahead of lunch.'}
                               for item in items])

        mock_ai.side_effect = rewrite
        updates = list(humanize_docx_progress(docx_bytes(build)))
        self.assertEqual(seen[0]['label'], 'Purpose:')
        self.assertEqual(seen[0]['text'], 'The system lets students order meals before the lunch break.')
        paragraph = Document(updates[-1]['file']).paragraphs[0]
        self.assertEqual(paragraph.text, 'Purpose: Students can order meals ahead of lunch.')
        self.assertTrue(paragraph.runs[0].bold)
        self.assertEqual(paragraph.runs[0].text, 'Purpose:')
        self.assertFalse(paragraph.runs[1].bold)

    @patch('services.humanizer_service.generate_response')
    def test_a_label_the_model_repeats_is_not_printed_twice(self, mock_ai):
        def build(document):
            paragraph = document.add_paragraph()
            paragraph.add_run('Payment rule:').bold = True
            paragraph.add_run(' A student cannot recieve food if there order is not paid.')

        mock_ai.return_value = json.dumps([{
            'id': 0, 'text': 'Payment rule: A student cannot receive food if their order is not paid.',
        }])
        updates = list(humanize_docx_progress(docx_bytes(build), mode='grammar'))
        paragraph = Document(updates[-1]['file']).paragraphs[0]
        self.assertEqual(paragraph.text, 'Payment rule: A student cannot receive food if their order is not paid.')
        self.assertTrue(paragraph.runs[0].bold)

    @patch('services.humanizer_service.generate_response')
    def test_short_fragments_and_table_cells_are_never_sent(self, mock_ai):
        def build(document):
            document.add_paragraph('Demo or incomplete payment boundary')
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = 'Order status'
            table.cell(0, 1).text = 'Paid'
            document.add_paragraph('Students pay for their meals using the campus wallet each day.')

        mock_ai.side_effect = echo_batch(' Revised.')
        updates = list(humanize_docx_progress(docx_bytes(build)))
        prompts = ' '.join(call.args[0] for call in mock_ai.call_args_list)
        self.assertNotIn('"Demo or incomplete payment boundary"', prompts)
        self.assertNotIn('"text": "Order status"', prompts)
        result = Document(updates[-1]['file'])
        self.assertEqual(result.paragraphs[0].text, 'Demo or incomplete payment boundary')
        self.assertEqual(result.tables[0].cell(0, 0).text, 'Order status')
        self.assertEqual(updates[-1]['rewritten'], 1)
        self.assertEqual(updates[-1]['paragraphs'], 4)


class GrammarRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)
        self.client.get('/grammar')

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def post(self, data, **kwargs):
        return self.client.post('/grammar', data={'_csrf_token': csrf_token(self.client), **data},
                                content_type='multipart/form-data', **kwargs)

    @patch('services.humanizer_service.generate_response')
    def test_word_upload_returns_a_corrected_word_file(self, mock_ai):
        def correct(prompt, **_kwargs):
            self.assertIn('Proofread each body paragraph', prompt)
            items = json.loads(prompt.split('\n')[-1])
            return json.dumps([{'id': item['id'], 'text': item['text'].replace(' are ', ' is ')}
                               for item in items])

        mock_ai.side_effect = correct
        source = docx_bytes(lambda d: (d.add_heading('Report', 1),
                                       d.add_paragraph('The canteen are open from seven every morning.'),
                                       d.add_paragraph('Payments clear within one working day.')))
        response, job, data = run_docx_job(self.client, '/grammar', {}, 'spec.docx', source)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(job['state'], 'done')
        self.assertEqual(job['tool'], 'grammar')
        self.assertEqual((job['rewritten'], job['paragraphs']), (1, 2))
        self.assertEqual(job['filename'], 'spec_corrected.docx')
        result = Document(BytesIO(data))
        self.assertEqual(result.paragraphs[0].text, 'Report')
        self.assertEqual(result.paragraphs[1].text, 'The canteen is open from seven every morning.')

    @patch('services.humanizer_service.generate_response')
    def test_word_upload_without_javascript_shows_a_progress_page(self, mock_ai):
        mock_ai.side_effect = echo_batch('')
        source = docx_bytes(lambda d: d.add_paragraph('Everything in this paragraph is already correct.'))
        response = self.post({'file': (BytesIO(source), 'notes.docx')})
        self.assertEqual(response.status_code, 303)
        page = self.client.get(response.headers['Location'])
        self.assertIn(b'Download notes_corrected.docx', page.data)
        self.assertIn(b'Corrected 0 of 1 paragraphs', page.data)

    @patch('services.humanizer_service.generate_response',
           return_value='This file has one mistake in it.')
    def test_text_upload_shows_result_and_downloads_corrected_file(self, _mock_ai):
        response = self.post({'file': (BytesIO(b'This file have one mistake in it.'), 'draft.txt')})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'This file has one mistake in it.', response.data)
        self.assertIn(b'value="draft_corrected.txt"', response.data)
        self.assertIn(b'data-auto-submit', response.data)

    @patch('services.grammar_service.humanize_text')
    @patch('services.upload_text._read_pdf', return_value='Text from a PDF file.')
    def test_pdf_upload_is_returned_as_a_word_document(self, _read_pdf, mock_fix):
        mock_fix.return_value = 'Text from a PDF file.'
        response = self.post({'file': (BytesIO(b'%PDF-1.4'), 'paper.pdf')})
        self.assertIn(b'value="paper_corrected.docx"', response.data)

    def test_download_builds_word_file_without_using_a_tool_credit(self):
        response = self.client.post('/grammar/download', data={
            '_csrf_token': csrf_token(self.client),
            'download_content': 'First line.\nSecond line.',
            'download_filename': 'paper_corrected.docx',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p.text for p in Document(BytesIO(response.data)).paragraphs],
                         ['First line.', 'Second line.'])
        with app.app_context():
            self.assertEqual(AuthAttempt.query.filter_by(scope='tool').count(), 0)

    def test_pasted_text_has_no_auto_download(self):
        with patch('services.humanizer_service.generate_response', return_value='It is fine.'):
            response = self.post({'text': 'It is fine.'})
        self.assertNotIn(b'data-auto-submit', response.data)


if __name__ == '__main__':
    unittest.main()
