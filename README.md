# Pro Brainy AI

## Local development

Create `.env` from `.env.example` and set `GEMINI_API_KEY` to your Google Gemini API key. Set `SECRET_KEY` to a long random value for local use. Install dependencies with `pip install -r requirements-dev.txt`, then run `python app.py`. Without `REDIS_URL`, Word documents are processed on an in-process thread pool, so no Redis or worker is needed locally. Run the tests with `FLASK_TESTING=1 SECRET_KEY=t DATABASE_URL=sqlite:///:memory: GEMINI_API_KEY=x python -m unittest discover -s tests -t .` and `node --test tests/js_humanizer.test.cjs tests/js_ppt.test.cjs`.

## Accounts and tools

Visitors must register and log in before using any AI tool. Forms use CSRF tokens. New accounts require a password of at least 12 characters. Login attempts are throttled by account and request source. Registration uses a signed browser token and request rate limits; the same normalized username cannot be registered twice from one browser token, and a browser token can create at most three accounts. Reused names across browsers are recorded as a review signal without automatically blocking legitimate users. These are abuse signals, not proof of identity: clearing browser data or changing devices can bypass them, and legitimate people can share a device or name. Requests are also limited per account (`TOOL_REQUESTS_PER_MINUTE`, `TOOL_REQUESTS_PER_DAY`) to stop abuse; the check locks the user's database row, so it holds across several web processes.

### Credits

Tools are paid for with prepaid word credits: 1 credit humanizes 1 word in Standard mode. Prices per tool live in `services/credits.py` (Deep humanizing 2 per word, grammar 0.5, summarizer 0.5, detector 0.25, essay and composition 1 per requested word, PowerPoint 200 per slide, resume 800). New accounts get `FREE_SIGNUP_CREDITS` (1,000). Packs are set by `CREDIT_PACKS` (`code:price_usd:credits`); the defaults are $5 = 30,000, $10 = 65,000, $20 = 140,000 and $50 = 400,000 credits.

- Before running a tool, the page shows the word count, the cost and the balance left (`static/js/credits.js`). For uploads, `/credits/estimate` counts the file on the server. Word files are charged only for the paragraphs that will be rewritten, using the same code as the job itself.
- The server recomputes the price, charges before calling the AI, and returns the credits automatically if the request or the document job fails (including a worker that dies mid-job).
- Every change is a row in `credit_transaction`. Balance changes lock the user's row, so concurrent requests cannot overspend (tested with 8 processes on Postgres). `flask --app app credits show EMAIL` prints the balance and the ledger total.
- Accounts with `unlimited` set (the owner) are never charged; their usage is still recorded with a zero amount. Create the owner with `flask --app app users create-owner` (prompts for the password) or from `OWNER_EMAIL`/`OWNER_USERNAME`/`OWNER_PASSWORD` during `flask --app app release`. An existing account is only upgraded if its password matches. Other commands: `users set-unlimited EMAIL [--off]` and `credits add EMAIL AMOUNT --note ...`.

Packs are paid through Paynow with EcoCash, OneMoney or the Paynow card page. Credits are added only after a signed status check with Paynow confirms the full amount, and each payment is credited once; the browser return and Paynow's result notice only trigger that check. Checkout is hidden until `PAYNOW_INTEGRATION_ID` and `PAYNOW_INTEGRATION_KEY` are set. Registration requires accepting the Terms of Service (`/terms`) and Privacy Policy (`/privacy`); have both reviewed by a lawyer before launch and set `SUPPORT_EMAIL`.

The root URL sends visitors directly to the sign-in page and signed-in users to their dashboard. Only Essay and Composition ask for an education level. The other writing tools preserve the supplied tone or use the stated audience without forcing school-level language.

