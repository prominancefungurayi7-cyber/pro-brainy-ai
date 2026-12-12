"""The humanizer's few-shot examples: they must model the rules, and never leak."""

import json
import unittest
from unittest.mock import patch

from services.humanizer_service import _anchors, _rewrites_for_batch, humanize_text
from services.writing_style import (
    GRAMMAR_RULES, HUMANIZE_EXAMPLE_PAIRS, HUMANIZE_EXAMPLES, ai_tells, borrows_example_wording,
    dash_count, humanness_score, length_is_faithful, revision_notes,
)


class ExampleQualityTests(unittest.TestCase):
    def test_every_after_text_follows_the_rules_it_teaches(self):
        for before, after in HUMANIZE_EXAMPLE_PAIRS:
            with self.subTest(after=after[:40]):
                self.assertFalse(any(ai_tells(after).values()), ai_tells(after))
                self.assertFalse(revision_notes(after, before))
                self.assertEqual(dash_count(after), 0)
                self.assertEqual(_anchors(before), _anchors(after))  # same facts and numbers
                self.assertTrue(length_is_faithful(before, after))
                self.assertGreater(humanness_score(before, after), humanness_score(before, before))

    def test_every_before_text_shows_the_problems(self):
        for before, _after in HUMANIZE_EXAMPLE_PAIRS:
            self.assertTrue(any(ai_tells(before).values()))

    def test_examples_are_one_line_and_never_sent_with_grammar_rules(self):
        self.assertNotIn('\n', HUMANIZE_EXAMPLES)
        self.assertNotIn('STYLE EXAMPLES', GRAMMAR_RULES)


class PercentTests(unittest.TestCase):
    def test_percent_written_in_words_is_the_same_fact(self):
        self.assertEqual(_anchors('waste fell by 30%'), _anchors('waste fell by 30 percent'))
        self.assertEqual(_anchors('waste fell by 30%'), _anchors('waste fell by 30 per cent'))
        self.assertNotEqual(_anchors('waste fell by 30%'), _anchors('waste fell by 40 percent'))


class ExampleLeakTests(unittest.TestCase):
    def test_copied_example_wording_is_detected_unless_the_source_has_it(self):
        copied = 'She realised how much work my mother puts into every meal at home.'
        self.assertTrue(borrows_example_wording('She saw how hard cooking is.', copied))
        self.assertFalse(borrows_example_wording(copied, copied))
        self.assertFalse(borrows_example_wording('Cooking is hard.', 'Cooking takes real effort.'))

    @patch('services.humanizer_service.generate_response')
    def test_prompts_carry_the_examples_and_a_copying_answer_is_rejected(self, mock_ai):
        source = 'The canteen opens at 7 am and serves breakfast until 10 am every weekday.'
        good = 'Every weekday the canteen opens at 7 am, and breakfast is served until 10 am.'
        leaked = ('The canteen opens at 7 am and serves breakfast until 10 am, and the new system '
                  'is designed to be easy to use.')
        mock_ai.side_effect = [leaked, good, good, good]
        result = humanize_text(source)
        self.assertIn('STYLE EXAMPLES', mock_ai.call_args_list[0].args[0])
        self.assertNotIn('designed to be easy to use', str(result.text if hasattr(result, 'text') else result))

    @patch('services.humanizer_service.generate_response')
    def test_document_prompts_keep_the_json_items_as_the_last_line(self, mock_ai):
        def fake(prompt, **_kwargs):
            self.assertIn('STYLE EXAMPLES', prompt)
            items = json.loads(prompt.split('\n')[-1])
            return json.dumps([{'id': item['id'], 'text': item['text']} for item in items])
        mock_ai.side_effect = fake
        _rewrites_for_batch(['A paragraph about the canteen opening hours on weekdays.'])


if __name__ == '__main__':
    unittest.main()
