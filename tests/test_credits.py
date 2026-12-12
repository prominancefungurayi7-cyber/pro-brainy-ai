"""Word credits: quotes, charges, refunds, unlimited accounts, estimates, admin commands."""

import json
import unittest
from io import BytesIO
from unittest.mock import patch

from docx import Document

from app import app
from commands import ensure_owner
from models.credit import CreditTransaction
from models.user import User, db
from services import credits, document_jobs
from services.resume_service import clean_resume
from services.humanizer_service import DocumentHumanizationError, HumanizedText
from tests.helpers import csrf_token, register_client, run_docx_job

EMAIL = 'test@example.com'


def word_file(*paragraphs, heading=None):
    document = Document()
    if heading:
        document.add_heading(heading, level=1)
    for text in paragraphs:
        document.add_paragraph(text)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def echo(prompt, **_kwargs):
    items = json.loads(prompt.split('\n')[-1])
    return json.dumps([{'id': item['id'], 'text': item['text'].replace('report', 'paper')} for item in items])


SAMPLE_RESUME = clean_resume({'full_name': 'A', 'headline': 'B'})

class QuoteTests(unittest.TestCase):
    def test_words_are_runs_of_non_space_characters(self):
        self.assertEqual(credits.count_words('  Hello,   world!\n\nNew   line\tend. '), 5)
        self.assertEqual(credits.count_words(''), 0)
        self.assertEqual(credits.count_words(None), 0)

    def test_prices_round_up_and_never_charge_nothing_for_real_input(self):
        self.assertEqual(credits.quote_words('humanizer', 736), 736)
        self.assertEqual(credits.quote_words('humanizer_deep', 736), 1472)
        self.assertEqual(credits.quote_words('grammar', 7), 4)          # 3.5 -> 4
        self.assertEqual(credits.quote_words('detector', 1), 1)         # 0.25 -> 1
        self.assertEqual(credits.quote_words('detector', 9), 3)         # 2.25 -> 3
        self.assertEqual(credits.quote_words('humanizer', 0), 0)
        self.assertEqual(credits.quote_slides('ppt_download', 5), 1000)
        self.assertEqual(credits.quote_flat('resume'), 800)

    def test_a_starter_pack_covers_a_realistic_month(self):
        # 30,000 credits: e.g. ten 2,000-word essays in Standard mode plus
        # 10,000 words of grammar checks.
        used = 10 * credits.quote_words('humanizer', 2000) + credits.quote_words('grammar', 10000)
        self.assertEqual(used, 25000)
        self.assertLessEqual(used, 30000)


