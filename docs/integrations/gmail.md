# Gmail (read-only) and quote follow-up

Gmail uses the same Google connection and OAuth client as the calendar
([google.md](google.md)). On the Connections page you tick the permissions you want:
**Google Calendar** and/or **Gmail**. Already connected? Use **Add Gmail permission**;
SimAI asks Google with `include_granted_scopes=true`, so the calendar permission stays.

Scope: `https://www.googleapis.com/auth/gmail.readonly` only. SimAI **cannot send,
change, label or delete mail**: no such scope is requested, and no tool or code path
writes to Gmail. Follow-up drafts live in SimAI; you copy one and send it yourself.

## Setup (Google Cloud Console, same project as the calendar)

1. **APIs & Services → Library → Gmail API → Enable.**
2. **Google Auth Platform → Data access → Add or remove scopes**: add
   `https://www.googleapis.com/auth/gmail.readonly`. Save.
3. The app stays in **Testing** with your account as a test user. For personal use in
   Testing, Google requires no verification and no CASA assessment (restricted scopes
   need them only for apps in production).
4. SimAI → Connections → **Add Gmail permission** (or tick Gmail when connecting) →
   keep the Gmail box ticked on Google's consent screen.

If the Gmail API is not enabled, the follow-up run ends with "not connected" and the
audit log records `mail.read` with that status.

## What is read

| Step | Gmail call | Fields |
|---|---|---|
| Find sent quotes | `messages.list` with `in:sent newer_than:Nd (subject:"…" OR label:…)` | ids only |
| Headers | `messages.get format=metadata` | From, To, Subject, date, labels, snippet |
| Was it answered? | `threads.get format=metadata` | the same headers of each message |
| After your approval only | `messages.get format=full` of **the selected quotes you sent** | the `text/plain` part |

- **Incoming mail bodies are never read** for follow-up; replies are detected from
  headers and labels.
- The body of your own quote is cut at the first quote header ("On … wrote:", "…
  tarihinde … yazdı:", "Original Message", "From:"); `>` lines are dropped; HTML is never
  parsed; at most 4,000 characters.
- The `mail_search` chat tool returns sender, recipients, subject, date and snippet. It
  is a `sensitive_read` with untrusted output: after it runs, the run is tainted, so
  `sensitive_read` and `external_comm` steps need your approval and memory candidates
  are flagged.

## Quote follow-up (workflow `quote_followup`)

Everything happens on the **Follow-ups** page: set it up (keywords, label, days to wait,
check time), **Check now**, review, edit and send. It runs on weekdays by default; the
rule also appears under Automations.

1. **find**: sent mail whose subject contains a keyword (default `teklif`, `fiyat
   teklifi`, `quote`, `proposal`) **or** carries the label (default `Teklif`), within 30
   days. A quote is unanswered when nobody wrote in its thread afterwards (neither the
   customer nor you), and at least `wait_days` business days (default 3, your time zone)
   have passed. One quote per thread; a quote is proposed once.
2. **review**: a notification links to the Follow-ups page, which lists each quote with
   its recipient, sent date, business days without a reply and Gmail's snippet (the
   snippet is shown to you only, never sent to the model). You choose which to follow up. Until
   then no body is read and nothing is sent to a model. Unanswered reviews expire after
   48 hours and the quotes become eligible again. If you reject the review, those quotes
   are not proposed again. `require_review=false` skips this step; the default is on.
3. **draft**: a tool-less, tainted model run writes JSON drafts. Code refuses a draft
   with any number, link or e-mail address (other than the recipient's) that is not in
   your quote, or one that is too long. A refused draft is replaced by a fixed tr/en
   template that only repeats the subject and the sent date.
4. **save**: drafts appear on the same page without a reload. You can edit the subject
   and text (saved when the field loses focus). **Send in Gmail** opens Gmail's compose
   window with the recipient, subject and text filled in (`view=cm`, the connected
   account chosen with `authuser`); you press Send there, then confirm "Yes, sent". This
   needs no send permission, but the mail starts a new conversation instead of replying
   in the quote's thread. **Copy**, **Open thread** and **Dismiss** are there too. When
   the customer later answers, the next run marks the draft *Answered*.

Retention: closed items (done, dismissed, answered) are deleted after 30 days, open
drafts after 60 days. The audit log keeps counts and statuses only, never subjects or
addresses. See PRIVACY.md.

## Limits

- Automatic replies (out-of-office) count as a reply.
- Only the first recipient of the quote is shown and allowed in the draft.
- Labels with special characters other than space, `-`, `.` and `_` are not supported.
- 7-day refresh tokens in Testing mode apply here too ([google.md](google.md)).

## Endpoint (tests and E2E only)

`SIMAI_GOOGLE_GMAIL_URL` defaults to `https://gmail.googleapis.com/gmail/v1`. E2E points
it at the local fake (`backend/tests/support/google_stub.py`); in production it must be
`https`.
