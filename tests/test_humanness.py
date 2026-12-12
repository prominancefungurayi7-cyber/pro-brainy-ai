import json
import unittest
from io import BytesIO
from unittest.mock import patch

from docx import Document

from app import app
from models.user import AuthAttempt, db
from services.gemini_service import _model_config
from services.humanizer_service import humanize_text
from services.writing_style import ai_tells, humanness_score, revision_notes
from tests.helpers import csrf_token, register_client, run_docx_job

AI_PARAGRAPH = (
    "In today's rapidly evolving digital landscape, artificial intelligence plays a crucial "
    "role in transforming how businesses operate. Furthermore, it is important to note that "
    "AI fosters innovation, enhances efficiency, and streamlines processes. Moreover, "
    "organizations that leverage these robust tools can unlock unprecedented opportunities "
    "in 2025."
)
HUMAN_PARAGRAPH = (
    "AI is changing how businesses run. Teams use it to try new ideas and to cut slow, "
    "repetitive work out of their day, and the companies that adopt it well are finding "
    "openings they could not reach before. That matters in 2025."
)


class WritingStyleTests(unittest.TestCase):
    def test_detects_common_machine_writing_tells(self):
        tells = ai_tells(AI_PARAGRAPH)
        self.assertIn('plays a crucial role', tells['vocabulary'])
        self.assertIn('fosters', tells['vocabulary'])
        self.assertIn('leverage', tells['vocabulary'])
        self.assertIn('furthermore', tells['openers'])
        self.assertIn('moreover', tells['openers'])
        self.assertGreaterEqual(tells['triads'], 1)

    def test_natural_rewrite_scores_higher_than_formulaic_text(self):
        self.assertGreater(humanness_score(AI_PARAGRAPH, HUMAN_PARAGRAPH),
                           humanness_score(AI_PARAGRAPH, AI_PARAGRAPH))

    def test_score_penalises_dropped_content(self):
        condensed = 'AI helps businesses in 2025.'
        self.assertLess(humanness_score(AI_PARAGRAPH, condensed),
                        humanness_score(AI_PARAGRAPH, HUMAN_PARAGRAPH))

    def test_clean_text_needs_no_revision(self):
        self.assertEqual(revision_notes('We finished the report in 2 days.'), '')


class HumanizerRevisionTests(unittest.TestCase):
    @patch('services.humanizer_service.generate_response')
    def test_remaining_tells_get_one_targeted_revision(self, mock_ai):
        draft = AI_PARAGRAPH.replace('In today', 'Today, in today')
        mock_ai.side_effect = [draft, draft, HUMAN_PARAGRAPH]
        result = humanize_text(AI_PARAGRAPH, thorough=True)
        self.assertEqual(result, HUMAN_PARAGRAPH)
        revision_prompt = mock_ai.call_args_list[-1].args[0]
        self.assertIn('Fix these specific problems', revision_prompt)
        self.assertIn('leverage', revision_prompt)

    @patch('services.humanizer_service.generate_response')
    def test_standard_mode_makes_one_call_for_a_clean_rewrite(self, mock_ai):
        mock_ai.return_value = HUMAN_PARAGRAPH
        self.assertEqual(humanize_text(AI_PARAGRAPH), HUMAN_PARAGRAPH)
        self.assertEqual(mock_ai.call_count, 1)

    @patch('services.humanizer_service.generate_response')
    def test_standard_mode_revises_a_draft_that_still_reads_as_ai(self, mock_ai):
        draft = AI_PARAGRAPH.replace('In today', 'Today, in today')
        mock_ai.side_effect = [draft, HUMAN_PARAGRAPH]
        self.assertEqual(humanize_text(AI_PARAGRAPH), HUMAN_PARAGRAPH)
        self.assertEqual(mock_ai.call_count, 2)

    @patch('services.humanizer_service.generate_response')
    def test_revision_that_changes_facts_is_discarded(self, mock_ai):
        draft = AI_PARAGRAPH.replace('In today', 'Today, in today')
        mock_ai.side_effect = [draft, HUMAN_PARAGRAPH.replace('2025', '2026')]
        self.assertEqual(humanize_text(AI_PARAGRAPH), draft)

    @patch('services.humanizer_service.generate_response')
    def test_summarised_output_is_rejected(self, mock_ai):
        mock_ai.side_effect = ['AI helps businesses in 2025.', HUMAN_PARAGRAPH]
        self.assertEqual(humanize_text(AI_PARAGRAPH), HUMAN_PARAGRAPH)