class CreditFlowTests(unittest.TestCase):
    def setUp(self):
        self.previous = app.config['FREE_SIGNUP_CREDITS']
        app.config['FREE_SIGNUP_CREDITS'] = 1000
        self.client = app.test_client()
        with app.app_context():
            db.create_all()
        document_jobs.reset_local_state()
        register_client(self.client)

    def tearDown(self):
        app.config['FREE_SIGNUP_CREDITS'] = self.previous
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def user(self):
        return User.query.filter_by(email=EMAIL).one()

    def balance(self):
        with app.app_context():
            user = self.user()
            self.assertEqual(credits.ledger_balance(user.id), user.credits, 'ledger and balance disagree')
            return user.credits

    def set_balance(self, amount):
        with app.app_context():
            user = self.user()
            credits.grant(user.id, amount - user.credits, 'adjust', note='test')

    def make_unlimited(self):
        with app.app_context():
            self.user().unlimited = True
            db.session.commit()

    def post(self, path, **fields):
        return self.client.post(path, data={'_csrf_token': csrf_token(self.client), **fields},
                                content_type='multipart/form-data')

    def test_new_accounts_get_the_signup_credits_once(self):
        self.assertEqual(self.balance(), 1000)
        with app.app_context():
            credits.grant_signup_bonus(self.user().id)
            self.assertEqual(CreditTransaction.query.filter_by(kind='signup_bonus').count(), 1)
        self.assertEqual(self.balance(), 1000)

    @patch('routes.humanizer_routes.humanize_text', return_value=HumanizedText('Rewritten text.'))
    def test_humanizing_text_charges_one_credit_per_word(self, _humanize):
        text = 'one two three four five six seven eight nine ten'
        page = self.post('/humanizer', text=text)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.balance(), 990)
        self.assertIn(b'Used 10 credits. Balance: 990 credits.', page.data)
        with app.app_context():
            use = CreditTransaction.query.filter_by(kind='use').one()
            self.assertEqual((use.tool, use.words, use.delta, use.balance_after), ('humanizer', 10, -10, 990))

    @patch('routes.humanizer_routes.humanize_text', return_value=HumanizedText('Rewritten text.'))
    def test_deep_mode_costs_two_credits_per_word(self, _humanize):
        self.post('/humanizer', text='one two three four five', quality='thorough')
        self.assertEqual(self.balance(), 990)

    @patch('routes.humanizer_routes.humanize_text')
    def test_too_few_credits_blocks_before_the_ai_runs(self, humanize):
        self.set_balance(5)
        page = self.post('/humanizer', text='one two three four five six')
        self.assertEqual(page.status_code, 402)
        self.assertIn(b'This needs 6 credits and you have 5', page.data)
        humanize.assert_not_called()
        self.assertEqual(self.balance(), 5)

    @patch('routes.humanizer_routes.humanize_text', side_effect=DocumentHumanizationError('AI is busy.'))
    def test_failed_requests_return_their_credits(self, _humanize):
        page = self.post('/humanizer', text='one two three four five six')
        self.assertEqual(page.status_code, 422)
        self.assertEqual(self.balance(), 1000)
        with app.app_context():
            self.assertEqual(CreditTransaction.query.filter_by(kind='refund').one().delta, 6)

    @patch('routes.humanizer_routes.humanize_text', return_value=HumanizedText('Rewritten text.'))
    def test_unlimited_accounts_are_never_charged_but_usage_is_recorded(self, _humanize):
        self.set_balance(0)
        self.make_unlimited()
        page = self.post('/humanizer', text='word ' * 3000)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Unlimited account: this used 3,000 credits, not charged.', page.data)
        self.assertIn(b'Unlimited credits', page.data)
        self.assertEqual(self.balance(), 0)
        with app.app_context():
            use = CreditTransaction.query.filter_by(kind='use').one()
            self.assertEqual((use.delta, use.words), (0, 3000))

    @patch('routes.humanizer_routes.humanize_text', return_value=HumanizedText('x'))
    def test_unlimited_accounts_have_no_daily_request_cap(self, _humanize):
        self.make_unlimited()
        previous = app.config['TOOL_REQUESTS_PER_DAY']
        app.config['TOOL_REQUESTS_PER_DAY'] = 1
        try:
            codes = [self.post('/humanizer', text='a few words here').status_code for _ in range(3)]
        finally:
            app.config['TOOL_REQUESTS_PER_DAY'] = previous
        self.assertEqual(codes, [200, 200, 200])

    @patch('routes.grammar_routes.fix_grammar', return_value=HumanizedText('Fixed.'))
    def test_grammar_costs_half_a_credit_per_word(self, _fix):
        self.post('/grammar', text='one two three four five six seven')
        self.assertEqual(self.balance(), 996)

    @patch('routes.detector_routes.detect_ai', return_value={'score': 10})
    @patch('routes.summarizer_routes.summarize_text', return_value='Short.')
    def test_detector_and_summarizer_charge_by_input_words(self, _summary, _detect):
        self.post('/detector', text='w ' * 100)
        self.assertEqual(self.balance(), 975)
        self.post('/summarizer', text='w ' * 100)
        self.assertEqual(self.balance(), 925)

    @patch('routes.essay_routes.generate_essay', return_value='word ' * 150)
    @patch('routes.resume_routes.compose_resume', return_value=SAMPLE_RESUME)
    def test_writers_charge_for_requested_words_and_resume_is_flat(self, _resume, _essay):
        self.post('/essay', topic='Rain', word_count='150')
        self.assertEqual(self.balance(), 850)
        self.post('/resume', full_name='A', target_title='B', experience='C')
        self.assertEqual(self.balance(), 50)
        page = self.post('/essay', topic='Rain', word_count='100')
        self.assertEqual(page.status_code, 402)
        self.assertEqual(self.balance(), 50)

    def test_humanizer_returns_credits_for_sections_kept_as_written(self):
        text = ' '.join(['word'] * 100)
        kept = HumanizedText('rewritten text', unchanged_sections=1, total_sections=2,
                             unchanged_words=50)
        with patch('routes.humanizer_routes.humanize_text', return_value=kept):
            page = self.post('/humanizer', text=text)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.balance(), 950)       # charged 100, 50 returned
        self.assertIn(b'50 credits for those sections were returned', page.data)
        with app.app_context():
            refunds = CreditTransaction.query.filter_by(kind='refund').all()
            self.assertEqual([(r.delta, r.reference[:5]) for r in refunds], [(50, 'part:')])
            # A later failure refund for the same charge cannot over-refund.
            charge = CreditTransaction.query.filter_by(kind='use').one()
            self.assertTrue(credits.refund(charge.id, 'test'))
        self.assertEqual(self.balance(), 1000)

    def test_word_file_paragraphs_kept_as_written_are_not_charged(self):
        first = 'A body paragraph of the report with enough words to rewrite.'
        second = 'Second body paragraph lists 12 items, also long enough here.'
        content = word_file(first, second)

        def fake(prompt, **_kwargs):
            items = json.loads(prompt.split('\n')[-1])
            # The second paragraph's number is changed, so its rewrite is rejected.
            return json.dumps([{'id': item['id'], 'text': item['text'].replace('report', 'paper')
                                .replace('12', '13')} for item in items])

        with patch('services.humanizer_service.generate_response', side_effect=fake):
            _response, job, data = run_docx_job(self.client, '/humanizer', {}, 'report.docx', content)
        self.assertEqual(job['state'], 'done')
        kept_words = len(second.split())
        billed = len(first.split()) + kept_words
        self.assertEqual(job['returned_credits'], kept_words)
        self.assertEqual(self.balance(), 1000 - billed + kept_words)

    @patch('routes.essay_routes.generate_essay', return_value='word ' * 60)
    def test_a_short_essay_returns_the_credits_for_the_missing_words(self, _essay):
        page = self.post('/essay', topic='Rain', word_count='100')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.balance(), 940)       # charged 100, 40 returned
        self.assertIn(b'40 credits were returned', page.data)
        self.assertIn(b'60 words', page.data)

    @patch('services.humanizer_service.generate_response', side_effect=echo)
    def test_word_files_charge_only_the_paragraphs_that_are_rewritten(self, _ai):
        content = word_file('A body paragraph of the report with enough words to rewrite.',
                            'Second body paragraph in the report, also long enough here.',
                            'Short label', heading='Report heading')
        estimate = self.client.post('/credits/estimate', data={
            '_csrf_token': csrf_token(self.client), 'tool': 'humanizer',
            'file': (BytesIO(content), 'report.docx'),
        }, content_type='multipart/form-data').get_json()
        self.assertEqual(estimate['words'], 25)        # every word in the file
        self.assertEqual(estimate['billed_words'], 21)  # heading and short label are free
        self.assertEqual((estimate['credits'], estimate['balance'], estimate['enough']), (21, 1000, True))
        self.assertEqual(self.balance(), 1000, 'estimates are free')
        response, job, data = run_docx_job(self.client, '/humanizer', {}, 'report.docx', content)
        self.assertEqual(response.status_code, 202)
        self.assertEqual((job['state'], job['credits']), ('done', 21))
        self.assertIsNotNone(data)
        self.assertEqual(self.balance(), 979)

    @patch('services.humanizer_service.generate_response', side_effect=echo)
    def test_deep_word_file_estimate_matches_the_charge(self, _ai):
        content = word_file('A body paragraph of the report with enough words to rewrite.')
        estimate = self.client.post('/credits/estimate', data={
            '_csrf_token': csrf_token(self.client), 'tool': 'humanizer', 'quality': 'thorough',
            'file': (BytesIO(content), 'report.docx'),
        }, content_type='multipart/form-data').get_json()
        run_docx_job(self.client, '/humanizer', {'quality': 'thorough'}, 'report.docx', content)
        self.assertEqual(1000 - self.balance(), estimate['credits'])
        self.assertEqual(estimate['credits'], 22)

    @patch('services.humanizer_service.generate_response', side_effect=RuntimeError('model down'))
    def test_a_failed_word_job_returns_its_credits(self, _ai):
        content = word_file('A body paragraph of the report with enough words to rewrite.')
        _response, job, data = run_docx_job(self.client, '/humanizer', {}, 'report.docx', content)
        self.assertEqual(job['state'], 'failed')
        self.assertTrue(job['refunded'])
        self.assertIn('Your credits have been returned', job['error'])
        self.assertIsNone(data)
        self.assertEqual(self.balance(), 1000)

    def test_word_file_with_too_few_credits_is_refused_before_queueing(self):
        self.set_balance(3)
        content = word_file('A body paragraph of the report with enough words to rewrite.')
        response, body, _ = run_docx_job(self.client, '/humanizer', {}, 'report.docx', content)
        self.assertEqual(response.status_code, 402)
        self.assertIn('This needs 11 credits and you have 3', body['error'])
        self.assertEqual(self.balance(), 3)

    def test_stalled_job_is_refunded_once(self):
        content = word_file('A body paragraph of the report with enough words to rewrite.')
        with patch('services.document_jobs.run_document_job'):
            response, _job, _ = run_docx_job(self.client, '/humanizer', {}, 'report.docx', content)
        self.assertEqual(self.balance(), 989)
        job_id = response.get_json()['id']
        with app.app_context():
            store = document_jobs._store()
            record = store.get(job_id)
            record['updated_at'] -= document_jobs.STALE_AFTER_SECONDS + 1
            store.save(record)
        for _ in range(2):
            job = self.client.get(f'/jobs/{job_id}').get_json()
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(self.balance(), 1000)

    def test_estimates_for_text_and_pdf_style_uploads(self):
        estimate = self.client.post('/credits/estimate', data={
            '_csrf_token': csrf_token(self.client), 'tool': 'grammar',
            'file': (BytesIO(b'one two three four five'), 'notes.txt'),
        }, content_type='multipart/form-data').get_json()
        self.assertEqual((estimate['words'], estimate['credits']), (5, 3))
        bad = self.client.post('/credits/estimate', data={
            '_csrf_token': csrf_token(self.client), 'tool': 'humanizer',
            'file': (BytesIO(b'not a zip'), 'x.docx'),
        }, content_type='multipart/form-data')
        self.assertEqual(bad.status_code, 422)

    def test_estimate_requires_login_and_a_form_token(self):
        anonymous = app.test_client()
        self.assertEqual(anonymous.post('/credits/estimate').status_code, 400)
        response = self.client.post('/credits/estimate', data={'tool': 'humanizer'})
        self.assertEqual(response.status_code, 400)

    def test_tool_pages_carry_the_rates_and_balance_for_the_live_estimate(self):
        page = self.client.get('/humanizer').data.decode()
        self.assertIn('data-credit-tool="humanizer"', page)
        self.assertIn('data-cost-estimate', page)
        data = page.split('<script id="credit-data" type="application/json">')[1].split('</script>')[0]
        payload = json.loads(data)
        self.assertEqual(payload['balance'], 1000)
        self.assertEqual(payload['rates']['words']['humanizer_deep'], 2.0)


