# Pro Brainy AI

## Local development

Create `.env` from `.env.example`. Set `GEMINI_API_KEY` and a long random `SECRET_KEY`. For local verification email, set `SMTP_EMAIL` to your Gmail address and `SMTP_KEY` to its app password. Whitespace in the app password is stripped when loaded. Keep `EMAIL_PROVIDER=smtp` locally. Install dependencies with `pip install -r requirements.txt`, then run `python app.py`.

## Accounts and tools

Visitors see no tools before login. Registration requires a password of at least 12 characters and a confirmation email. Verification links are single use, expire after 24 hours, and can be resent with a cooldown. Forms use CSRF tokens. Login attempts and verification requests are rate limited. A signed browser token limits registration to three accounts per browser and prevents the same normalized name being reused there. Reused names across browsers are recorded as a review signal. These signals are not proof of identity; people can clear browser data, and legitimate users can share a device or name. The free account limit is 30 tool requests per 24 hours, with a burst limit of five per minute. Set `FREE_TOOL_DAILY_LIMIT` to change the daily limit.

The root URL sends visitors directly to the sign-in page and signed-in users to their dashboard. Only Essay and Composition ask for an education level. The other writing tools preserve the supplied tone or use the stated audience without forcing school-level language.

The humanizer accepts pasted text, `.txt`, `.pdf`, and `.docx` uploads. A `.docx` upload shows progress based on completed body paragraphs and downloads the edited `.docx` when it reaches 100%. The ordinary form submission still works without JavaScript. Body paragraphs, including table cells, are rewritten in document order; styled headings, titles, and short all-bold headings are left unchanged. Paragraph and table structure is preserved. Complex Word fields, hyperlinks, tracked changes, and text outside the main document body are left unchanged to avoid corrupting the file. Inline character formatting within rewritten paragraphs can shift because the AI rewrites whole paragraphs.

## GitHub CI and Render deployment

The GitHub Actions workflow at `.github/workflows/ci.yml` runs tests for pushes and pull requests to `main`. The root `render.yaml` defines a free web service that deploys only after its GitHub checks pass. Live accounts need a persistent database; local SQLite cannot survive Render free service sleep or redeploy. The live service uses Brevo's HTTPS transactional email API because Render free blocks SMTP ports.

1. Create a free Neon Postgres database and copy its connection string, including its TLS settings.
2. Create a Brevo account, create and verify a sender, and generate an API key. A Gmail app password cannot authenticate Brevo's HTTPS API. An authenticated domain you own is recommended for deliverability; Brevo may rewrite a free Gmail sender address.
3. On the **existing** Render web service, open **Environment** and set `DATABASE_URL` to the Neon connection string, `BREVO_API_KEY` to the Brevo API key, `EMAIL_SENDER` to the verified sender address, and `GEMINI_API_KEY` to the Gemini key. Keep all secret values in Render's environment settings and select **Save and deploy**. Editing the local `.env` or syncing an existing Blueprint does not update these secrets. `EMAIL_PROVIDER=brevo`, `PUBLIC_BASE_URL`, and secure cookies are defined in `render.yaml`; Render generates `SECRET_KEY`.
4. Sync the existing Blueprint or deploy the tested commit. After deployment, `/health` must return HTTP 200 with `{"status":"ok","gemini":"configured"}`. HTTP 503 with `{"status":"unavailable","gemini":"missing_api_key"}` means the running service has no Gemini key. CI uses a placeholder key and does not verify the live secret. Register a test account, confirm the emailed link, and log in.

The live configuration refuses to start with local SQLite or missing Brevo settings. Existing accounts in the previous temporary SQLite database are not migrated automatically. Before charging users, add payment processing with server-side webhook verification and account recovery. Device and name checks alone cannot prevent fraud.

This repository previously tracked `.env` and SQLite database files. Removing them from current tracking does not remove secrets or data from earlier Git commits. Rotate any API keys or Flask secret that were committed previously, and review historical database contents before public release.