class GeminiConfigTests(unittest.TestCase):
    def test_gemini_3_models_get_low_thinking_and_token_headroom(self):
        config = _model_config('gemini-3.6-flash', {'max_output_tokens': 300})
        self.assertEqual(config['thinking_config'], {'thinking_level': 'low'})
        self.assertGreater(config['max_output_tokens'], 300)

    def test_gemini_25_flash_disables_thinking_without_changing_budget(self):
        config = _model_config('gemini-2.5-flash', {'max_output_tokens': 300})
        self.assertEqual(config['thinking_config'], {'thinking_budget': 0})
        self.assertEqual(config['max_output_tokens'], 300)

    def test_caller_config_is_not_mutated(self):
        original = {'max_output_tokens': 300}
        _model_config('gemini-3.6-flash', original)
        self.assertEqual(original, {'max_output_tokens': 300})


class RouteHardeningTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def _tool_reservations(self):
        with app.app_context():
            return AuthAttempt.query.filter_by(scope='tool').count()

    @patch('services.humanizer_service.generate_response')
    def test_failed_docx_job_refunds_the_tool_use(self, mock_ai):
        mock_ai.return_value = 'not json'
        document = Document()
        document.add_paragraph('We finished the work in 2 days.')
        source = BytesIO()
        document.save(source)
        _response, job, data = run_docx_job(self.client, '/humanizer', {}, 'report.docx',
                                             source.getvalue())
        self.assertEqual(job['state'], 'failed')
        self.assertIsNone(data)
        self.assertEqual(self._tool_reservations(), 0)

    def test_rate_limit_returns_json_for_fetch_requests(self):
        with patch('app.reserve_tool_use', return_value=None):
            response = self.client.post('/ppt/download', data={
                '_csrf_token': csrf_token(self.client), 'topic': 'Rivers',
            }, headers={'Accept': 'application/json'})
        self.assertEqual(response.status_code, 429)
        self.assertIn('Tool limit reached', response.get_json()['error'])

    def test_rate_limit_renders_friendly_page_for_forms(self):
        with patch('app.reserve_tool_use', return_value=None):
            response = self.client.post('/grammar', data={
                '_csrf_token': csrf_token(self.client), 'text': 'hello',
            })
        self.assertEqual(response.status_code, 429)
        self.assertIn(b'Tool limit reached', response.data)

    @patch('services.humanizer_service.generate_response')
    def test_grammar_rejects_oversized_text_without_calling_ai(self, mock_ai):
        response = self.client.post('/grammar', data={
            '_csrf_token': csrf_token(self.client), 'text': 'a' * 20_001,
        })
        self.assertEqual(response.status_code, 422)
        mock_ai.assert_not_called()
        self.assertEqual(self._tool_reservations(), 0)

    @patch('services.long_form.generate_response')
    def test_essay_prompt_asks_for_natural_writing(self, mock_ai):
        mock_ai.return_value = 'An essay.'
        self.client.post('/essay', data={
            '_csrf_token': csrf_token(self.client), 'topic': 'Rivers',
        })
        prompt = mock_ai.call_args_list[0].args[0]
        self.assertIn('not the way an AI assistant does', prompt)
        self.assertIn(json.dumps('Rivers'), prompt)


class StyleCheckTests(unittest.TestCase):
    def test_em_dashes_and_inflated_words_are_flagged(self):
        from services.writing_style import revision_notes
        notes = revision_notes('Drought has a profound effect on farms — and it exacerbates poverty.')
        self.assertIn('em dashes', notes)
        self.assertIn('profound', notes)
        self.assertIn('exacerbate', notes)

    def test_choppy_rewrites_of_flowing_prose_are_flagged(self):
        from services.writing_style import humanness_score, is_choppy, revision_notes
        source = ('Because most farmers depend on rain rather than irrigation, a dry season quickly '
                  'turns into a failed harvest for the whole household. When the maize fails in the '
                  'silking stage, families lose both their main food and the money they would have '
                  'used to buy seed and fertiliser for the following year. Over several seasons this '
                  'pattern pushes households to sell cattle, which leaves them poorer when rain returns.')
        choppy = ('Farmers depend on rain. Irrigation is rare. Dry seasons hurt harvests. Maize fails '
                  'at silking. Families lose food. They lose money too. Seed costs money. Fertiliser '
                  'costs money. Households sell cattle. They end up poorer.')
        self.assertTrue(is_choppy(source, choppy))
        self.assertFalse(is_choppy(source, source))
        self.assertIn('short statements', revision_notes(choppy, source))
        self.assertLess(humanness_score(source, choppy), humanness_score(source, source) + 1)


