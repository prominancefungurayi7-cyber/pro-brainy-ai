import json
import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from services.ppt_image_service import _allowed_media_url, find_diagram


class CommonsDiagramTests(unittest.TestCase):
    def setUp(self):
        # These tests cover Commons search; the Wikipedia article step finds nothing.
        patcher = patch('services.ppt_image_service._wikipedia_pages', return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_media_url_rejects_external_hosts_and_redirect_paths(self):
        self.assertTrue(_allowed_media_url(
            'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/example.png'
        ))
        self.assertTrue(_allowed_media_url(
            'https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/example.png'
        ))
        for url in (
            'http://upload.wikimedia.org/wikipedia/commons/x.png',
            'https://upload.wikimedia.org.evil.test/wikipedia/commons/x.png',
            'https://upload.wikimedia.org/wikipedia/commons/../private/x.png',
            'https://upload.wikimedia.org/wikipedia/commons/x.png?token=secret',
        ):
            with self.subTest(url=url):
                self.assertFalse(_allowed_media_url(url))

    @patch('services.ppt_image_service._fetch_bounded')
    def test_fetches_licensed_relevant_image_and_preserves_attribution(self, fetch):
        image = BytesIO()
        Image.new('RGB', (80, 40), 'green').save(image, format='PNG')
        metadata = {
            'query': {'pages': [{
                'index': 0, 'title': 'File:Water cycle diagram.png',
                'imageinfo': [{
                    'mime': 'image/png',
                    'thumburl': 'https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/water.png?utm_source=commons.wikimedia.org',
                    'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Water_cycle_diagram.png',
                    'extmetadata': {
                        'Artist': {'value': '<a>Example Artist</a>'},
                        'LicenseShortName': {'value': 'CC BY 4.0'},
                        'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by/4.0/'},
                    },
                }],
            }]},
        }
        fetch.side_effect = [
            (json.dumps(metadata).encode(), 'application/json'),
            (image.getvalue(), 'image/png'),
        ]
        result = find_diagram('water cycle')
        self.assertIsNotNone(result)
        self.assertEqual(result.attribution, 'Example Artist')
        self.assertEqual(result.license, 'CC BY 4.0')
        self.assertEqual(result.image_bytes, image.getvalue())
        self.assertEqual(
            fetch.call_args_list[1].args[0],
            'https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/water.png',
        )

    def test_scanned_documents_are_not_illustrations(self):
        from services.ppt_image_service import is_document_scan
        self.assertTrue(is_document_scan('The Solar System by Percival Lowell', 'application/pdf'))
        self.assertTrue(is_document_scan('Integrated power systems title page', 'image/jpeg'))
        self.assertTrue(is_document_scan('Solar energy book cover', 'image/png'))
        self.assertFalse(is_document_scan('Solar panels on a house roof', 'image/jpeg'))
        self.assertFalse(is_document_scan('Photovoltaic cell diagram', 'image/svg+xml'))

    @patch('services.ppt_image_service._fetch_bounded')
    def test_unlicensed_results_never_download(self, fetch):
        metadata = {
            'query': {'pages': [{
                'index': 0, 'title': 'File:Water cycle diagram.png',
                'imageinfo': [{
                    'thumburl': 'https://upload.wikimedia.org/wikipedia/commons/x.png',
                    'extmetadata': {
                        'Artist': {'value': 'Artist'},
                        'LicenseShortName': {'value': 'Unknown'},
                    },
                }],
            }]},
        }
        fetch.return_value = json.dumps(metadata).encode(), 'application/json'
        self.assertIsNone(find_diagram('water cycle'))
        # Two searches ('water cycle', then 'water cycle diagram'), no image downloads.
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(all('api.php' in call.args[0] for call in fetch.call_args_list))
        # Only pictures and drawings are searched, never scanned PDFs.
        self.assertTrue(all('filetype%3Abitmap%7Cdrawing' in call.args[0] for call in fetch.call_args_list))

    @patch('services.ppt_image_service._fetch_bounded')
    def test_search_drops_words_like_diagram_on_the_second_try(self, fetch):
        fetch.return_value = json.dumps({'query': {'pages': []}}).encode(), 'application/json'
        self.assertIsNone(find_diagram('charge controller diagram'))
        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertIn('charge+controller+diagram+filetype', urls[0])
        self.assertIn('charge+controller+filetype', urls[1])

    def test_translated_diagrams_are_skipped(self):
        from services.ppt_image_service import _foreign_labels
        for title in ('Photovoltaic cell es.png', 'Water cycle-fr.svg', 'Cell (de).png'):
            self.assertTrue(_foreign_labels(title), title)
        for title in ('Rooftop Solar Panels 3KW.jpg', 'Electrical fuse box 1.jpg', 'Water cycle.png'):
            self.assertFalse(_foreign_labels(title), title)


def _png(size=(400, 300)):
    image = BytesIO()
    Image.new('RGB', size, 'white').save(image, format='PNG')
    return image.getvalue()


def _file_page(title, width=400, height=300):
    return {'title': 'File:' + title, 'imageinfo': [{
        'mime': 'image/png', 'width': width, 'height': height,
        'thumburl': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/' + title.replace(' ', '_'),
        'descriptionurl': 'https://commons.wikimedia.org/wiki/File:' + title.replace(' ', '_'),
        'extmetadata': {'LicenseShortName': {'value': 'Public domain'}},
    }]}


class WikipediaArticleImageTests(unittest.TestCase):
    @patch('services.ppt_image_service._fetch_bounded')
    def test_article_pictures_are_used_in_page_order_without_icons(self, fetch):
        responses = {
            'list=search': {'query': {'search': [{'title': 'Dilation (morphology)'}]}},
            'action=parse': {'parse': {'images': ['Semi-protection-shackle.svg', 'Tiny.png',
                                                  'Dilation.png', 'Grayscale.gif']}},
            'prop=imageinfo': {'query': {'pages': [
                _file_page('Dilation.png'), _file_page('Tiny.png', 40, 40)]}},
        }

        def fake(url, _limit):
            if 'upload.wikimedia.org' in url:
                return _png(), 'image/png'
            for key, value in responses.items():
                if key in url:
                    return json.dumps(value).encode(), 'application/json'
            raise AssertionError(url)

        fetch.side_effect = fake
        result = find_diagram('dilation morphology')
        self.assertIsNotNone(result)
        self.assertEqual(result.title, 'Dilation')
        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertIn('en.wikipedia.org', urls[0])
        # Icons and animations are never asked about; the tiny picture is skipped.
        info_url = next(url for url in urls if 'prop=imageinfo' in url)
        self.assertNotIn('shackle', info_url)
        self.assertNotIn('Grayscale', info_url)
        self.assertNotIn('Tiny', urls[-1])

    @patch('services.ppt_image_service._fetch_bounded')
    def test_an_unrelated_article_is_not_used(self, fetch):
        from services.ppt_image_service import _wikipedia_pages
        fetch.return_value = (json.dumps({'query': {'search': [{'title': 'Pancake'}]}}).encode(),
                              'application/json')
        self.assertEqual(_wikipedia_pages('dilation morphology'), [])
        self.assertEqual(fetch.call_count, 1)


if __name__ == '__main__':
    unittest.main()