class OwnerCommandTests(unittest.TestCase):
    def setUp(self):
        with app.app_context():
            db.create_all()

    def tearDown(self):
        with app.app_context():
            db.session.remove()
            db.drop_all()

    def test_ensure_owner_creates_an_unlimited_account_that_can_log_in(self):
        with app.app_context():
            self.assertEqual(ensure_owner('Owner@Example.com', 'Owner', 'a-long-owner-password'), 'created')
            owner = User.query.filter_by(email='owner@example.com').one()
            self.assertTrue(owner.unlimited)
            self.assertEqual(ensure_owner('owner@example.com', 'Owner', 'a-long-owner-password'), 'unchanged')
        client = app.test_client()
        client.get('/login')
        response = client.post('/login', data={'_csrf_token': csrf_token(client),
                                               'email': 'owner@example.com',
                                               'password': 'a-long-owner-password'})
        self.assertEqual(response.status_code, 302)
        self.assertIn(b'Unlimited credits', client.get('/dashboard').data)

    def test_an_account_registered_by_someone_else_is_not_upgraded(self):
        client = app.test_client()
        register_client(client, email='owner@example.com')
        import click
        with app.app_context():
            with self.assertRaises(click.ClickException):
                ensure_owner('owner@example.com', 'Owner', 'a-long-owner-password')
            self.assertFalse(User.query.filter_by(email='owner@example.com').one().unlimited)

    def test_owner_who_signed_up_first_is_upgraded_and_keeps_the_account(self):
        client = app.test_client()
        register_client(client, email='owner@example.com')  # password securepass123
        with app.app_context():
            user_id = User.query.filter_by(email='owner@example.com').one().id
            # A stray space pasted into the hosting settings does not matter.
            self.assertEqual(ensure_owner('owner@example.com', 'Owner', ' securepass123 '), 'upgraded')
            owner = User.query.filter_by(email='owner@example.com').one()
            self.assertTrue(owner.unlimited)
            self.assertEqual(owner.id, user_id)
        self.assertIn(b'Unlimited credits', client.get('/dashboard').data)

    def test_admin_can_claim_an_existing_account_without_its_password(self):
        import logging
        from unittest.mock import patch as env_patch
        from commands import ensure_owner_quietly, owner_configured

        client = app.test_client()
        register_client(client, email='owner@example.com')
        env = {'OWNER_EMAIL': 'Owner@Example.com', 'OWNER_CLAIM_EXISTING': 'true', 'OWNER_PASSWORD': ''}
        with env_patch.dict('os.environ', env), app.app_context():
            self.assertTrue(owner_configured())
            with self.assertLogs(logging.getLogger('owner-test'), 'WARNING') as logs:
                ensure_owner_quietly(logging.getLogger('owner-test'))
            self.assertIn('upgraded', logs.output[0])
            self.assertTrue(User.query.filter_by(email='owner@example.com').one().unlimited)
        with env_patch.dict('os.environ', {'OWNER_EMAIL': 'x@example.com', 'OWNER_PASSWORD': '',
                                           'OWNER_CLAIM_EXISTING': ''}):
            self.assertFalse(owner_configured())

    OWNER_ENV = {'OWNER_EMAIL': 'Owner@Example.com', 'OWNER_USERNAME': 'Owner',
                 'OWNER_PASSWORD': 'Owner-Pass?!?!....', 'OWNER_CLAIM_EXISTING': ''}

    def owner_post(self, client, email, password):
        client.get('/login')
        return client.post('/login', data={'_csrf_token': csrf_token(client),
                                           'email': email, 'password': password})

    def test_owner_details_from_settings_log_in_even_after_the_database_was_emptied(self):
        from unittest.mock import patch as env_patch
        client = app.test_client()
        with env_patch.dict('os.environ', self.OWNER_ENV):
            response = self.owner_post(client, 'owner@example.com', 'Owner-Pass?!?!....')
        self.assertEqual(response.status_code, 302)
        self.assertIn(b'Unlimited credits', client.get('/dashboard').data)
        with app.app_context():
            owner = User.query.filter_by(email='owner@example.com').one()
            self.assertTrue(owner.unlimited)
            self.assertEqual(owner.username, 'Owner')

    def test_owner_details_repair_an_account_signed_up_with_another_password(self):
        from unittest.mock import patch as env_patch
        client = app.test_client()
        register_client(client, username='Owner', email='owner@example.com')
        client.post('/logout', data={'_csrf_token': csrf_token(client)})
        client = app.test_client()
        with env_patch.dict('os.environ', self.OWNER_ENV):
            response = self.owner_post(client, 'OWNER@example.com', 'Owner-Pass?!?!....')
        self.assertEqual(response.status_code, 302)
        with app.app_context():
            self.assertEqual(User.query.filter_by(email='owner@example.com').count(), 1)
            self.assertTrue(User.query.filter_by(email='owner@example.com').one().unlimited)
        self.assertIn(b'Unlimited credits', client.get('/dashboard').data)

    def test_wrong_owner_password_or_missing_settings_do_not_log_in(self):
        from unittest.mock import patch as env_patch
        client = app.test_client()
        with env_patch.dict('os.environ', self.OWNER_ENV):
            self.owner_post(client, 'owner@example.com', 'Owner-Pass?!?!...')
            self.owner_post(client, 'someone@example.com', 'Owner-Pass?!?!....')
        with env_patch.dict('os.environ', {**self.OWNER_ENV, 'OWNER_PASSWORD': ''}):
            self.owner_post(client, 'owner@example.com', '')
        self.assertNotIn(b'Unlimited credits', client.get('/dashboard').data)
        with app.app_context():
            self.assertEqual(User.query.count(), 0)

    def test_cli_commands(self):
        runner = app.test_cli_runner()
        result = runner.invoke(args=['users', 'ensure-owner'], env={'OWNER_EMAIL': '', 'OWNER_PASSWORD': ''})
        self.assertIn('skipping', result.output)
        result = runner.invoke(args=['users', 'ensure-owner'], env={
            'OWNER_EMAIL': 'boss@example.com', 'OWNER_USERNAME': 'Boss',
            'OWNER_PASSWORD': 'a-long-owner-password'})
        self.assertIn('Owner account created', result.output)
        client = app.test_client()
        register_client(client, email='member@example.com')
        result = runner.invoke(args=['credits', 'add', 'member@example.com', '500', '--note', 'support'])
        self.assertIn('credits', result.output)
        result = runner.invoke(args=['users', 'set-unlimited', 'member@example.com'])
        self.assertIn('unlimited=True', result.output)
        result = runner.invoke(args=['credits', 'show', 'member@example.com'])
        self.assertIn('unlimited', result.output)
        self.assertIn('adjust', result.output)


if __name__ == '__main__':
    unittest.main()
