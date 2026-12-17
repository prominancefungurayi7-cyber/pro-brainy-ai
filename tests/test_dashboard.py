import unittest
from datetime import datetime, timedelta, timezone

from app import app
from models.credit import CreditTransaction
from models.user import User, db
from routes.dashboard_routes import time_ago
from services import credits
from tests.helpers import register_client


class DashboardTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, GEMINI_API_KEY='test-key')
        self.client = app.test_client()
        with app.app_context():
            db.drop_all()
            db.create_all()
        register_client(self.client, username='Tendai')
        with app.app_context():
            self.user_id = User.query.one().id

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def test_summary_counts_completed_runs_this_month_only(self):
        with app.app_context():
            credits.charge(self.user_id, 'humanizer', 1200, words=1200)
            credits.charge(self.user_id, 'grammar', 300, words=600)
            failed = credits.charge(self.user_id, 'essay', 500, words=500)
            credits.refund(failed, 'failed')
            old = credits.charge(self.user_id, 'humanizer', 100, words=100)
            entry = db.session.get(CreditTransaction, old)
            entry.created_at = datetime.now(timezone.utc) - timedelta(days=40)
            db.session.commit()
            summary = credits.usage_summary(self.user_id)
        self.assertEqual(summary['runs'], 2)
        self.assertEqual(summary['words'], 1800)
        self.assertEqual(summary['credits'], 1500)
        self.assertIn(summary['favourite'], ('AI Humanizer', 'Grammar Fixer'))
        self.assertEqual([item['tool'] for item in summary['recent']],
                         ['AI Humanizer (Standard)', 'Grammar Fixer', 'AI Humanizer (Standard)'])

    def test_dashboard_shows_balance_usage_tools_and_quick_humanize(self):
        with app.app_context():
            credits.charge(self.user_id, 'ppt_download', 1000)
        page = self.client.get('/dashboard').get_data(as_text=True)
        self.assertIn('Tendai, what are we writing today?', page)
        self.assertIn('Buy credits', page)
        self.assertIn('Quick humanize', page)
        self.assertIn('action="/humanizer"', page)
        self.assertIn('data-credit-tool="humanizer"', page)
        self.assertIn('PowerPoint file', page)
        self.assertIn('200 credits/slide', page)
        self.assertIn('Rewrite and check', page)
        self.assertIn('Tip of the day', page)

    def test_ai_checker_is_public_and_first_in_tool_lists(self):
        page = self.client.get('/dashboard').get_data(as_text=True)
        checker_position = page.find('href="/detector"')
        humanizer_position = page.find('href="/humanizer"')
        self.assertGreaterEqual(checker_position, 0)
        self.assertGreaterEqual(humanizer_position, 0)
        self.assertLess(checker_position, humanizer_position)
        self.assertIn('AI Checker', page)

    def test_owner_sees_unlimited_balance(self):
        with app.app_context():
            user = db.session.get(User, self.user_id)
            user.unlimited = True
            db.session.commit()
        page = self.client.get('/dashboard').get_data(as_text=True)
        self.assertIn('Unlimited', page)
        self.assertIn('never charged', page)

    def test_time_ago(self):
        now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        self.assertEqual(time_ago(now - timedelta(seconds=20), now), 'just now')
        self.assertEqual(time_ago(now - timedelta(minutes=1), now), '1 minute ago')
        self.assertEqual(time_ago(now - timedelta(hours=5), now), '5 hours ago')
        self.assertEqual(time_ago(now - timedelta(days=2), now), '2 days ago')


if __name__ == '__main__':
    unittest.main()
