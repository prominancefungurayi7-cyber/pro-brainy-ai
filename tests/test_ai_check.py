import unittest
from unittest.mock import patch

from app import app
from models.user import User, db
from tests.helpers import register_client


class AiCheckPageTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        register_client(self.client)

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def make_owner(self):
        with app.app_context():
            User.query.one().unlimited = True
            db.session.commit()

    def test_hidden_from_normal_accounts(self):
        self.assertEqual(self.client.get('/owner/ai-check').status_code, 404)
        self.assertNotIn('/owner/ai-check', self.client.get('/dashboard').get_data(as_text=True))

    def test_owner_sees_it_in_the_sidebar(self):
        self.make_owner()
        self.assertIn('href="/owner/ai-check"', self.client.get('/dashboard').get_data(as_text=True))

    @patch('services.gemini_service.is_gemini_configured', return_value=True)
    @patch('services.gemini_service._generate_with_model')
    def test_owner_sees_each_model_and_the_reason_for_a_failure(self, generate, _configured):
        self.make_owner()
        key = app.config.get('GEMINI_API_KEY') or 'none'
        generate.side_effect = RuntimeError(f'400 INVALID_ARGUMENT thinking level not supported {key}')
        page = self.client.get('/owner/ai-check').get_data(as_text=True)
        self.assertIn('INVALID_ARGUMENT thinking level not supported', page)
        self.assertIn('Failed', page)
        if key != 'none':
            self.assertNotIn(key, page)


if __name__ == '__main__':
    unittest.main()
