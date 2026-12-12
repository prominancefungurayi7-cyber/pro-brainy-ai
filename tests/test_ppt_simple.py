"""Presentations are written plainly and laid out like a lecture slide."""

import json
import unittest
from io import BytesIO
from unittest.mock import patch

from pptx import Presentation

from services import ppt_service


def slide(title, section='Core technique', example='Number-plate cameras erode each frame first.'):
    return {
        'section': section,
        'title': title,
        'explanation_lead': 'Erosion strips pixels from the edge of each object, so it gets smaller.',
        'bullets': ['Tiny specks disappear.', 'Thin lines can break.'],
        'example_title': 'Number-plate recognition' if example else '',
        'example': example,
        'explanation': 'Say this slowly and point at the picture.',
        'diagram_query': '',
    }


def texts(deck_slide):
    return ' '.join(s.text_frame.text for s in deck_slide.shapes if s.has_text_frame)


class PlainPresentationTests(unittest.TestCase):
    def test_prompts_ask_for_plain_words_and_lecture_order(self):
        prompts = []

        def fake(prompt, **_kwargs):
            prompts.append(prompt)
            count = json.loads(prompt.rsplit('INPUT: ', 1)[-1])['content_slides']
            return json.dumps({'slides': [slide(f'Slide {i}') for i in range(count)]})

        with patch('services.ppt_service.generate_response', side_effect=fake):
            slides = ppt_service.plan_slides('Morphological image processing', 'students', 5, 'medium')
        self.assertIn('SIMPLICITY COMES FIRST', prompts[0])
        self.assertIn('what it is and why it matters', prompts[0])
        self.assertIn('real-world "example"', prompts[0])
        self.assertEqual(slides[0]['section'], 'Core technique')
        self.assertEqual(slides[0]['example_title'], 'Number-plate recognition')
        self.assertTrue(slides[0]['key_message'].startswith('Erosion strips'))

    def test_slide_shows_section_lead_and_named_example(self):
        cleaned = [ppt_service._clean_slide(slide('Erosion')),
                   ppt_service._clean_slide(slide('Summary', section='Summary', example=''))]
        deck = Presentation(BytesIO(ppt_service.render_deck(
            'Morphology', 'students', 'medium', cleaned).getvalue()))
        first = texts(deck.slides[1])
        self.assertIn('CORE TECHNIQUE', first)
        self.assertIn('Erosion strips pixels', first)
        self.assertIn('REAL-WORLD EXAMPLE', first)
        self.assertIn('Number-plate recognition', first)
        self.assertIn('Tiny specks disappear.', first)
        # No example and no image: the points move to a REMEMBER panel.
        self.assertIn('REMEMBER', texts(deck.slides[2]))

    def test_older_answers_with_key_message_still_work(self):
        old = slide('Dilation')
        old['key_message'] = old.pop('explanation_lead')
        del old['section'], old['example_title']
        cleaned = ppt_service._clean_slide(old)
        self.assertEqual(cleaned['section'], '')
        self.assertTrue(cleaned['key_message'])


if __name__ == '__main__':
    unittest.main()
