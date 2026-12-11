# Deploying Pro Brainy AI on Render

The Blueprint in `render.yaml` creates four paid resources:

| Resource | Name | Plan | Purpose |
| --- | --- | --- | --- |
| Web service | `pro-brainy-ai-toolkit` | Starter | The website. Runs `flask --app app release` (migrations and owner account) before each deploy. |
| Background worker | `pro-brainy-ai-worker` | Starter | Processes Word documents from the queue. |
| Key Value (Redis) | `pro-brainy-ai-queue` | Starter | Document queue and shared state. |
| PostgreSQL | `pro-brainy-ai-db` | Basic 256 MB | Accounts, usage limits, payments. |

At December 2026 list prices this is about $30 a month ($7 + $7 + $10 + $6). Check current prices on Render before syncing. Upgrade plans later from the dashboard as traffic grows; for example, add worker instances when documents wait in the queue.

## First deployment

1. **Merge to `main`** after the GitHub checks pass.
2. **Sync the Blueprint.** In Render, open **Blueprints**, select this repository and apply `render.yaml`. Review the resources it will create and their cost before confirming.
3. **Fill in the secrets.** Open **Environment Groups → pro-brainy-shared** and set:
   - `GEMINI_API_KEY`: a key from a Google project with **billing enabled**. The paid tier removes the free-tier rate limits, and Google does not use paid-tier prompts to improve its products. The Privacy Policy relies on this.
   - `SENTRY_DSN`: from a new Sentry project (the free Developer plan is enough to start).
   - `PAYNOW_INTEGRATION_ID` and `PAYNOW_INTEGRATION_KEY`: from your Paynow merchant account. Leave them empty until Paynow approves the integration; checkout stays hidden until both are set.
   - `SUPPORT_EMAIL`: the address shown on the Terms and Privacy pages.
   - `OWNER_EMAIL`, `OWNER_USERNAME`, `OWNER_PASSWORD`: your own account with unlimited credits, created on the next deploy. After the deploy succeeds, delete `OWNER_PASSWORD` from the group (the account keeps working) and change the password if it was ever written down or shared.

   The existing web service may still have its own `GEMINI_API_KEY` and `SECRET_KEY` set directly on the service. Service values override the group, so also check **web service → Environment**. Remove the old `DATABASE_URL=sqlite:///database.db` there if it is still present: it would override the Postgres connection.
4. **Deploy** the web service and the worker (**Manual Deploy → Deploy latest commit**) after changing the environment.
5. **Check `/health`.** It should return HTTP 200 with:

   ```json
   {"status": "ok", "gemini": "configured", "database": "ok", "queue": "ok"}
   ```

   `"queue": "in_process"` means `REDIS_URL` is missing, so Word documents would run on the web service instead of the worker.
6. **Try it end to end:** register an account, humanize a pasted paragraph, upload a Word document and download the result, then open **Plans**.

Accounts from the old SQLite deployment are not carried over. That database was reset on every deploy, so there is nothing durable to migrate.

## Paynow

1. Register a merchant account at paynow.co.zw and create an integration. Set its **result URL** to `https://<your-domain>/billing/paynow/result`.
2. While the integration is in **test mode**, set `PAYNOW_AUTH_EMAIL` to the merchant account's email. Test mode only accepts that email. Use Paynow's test mobile numbers to simulate success, delay and failure.
3. Ask Paynow to put the integration live, then remove `PAYNOW_AUTH_EMAIL`.
4. Pro is a prepaid pass. Paynow does not provide card subscriptions, so passes do not renew automatically.

The app grants Pro only after it polls Paynow itself and checks three things: the signed reply, the reference and the full amount. A payment page left open checks every few seconds, and Paynow's result notice triggers an immediate check.

## Credits and pricing

- Pack sizes and prices: `CREDIT_PACKS` in the environment group (`code:price_usd:credits`, comma-separated). Changing them affects future purchases only.
- Free credits for new accounts: `FREE_SIGNUP_CREDITS`.
- Support refunds or goodwill credits: open the web service's **Shell** and run `flask --app app credits add someone@example.com 5000 --note "support ticket 12"`. `flask --app app credits show someone@example.com` prints the balance and recent activity.
- Gemini cost check: Google AI Studio shows spend per day. At `GEMINI_THINKING_LEVEL=minimal`, measured costs per 1,000 words are about $0.009 (Standard), $0.015 (Deep, which charges 2 credits a word) and $0.004 (grammar, 0.5 credits a word), against $0.125–0.167 per 1,000 credits sold.

## Backups

- **Automatic:** Render's paid Postgres plans include automated backups and point-in-time recovery; see the database's **Recovery** tab. Confirm what your plan includes on Render's pricing page.
- **Your own copy:** at least weekly, run

  ```bash
  python scripts/backup_db.py "<External Database URL from Render>" backups
  ```

  It needs the PostgreSQL client tools (`pg_dump`). The dump contains personal data, so keep it encrypted, out of Git (`backups/` is ignored) and delete old copies. To restore into an empty database: `pg_restore --clean --no-owner --dbname "<connection string>" <file.dump>`.
- **Test a restore** into a scratch database every few months. A backup you have never restored is not a backup.

## Monitoring

- **Sentry** emails you about new errors from both the web service and the worker. Reports never include users' text, cookies or account details.
- **Render** alerts on failed deploys and failed health checks. Add a notification email under **Account settings → Notifications**.
- **Logs:** each service's **Logs** tab. Document jobs log one line each when they finish.

## Legal and compliance (not code)

- Have a lawyer review `/terms` and `/privacy` before launch.
- Zimbabwe's Cyber and Data Protection Act: register as a data controller with POTRAZ, as required, before collecting users' data at scale.
- Do not advertise the humanizer as "undetectable" or as a way to pass AI detectors. Google Ads, Meta and app stores ban academic-dishonesty products, and the Terms forbid that use.
