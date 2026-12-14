# Google Calendar (read-only)

Gmail (read-only, quote follow-up) shares this connection and client: see
[gmail.md](gmail.md).

SimAI reads your Google Calendar with **your own** OAuth client. Nothing goes through a
central SimAI service. Scopes: `openid`,
`https://www.googleapis.com/auth/userinfo.email` and
`https://www.googleapis.com/auth/calendar.readonly`. SimAI never writes to your calendar.

## What is read and kept

- Only today's events from the primary calendar, and only these fields: id, status,
  title, location, start and end (`fields=items(id,status,summary,location,start,end)`).
  **Descriptions, attendees and attachments are not requested.**
- Tokens are stored encrypted in the vault (AES-256-GCM, kind `oauth.google`) and never
  reach the browser or the logs.
- The audit log records counts and statuses, never event titles or the account e-mail.
- A daily briefing keeps its calendar snapshot for 30 days (`workflow_runs`), then it is
  deleted together with the briefing run's transcript. See PRIVACY.md.

## 1. Create the OAuth client (Google Cloud Console)

1. https://console.cloud.google.com → project picker → **New project** (e.g. `simai-dev`).
2. **APIs & Services → Library → Google Calendar API → Enable**.
3. **Google Auth Platform → Branding / Audience**:
   - user type **External**, publishing status **Testing**;
   - **Test users**: add the Google account you will connect.
4. **Data access → Add or remove scopes**: add the three scopes above. Save.
5. **Clients → Create client → Web application**. Authorised redirect URI, exactly:
   `<SIMAI_PUBLIC_URL>/api/integrations/google/callback`
   (local dev: `http://localhost:8080/api/integrations/google/callback`).
6. Copy the client ID and secret into `.env` (mode 600, gitignored):

   ```
   SIMAI_GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   SIMAI_GOOGLE_CLIENT_SECRET=...
   ```

   Do not keep the downloaded `client_secret_*.json`; delete it.
7. Restart the stack (`docker compose ... up -d`). The **Connections** page now shows
   **Connect with Google**.

## 2. Connect

Connections → **Connect with Google** → pick the test account. Google shows *"Google
hasn't verified this app"* for apps in Testing: choose **Advanced → Go to <project>**.
Tick the permissions you want in SimAI first (Calendar, Gmail), then keep those boxes
ticked on Google's consent screen. SimAI checks the granted scopes: if none of the
requested permissions was granted it revokes the grant and shows an error; a partial
grant is kept and the Connections page shows what was granted.

## Limits you should know

- **7-day refresh tokens in Testing mode.** Google expires refresh tokens of apps in
  Testing after 7 days. SimAI then marks the connection *needs reconnecting* and sends a
  high-priority notification; reconnect on the Connections page. Moving the app to
  *In production* removes the limit but needs Google's verification for sensitive scopes
  (`calendar.readonly`); for personal use most people stay in Testing.
- **Unverified-app warning** (above) is expected for your own client.
- Revoking access at https://myaccount.google.com/connections is detected on the next
  refresh or health check (every `SIMAI_INTEGRATION_HEALTH_HOURS`, default 6).
- **Disconnect** in SimAI revokes the token at Google (best effort), then deletes the
  token and the connection record.

## Endpoints (tests and E2E only)

`SIMAI_GOOGLE_AUTH_URL`, `SIMAI_GOOGLE_TOKEN_URL`, `SIMAI_GOOGLE_REVOKE_URL`,
`SIMAI_GOOGLE_USERINFO_URL`, `SIMAI_GOOGLE_CALENDAR_URL`, `SIMAI_GOOGLE_GMAIL_URL`
default to Google's real
endpoints. E2E points them at a local fake (`backend/tests/support/google_stub.py`). In
production every one of them must be `https`.