if __name__ == '__main__':
    unittest.main()


class DeepModeReliabilityTests(unittest.TestCase):
    """Regressions for Thorough ('deep') mode returning nothing or cut-off text."""

    @patch('services.humanizer_service.generate_response')
    def test_one_unrewritable_paragraph_keeps_its_text_and_the_job_finishes(self, mock_ai):
        from services.humanizer_service import humanize_docx_progress

        def rewrite(prompt, **_kwargs):
            items = json.loads(prompt.split('\n')[-1])
            # The model keeps changing the number in the paragraph about 7 days.
            return json.dumps([{'id': item['id'], 'text': (
                item['text'].replace('7', '8') if '7' in item['text'] else 'Rewritten: ' + item['text']
            )} for item in items])

        mock_ai.side_effect = rewrite
        document = Document()
        document.add_paragraph('The survey ran for 7 days in every district.')
        document.add_paragraph('Most people answered the questions quickly.')
        source = BytesIO()
        document.save(source)
        updates = list(humanize_docx_progress(source.getvalue(), thorough=True))
        result = Document(updates[-1]['file'])
        self.assertEqual(result.paragraphs[0].text, 'The survey ran for 7 days in every district.')
        self.assertEqual(result.paragraphs[1].text, 'Rewritten: Most people answered the questions quickly.')
        self.assertEqual(updates[-1]['unchanged'], 1)
        self.assertEqual(updates[-2]['preserved'], 1)

    @patch('services.humanizer_service.generate_response')
    def test_long_text_is_rewritten_in_chunks_without_losing_any(self, mock_ai):
        paragraphs = [f'Paragraph {n} explains one idea in plain words for the reader. ' * 6
                      for n in range(1, 9)]
        source = '\n\n'.join(p.strip() for p in paragraphs)

        def rewrite(prompt, **_kwargs):
            marker = 'DRAFT: ' if '\nDRAFT: ' in prompt else 'TEXT: '
            text = json.loads(prompt.rsplit(marker, 1)[1].split('\nGive a distinct')[0])
            return text.replace('explains', 'describes')

        mock_ai.side_effect = rewrite
        result = humanize_text(source, thorough=True)
        self.assertGreater(mock_ai.call_count, 2)
        self.assertEqual(result.count('describes'), source.count('explains'))
        self.assertEqual(result.count('\n\n'), source.count('\n\n'))
        self.assertEqual(result.unchanged_sections, 0)

    @patch('services.humanizer_service.generate_response')
    def test_condensed_rewrite_is_never_accepted(self, mock_ai):
        source = 'The committee met on 3 occasions to review the budget, the staffing plan and the timeline for the new library. ' * 2
        mock_ai.return_value = 'The committee met 3 times.'
        with self.assertRaises(Exception):
            humanize_text(source.strip())

    def test_truncated_model_output_falls_through_to_next_model(self):
        from types import SimpleNamespace
        from services import gemini_service

        cut = SimpleNamespace(text='Half a sent', candidates=[SimpleNamespace(
            finish_reason=SimpleNamespace(name='MAX_TOKENS'))])
        whole = SimpleNamespace(text='A whole answer.', candidates=[SimpleNamespace(
            finish_reason=SimpleNamespace(name='STOP'))])
        with patch.object(gemini_service, '_client', object()), \
                patch.object(gemini_service, '_generate_with_model', side_effect=[cut, whole]):
            self.assertEqual(gemini_service.generate_response('Hello'), 'A whole answer.')

    def test_oversized_word_archive_reports_the_real_reason(self):
        from zipfile import ZipFile
        from services.humanizer_service import DocumentHumanizationError, humanize_docx

        data = BytesIO()
        with ZipFile(data, 'w') as archive:
            for n in range(2001):
                archive.writestr(f'f{n}.xml', '')
        with self.assertRaisesRegex(DocumentHumanizationError, 'too large'):
            humanize_docx(data.getvalue())