The humanizer accepts pasted text, `.txt`, `.pdf`, and `.docx` uploads. A `.docx` upload shows progress and downloads the edited `.docx` when it reaches 100%, with a summary such as "Rewrote 33 of 101 paragraphs". The ordinary form submission still works without JavaScript. Body sentences, including those in table cells, are rewritten in document order. Headings, titles, short all-bold headings and fragments (labels, captions, lists and table cells under about six words) are left as written. In a "bold label + text" paragraph, the label and its formatting stay exactly as they are and only the text after it is rewritten. Paragraphs with images, formatting inside a sentence, Word fields, hyperlinks, manual line breaks, or tracked changes stay unchanged to protect layout. A paragraph whose rewrite would change a number, link or email, or drop content, keeps its original text. Thorough mode makes two independent rewrites and keeps the better one.

The grammar fixer uses the same engine in proofreading mode. It fixes errors and sentences that do not make sense with the smallest change, and each correction is checked: numbers, names and links must be unchanged, most of the writer's wording must stay, and it may not add stock transitions, AI-typical vocabulary or em dashes. A correction that fails these checks is retried once and otherwise the original is kept. Uploads always produce a corrected document: `.docx` keeps its formatting and is streamed back as `name_corrected.docx`, `.txt` comes back as `.txt`, and `.pdf` text comes back as `.docx`.

The presentation tool creates a downloadable `.pptx` with 3–12 slides. Users choose straightforward, medium, or fully explanatory detail. Content slides include presenter notes. A bounded Wikimedia Commons search checks for relevant licensed diagrams; images include creator, source, and license credits in notes. If a suitable image is unavailable, an editable visual is used instead. The earlier text-outline endpoint remains available for compatibility.

## Architecture

- **Web service** (Gunicorn, `gunicorn.conf.py`): pages, text tools and short requests.
- **Worker service** (`python worker.py`): Word documents for the humanizer and grammar fixer. The web request only validates and queues the upload (HTTP 202); the browser polls `/jobs/<id>` and downloads `/jobs/<id>/download`. Each user may have `DOCUMENT_JOBS_PER_USER` documents in progress; results are kept for one hour. A failed job refunds the tool use.
- **Redis** (`REDIS_URL`): the RQ document queue, job progress and model cooldowns shared by all processes.
- **PostgreSQL** (`DATABASE_URL`): accounts, usage limits, payments and subscriptions. The schema is managed by migrations in `migrations/` (`flask --app app db upgrade`, or `flask --app app release`, which also creates the owner account); after changing a model, run `flask --app app db migrate -m "..."` and commit the new file.
- **Gemini**: models are tried in the order of `GEMINI_MODELS` (default `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`, which shuts down on 7 May 2027). `GEMINI_THINKING_LEVEL=minimal` keeps reasoning tokens, which are billed as output, out of the cost: measured on a 736-word document at about $0.009 per 1,000 words humanized in Standard mode, $0.015 in Deep mode and $0.004 for grammar fixes (with `low` thinking Standard cost $0.037). Standard mode makes one rewrite per chunk; Deep mode makes two and keeps the better one. Both run one targeted revision when the style checker (`services/writing_style.py`) still finds machine-writing patterns: overused words, stock openers, em dashes, even sentence rhythm, or text chopped into short statements.
- **Sentry** (`SENTRY_DSN`): error reports, configured to exclude request bodies, local variables, cookies and user details. `/health` checks Gemini configuration, the database and Redis.

## GitHub CI and Render deployment

GitHub Actions (`.github/workflows/ci.yml`) runs the Python and JavaScript tests on every push and pull request. Render deploys `main` only after the checks pass, using the Blueprint in `render.yaml`: web service, worker, Key Value (Redis) and PostgreSQL, all on paid plans. Step-by-step instructions, including backups, are in `docs/deployment_guide.md`.

This repository previously tracked `.env` and SQLite database files. Removing them from current tracking does not remove secrets or data from earlier Git commits. Rotate any API keys or Flask secret that were committed previously, and review historical database contents before public release.
