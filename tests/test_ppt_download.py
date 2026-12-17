import json
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image
from pptx import Presentation

from app import app
from models.user import db
from services import document_jobs
from services.ppt_image_service import DiagramImage
from tests.helpers import csrf_token, register_client


def slide(title, example=''):
    return {
        'title': title,
        'key_message': 'Water changes location and form.',
        'bullets': ['Evaporation moves water into the air.',
                    'Condensation forms clouds from water vapour.'],
        'example': example,
        'explanation': 'Explain how energy and temperature affect this stage.',
        'diagram_query': 'water cycle ' + title.lower(),
    }


class FakeGemini:
    """Answers the planner's prompts the way Gemini's JSON mode would."""

    def __init__(self, example='A puddle drying on a hot afternoon.'):
        self.prompts = []
        self.images = []
        self.example = example

    def __call__(self, prompt, **kwargs):
        self.prompts.append(prompt)
        self.images.extend(kwargs.get('images') or [])
        data = json.loads(prompt.rsplit('INPUT: ', 1)[-1]) if 'INPUT: ' in prompt else None
        if prompt.startswith('Outline exactly'):
            count = data['content_slides']
            return json.dumps({'slides': [{'title': f'Stage {i + 1}', 'focus': 'One stage.'}
                                          for i in range(count)]})
        if prompt.startswith('Write slides'):
            return json.dumps({'slides': [slide(item['title'], self.example)
                                          for item in data['write_these']]})
        if prompt.startswith('Plan exactly'):
            return json.dumps({'slides': [slide(f'Water cycle stage {i + 1}', self.example)
                                          for i in range(data['content_slides'])]})
        if prompt.startswith('Each item is an image'):
            items = json.loads(prompt.rsplit('ITEMS: ', 1)[-1])
            return json.dumps({'captions': [{'id': item['id'], 'relevant': 'Book' not in item['image_title'],
                                             'caption': 'A labelled diagram of '
                                             'evaporation, condensation and rain.'} for item in items]})
        raise AssertionError('unexpected prompt: ' + prompt[:80])


def diagram(name='Water_cycle.png'):
    image = BytesIO()
    Image.new('RGB', (240, 120), 'blue').save(image, format='PNG')
    return DiagramImage(
        image_bytes=image.getvalue(), title='Water cycle diagram',
        attribution='Example Author', license='CC BY 4.0',
        license_url='https://creativecommons.org/licenses/by/4.0/',
        source_url='https://commons.wikimedia.org/wiki/File:' + name,
        description='Diagram of the water cycle',
    )


def texts(deck_slide):
    return ' '.join(shape.text for shape in deck_slide.shapes if shape.has_text_frame)


class PowerPointDownloadTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        document_jobs.reset_local_state()
        register_client(self.client)

    def tearDown(self):
        document_jobs.reset_local_state()
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def build(self, **fields):
        """Submit like the browser does; jobs run inline in tests."""
        data = {'_csrf_token': csrf_token(self.client), 'topic': 'The water cycle',
                'audience': 'Secondary students', 'slides': '3', 'detail_level': 'medium', **fields}
        response = self.client.post('/ppt/download', data=data, headers={'Accept': 'application/json'})
        if response.status_code != 202:
            return response, response.get_json(), None
        job = self.client.get(response.get_json()['status_url']).get_json()
        deck = None
        if job.get('download_url'):
            download = self.client.get(job['download_url'])
            self.assertIn('presentationml.presentation', download.content_type)
            self.assertIn('.pptx', download.headers['Content-Disposition'])
            deck = Presentation(BytesIO(download.data))
        return response, job, deck

    @patch('services.ppt_service.find_diagram', return_value=None)
    def test_download_is_real_pptx_with_notes_examples_and_detail(self, find):
        for detail in ('fully_explanatory', 'medium', 'straightforward'):
            with self.subTest(detail=detail):
                fake = FakeGemini()
                with patch('services.ppt_service.generate_response', side_effect=fake):
                    _response, job, deck = self.build(detail_level=detail, include_diagrams='on')
                self.assertEqual(job['state'], 'done')
                self.assertEqual(len(deck.slides), 3)
                self.assertIn('The water cycle', texts(deck.slides[0]))
                self.assertIn('Evaporation', texts(deck.slides[1]))
                self.assertIn('EXAMPLE', texts(deck.slides[1]))
                self.assertIn('A puddle drying', texts(deck.slides[1]))
                notes = deck.slides[1].notes_slide.notes_text_frame.text
                self.assertIn('Explain how energy', notes)
                self.assertIn('Real-world example: A puddle', notes)
                self.assertIn(detail, fake.prompts[0])
                self.assertIn('2 worked examples', job['summary'])
        self.assertTrue(find.called)

    @patch('services.ppt_service.find_diagram', side_effect=lambda q: diagram())
    @patch('services.ppt_service.generate_response', side_effect=FakeGemini(example=''))
    def test_images_are_embedded_with_an_explanation_and_credit(self, _generate, _find):
        _response, job, deck = self.build(include_diagrams='on')
        self.assertTrue(any(shape.shape_type == 13 for shape in deck.slides[1].shapes))
        self.assertIn('A labelled diagram of evaporation', texts(deck.slides[1]))
        self.assertIn('Example Author', texts(deck.slides[1]))
        notes = deck.slides[1].notes_slide.notes_text_frame.text
        self.assertIn('What it shows: A labelled diagram', notes)
        self.assertIn('creativecommons.org/licenses/by/4.0/', notes)
        self.assertIn('commons.wikimedia.org/wiki/File:', notes)
        # The same picture is not repeated on every slide.
        self.assertFalse(any(shape.shape_type == 13 for shape in deck.slides[2].shapes))
        self.assertIn('1 images with captions', job['summary'])
        # The relevance check looks at the picture itself, sent as a small JPEG.
        fake = _generate.side_effect
        self.assertTrue(fake.images)
        label, data, mime = fake.images[0]
        self.assertIn('item id', label)
        self.assertEqual(mime, 'image/jpeg')
        self.assertTrue(data.startswith(b'\xff\xd8'))

    @patch('services.ppt_service.generate_response', side_effect=FakeGemini(example=''))
    def test_images_judged_unrelated_to_their_slide_are_left_out(self, _generate):
        from dataclasses import replace
        book = replace(diagram('Book.png'), title='Book about clouds')
        with patch('services.ppt_service.find_diagram', return_value=book):
            _response, job, deck = self.build(include_diagrams='on')
        self.assertFalse(any(shape.shape_type == 13 for s in deck.slides for shape in s.shapes))
        self.assertIn('REMEMBER', texts(list(deck.slides)[1]))
        self.assertIn('no suitable openly licensed images', job['summary'])

    @patch('services.ppt_service.find_diagram')
    @patch('services.ppt_service.generate_response', side_effect=FakeGemini())
    def test_images_are_optional(self, _generate, find):
        _response, job, deck = self.build()
        find.assert_not_called()
        self.assertFalse(any(shape.shape_type == 13 for s in deck.slides for shape in s.shapes))
        self.assertNotIn('images', job['summary'])

    @patch('services.ppt_service.generate_response', side_effect=FakeGemini())
    def test_specific_search_falls_back_to_topic_once(self, _generate):
        with patch('services.ppt_service.find_diagram',
                   side_effect=lambda query: diagram() if query == 'The water cycle' else None) as find:
            _response, _job, deck = self.build(include_diagrams='on')
        queries = [call.args[0] for call in find.call_args_list]
        self.assertEqual(queries.count('The water cycle'), 1)
        self.assertTrue(any(shape.shape_type == 13 for shape in deck.slides[1].shapes))

    @patch('services.ppt_service.find_diagram', side_effect=OSError('external media unavailable'))
    @patch('services.ppt_service.generate_response', side_effect=FakeGemini())
    def test_image_network_failure_does_not_break_the_deck(self, _generate, _find):
        _response, job, deck = self.build(include_diagrams='on')
        self.assertEqual(job['state'], 'done')
        self.assertEqual(len(deck.slides), 3)

    @patch('services.ppt_service.generate_response')
    def test_invalid_slide_count_does_not_call_ai_or_charge(self, generate):
        response, body, _ = self.build(slides='31')
        self.assertEqual(response.status_code, 422)
        self.assertIn('3 to 30', body['error'])
        generate.assert_not_called()

    @patch('services.ppt_service.generate_response', return_value='{"slides": []}')
    def test_incomplete_ai_plan_fails_the_job_and_refunds(self, _generate):
        from models.credit import CreditTransaction

        _response, job, deck = self.build()
        self.assertIsNone(deck)
        self.assertEqual(job['state'], 'failed')
        self.assertIn('plan was incomplete', job['error'])
        self.assertIn('credits have been returned', job['error'])
        with app.app_context():
            self.assertEqual(CreditTransaction.query.filter_by(kind='refund').count(), 1)

    @patch('services.ppt_service.find_diagram', side_effect=lambda q: diagram(q.replace(' ', '_')))
    def test_thirty_slide_deck_is_planned_in_batches_and_fits_the_canvas(self, _find):
        fake = FakeGemini(example='A longer worked example that walks through a realistic case so '
                          'the audience can apply the idea, written to the maximum allowed length '
                          'for an example on a slide, which is two hundred and sixty characters long.')
        with patch('services.ppt_service.generate_response', side_effect=fake):
            _response, job, deck = self.build(slides='30', detail_level='fully_explanatory',
                                              include_diagrams='on')
        self.assertEqual(job['state'], 'done')
        self.assertEqual(len(deck.slides), 30)
        kinds = [prompt.split(' ', 1)[0] for prompt in fake.prompts]
        self.assertEqual(kinds.count('Outline'), 1)
        self.assertEqual(kinds.count('Write'), 5)   # 29 content slides in batches of 6
        slides = list(deck.slides)
        self.assertIn('02  /  30', texts(slides[1]))
        self.assertIn('30  /  30', texts(slides[29]))
        for deck_slide in deck.slides:
            for shape in deck_slide.shapes:
                self.assertGreaterEqual(shape.left, 0)
                self.assertGreaterEqual(shape.top, 0)
                self.assertLessEqual(shape.left + shape.width, deck.slide_width)
                self.assertLessEqual(shape.top + shape.height, deck.slide_height)
        pictures = sum(shape.shape_type == 13 for s in deck.slides for shape in s.shapes)
        self.assertEqual(pictures, 12)  # images are capped per deck

    @patch('services.ppt_service.generate_response', side_effect=FakeGemini())
    def test_thirty_slides_cost_two_hundred_credits_each(self, _generate):
        from models.credit import CreditTransaction

        with patch('services.ppt_service.find_diagram', return_value=None):
            self.build(slides='30')
        with app.app_context():
            self.assertEqual(CreditTransaction.query.filter_by(kind='use').one().delta, -6000)


if __name__ == '__main__':
    unittest.main()
