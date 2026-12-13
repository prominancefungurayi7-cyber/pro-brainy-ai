import unittest

from app import app

OLD = 'pro-brainy-ai-toolkit-vgvz.onrender.com'


class SiteRedirectTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_the_old_address_forwards_to_the_same_page_on_the_main_site(self):
        response = self.client.get('/pricing?x=1', base_url=f'https://{OLD}')
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers['Location'], 'https://pro-brainy-ai-toolkit.onrender.com/pricing?x=1')
        response = self.client.post('/login', base_url=f'https://{OLD}')
        self.assertEqual(response.status_code, 308)

    def test_health_stays_on_the_old_address_and_the_main_site_is_untouched(self):
        self.assertEqual(self.client.get('/health', base_url=f'https://{OLD}').status_code, 200)
        response = self.client.get('/login', base_url='https://pro-brainy-ai-toolkit.onrender.com')
        self.assertEqual(response.status_code, 200)


if __name__ == '__main__':
    unittest.main()
