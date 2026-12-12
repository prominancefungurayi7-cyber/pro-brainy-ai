"""Model-answer cleanup, writer length, summary length and PDF reflow."""

import json
import unittest
from unittest.mock import patch

from services.long_form import write_long_form
from services.summarizer_service import summarize_text, summary_range
from services.upload_text import reflow_pdf_text
from services.writing_style import ai_tells, strip_markdown, tidy_output


class TidyOutputTests(unittest.TestCase):
    def test_wrapping_is_removed_but_real_sentences_stay(self):
        self.assertEqual(tidy_output('Here is the rewritten text:\n\nPlants need light.', 'x'),
                         'Plants need light.')
        self.assertEqual(tidy_output('"First.\\n\\nSecond."', 'a\n\nb'), 'First.\n\nSecond.')
        self.assertEqual(tidy_output('```\nPlants need light.\n```'), 'Plants need light.')
        self.assertEqual(tidy_output('TEXT: Plants need light.'), 'Plants need light.')
        sentence = 'Here is how it works: plants use light.'
        self.assertEqual(tidy_output(sentence, 'x'), sentence)
        quoted = '"Quoted," she said.'
        self.assertEqual(tidy_output(quoted, quoted), quoted)

    def test_markdown_is_removed(self):
        self.assertEqual(strip_markdown('## Introduction\n\nA **bold** and *light* claim. 2*3*4'),
                         'Introduction\n\nA bold and light claim. 2*3*4')

    def test_spaced_en_dashes_count_as_dash_tells(self):
        self.assertEqual(ai_tells('One thing – and another.')['em_dashes'], 1)
        self.assertEqual(ai_tells('Pages 10–12 only.')['em_dashes'], 0)

    @patch('services.humanizer_service.generate_response',
           return_value='Here is the rewritten text:\n\nThe river floods every spring, so farmers plant late.')
    def test_humanizer_never_returns_the_preface(self, _ai):
        from services.humanizer_service import humanize_text
        out = humanize_text('Every spring the river floods, so the farmers plant late.')
        self.assertFalse(out.startswith('Here is'))


class LongFormTests(unittest.TestCase):
    def test_a_short_draft_gets_one_expansion(self):
        replies = iter(['word ' * 300, '## Heading\n\n' + 'longer ' * 480])
        with patch('services.long_form.generate_response', side_effect=lambda *a, **k: next(replies)) as ai:
            essay = write_long_form('essay', '', 'Rain', 500, 'O level')
        self.assertEqual(ai.call_count, 2)
        self.assertNotIn('#', essay)
        self.assertEqual(len(essay.split()), 481)
        first = ai.call_args_list[0].args[0]
        self.assertIn('between 450 and 575 words', first)
        self.assertIn('British English', first)
        self.assertIn('no Markdown', first)

    def test_a_draft_of_the_right_length_is_used_as_is(self):
        with patch('services.long_form.generate_response', return_value='word ' * 470) as ai:
            essay = write_long_form('essay', '', 'Rain', 500, 'O level')
        self.assertEqual(ai.call_count, 1)
        self.assertEqual(len(essay.split()), 470)


class SummaryTests(unittest.TestCase):
    def test_styles_have_different_lengths_and_stay_shorter_than_the_text(self):
        self.assertLess(summary_range(800, 'concise')[1], summary_range(800, 'detailed')[0])
        for words in (20, 100, 800, 5000):
            for style in ('concise', 'detailed'):
                self.assertLess(summary_range(words, style)[1], max(words, 20))

    @patch('services.summarizer_service.generate_response', return_value='**Summary**\n\nShort.')
    def test_prompt_carries_the_range_and_output_is_plain(self, ai):
        out = summarize_text('word ' * 800, 'detailed')
        self.assertEqual(out, 'Summary\n\nShort.')
        self.assertIn('LENGTH: between 192 and 288 words', ai.call_args.args[0])


class PdfReflowTests(unittest.TestCase):
    def test_lines_inside_a_paragraph_are_joined(self):
        text = ('Introduction\nSocial media has changed how teens\ncommunicate, and the\n'
                'effects are mixed.\nIt also affects sleep.\n- first point\n- second point')
        self.assertEqual(reflow_pdf_text(text).split('\n'), [
            'Introduction',
            'Social media has changed how teens communicate, and the effects are mixed.',
            'It also affects sleep.',
            '- first point',
            '- second point',
        ])


class ThemeTests(unittest.TestCase):
    def test_pages_start_in_dark_mode_with_a_switch(self):
        from app import app
        page = app.test_client().get('/login', follow_redirects=True).get_data(as_text=True)
        base = open('templates/base.html', encoding='utf-8').read()
        self.assertIn('<html lang="en" data-theme="dark">', base)
        self.assertIn("theme === 'light'", base)
        self.assertIn('data-theme-toggle', base)
        self.assertTrue(page)


class HealthPaymentsTests(unittest.TestCase):
    def test_health_names_missing_payment_settings_only(self):
        from app import app
        previous = {k: app.config.get(k) for k in ('PAYNOW_INTEGRATION_ID', 'PAYNOW_INTEGRATION_KEY',
                                                   'PUBLIC_BASE_URL')}
        app.config.update(PAYNOW_INTEGRATION_ID='123', PAYNOW_INTEGRATION_KEY='secret-key',
                          PUBLIC_BASE_URL='example.onrender.com')
        try:
            data = app.test_client().get('/health').get_json()
            self.assertEqual(data['payments'], 'ready')
            self.assertNotIn('secret-key', json.dumps(data))
            with app.test_request_context():
                from services.billing_service import public_base_url
                self.assertEqual(public_base_url(), 'https://example.onrender.com')
        finally:
            app.config.update(previous)


if __name__ == '__main__':
    unittest.main()
