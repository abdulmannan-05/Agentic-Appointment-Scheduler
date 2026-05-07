# Agentic Appointment Scheduler

> I previously built this exact workflow in Make.com. This is me rebuilding it from scratch in Python — to own every decision, understand every failure, and go deeper than a no-code canvas allows.

---

## Why this exists

My Make.com version works. It handles Slack → AI → Google Calendar → Gmail in a fully automated pipeline. But Make.com abstracts everything: retries, threading, prompt logic, error states — you configure them, you don't *write* them.

So I rebuilt it in Python to answer one question: **do I actually understand what's happening, or am I just clicking boxes?**

This repo is the answer.

---

## What it does

A person messages a Slack channel requesting a meeting. The bot:

1. Reads live availability rules from a Google Sheet (the "grounding database")
2. Sends the message + rules to Gemini 2.5 Flash with a structured system prompt
3. AI returns a `success` or `conflict` JSON response with extracted details or suggested alternatives
4. Posts a Slack Block Kit message with **Confirm** / **Cancel** buttons (human-in-the-loop)
5. On confirm: creates a Google Calendar event and sends HTML confirmation emails to both host and guest

No forms. No scheduling links. Just plain English in Slack.

---

## What I actually had to solve (that Make.com hid from me)

**Slack's 3-second timeout**
Slack drops any webhook that doesn't respond in 3 seconds. Gemini inference + Calendar API + SMTP easily takes 8–12 seconds. Make.com handles this invisibly. In Python, I had to dispatch every handler into a daemon thread, return `{"ok": true}` immediately, then post results back asynchronously via `client.chat_postMessage`.

**Slack's double-read problem**
FastAPI's `request.body()` is a coroutine — if Slack Bolt reads it internally after FastAPI already consumed it, you get an empty body. I had to read raw bytes once, pass them directly to a `BoltRequest` object, and bypass `SlackRequestHandler` entirely.

**Email address extraction from Slack markup**
Slack wraps emails as `<mailto:x@y.com|x@y.com>` in message payloads. Gemini sees the raw string and sometimes drops the email. I added a regex pre-processor that strips Slack's link markup before the AI sees the text, and a fallback extractor that rescues the email if the model omits it from the JSON response.

**Gemini 503s under load**
The Gemini API occasionally returns 503s during high traffic. I wrapped inference in a 3-attempt retry loop with 4-second back-off, so a transient failure doesn't surface as an error to the user.

**Service account scope separation**
`gspread` and `google-api-python-client` both use the same `credentials.json` but need different OAuth scopes. I had to initialize them separately rather than sharing a single credentials object.

---

## Architecture

```
Slack message
    │
    ▼
FastAPI  /slack/events
    │  (returns 200 immediately, dispatches to thread)
    │
    ├──► AppointmentBrain (brain.py)
    │         │
    │         ├──► Google Sheets  (fetch availability rules)
    │         └──► Gemini 2.5 Flash  (validate + extract)
    │
    └── Slack Block Kit response (Confirm / Cancel buttons)
              │
              ▼ (on Confirm)
         Services (services.py)
              │
              ├──► Google Calendar API  (create event)
              └──► Gmail SMTP  (send HTML emails to host + guest)
```

---

## Tech stack

| Layer | Tool | Why |
|---|---|---|
| AI | Gemini 2.5 Flash | Fast, cheap, supports JSON response mode natively |
| Backend | FastAPI + Slack Bolt | Async-capable, handles Slack's dual content-type payloads |
| Availability rules | Google Sheets | Non-developer configurable without redeployment |
| Calendar | Google Calendar API v3 | Service account, no user OAuth needed |
| Email | Gmail SMTP + App Password | Simpler than Gmail API for transactional mail |
| Runtime | Uvicorn | ASGI server, works with FastAPI natively |

---

## vs. the Make.com version

| | Make.com version | This version |
|---|---|---|
| Slack timeout handling | Automatic | Manual threading + async dispatch |
| Retry logic | Built-in module | Custom 3-attempt loop with back-off |
| Prompt engineering | Prompt field in a module | Full system instruction with JSON schema |
| Email markup | Pre-handled | Custom regex pre-processor |
| Debugging | Execution logs | `print()` traces + exception propagation |
| Portability | Make.com only | Runs anywhere Python runs |
| What I learned | How to configure it | How it works |

---

## Project structure

```
├── main.py          # FastAPI app, Slack event handlers, button actions
├── brain.py         # Gemini AI logic, Google Sheets grounding, email extraction
├── services.py      # Google Calendar event creation, Gmail SMTP
├── .env.example     # Required environment variables (template)
├── requirements.txt # Python dependencies
└── README.md
```

---

## Setup

### 1. Clone and install

```bash
git clone https://github.com/YOUR_USERNAME/appointment-scheduler-bot.git
cd appointment-scheduler-bot
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Fill in your values
```

### 3. Add Google credentials

Place your service account `credentials.json` in the project root. The service account needs:
- Google Sheets API: Viewer access on your availability spreadsheet
- Google Calendar API: Editor access on the target calendar

### 4. Run

```bash
python main.py
# Starts Uvicorn on port 8001
```

Expose locally with ngrok:
```bash
ngrok http 8001
# Set the forwarding URL as your Slack app's Event Subscription URL: https://xxxx.ngrok.io/slack/events
```

---

## Environment variables

```env
GEMINI_API_KEY=           # Google AI Studio
SLACK_BOT_TOKEN=          # xoxb-...
SLACK_SIGNING_SECRET=     # From Slack app settings
ABDUL_EMAIL=              # Gmail address used as sender
GMAIL_APP_PASSWORD=       # 16-char Google App Password (not your Gmail password)
ABDUL_CALENDAR_ID=        # "primary" or specific calendar ID
```

---

## Google Sheets schema

The bot reads from a sheet named `User_Preferences`. Each row is one availability rule that gets injected into the AI's system prompt at inference time.

Example structure:

| Day | Start | End | Rule |
|---|---|---|---|
| Monday | 09:00 | 11:00 | University lecture — unavailable |
| Friday | 14:00 | 18:00 | Reserved for deep work |
| Any | 00:00 | 09:00 | Do not book before 9 AM |

Add or edit rows in Sheets — no redeployment needed.

---

## Screenshots

> See `/screenshots` folder:
> - `01_slack_request.png` — incoming user message in Slack
> - `02_ai_response_blocks.png` — bot's Block Kit reply with Confirm/Cancel
> - `03_conflict_suggestion.png` — conflict detected, alternative slots suggested
> - `04_booking_confirmed.png` — success message with Calendar link
> - `05_calendar_event.png` — resulting Google Calendar event
> - `06_confirmation_email.png` — HTML email received by guest

---

*Built by Abdul Mannan — exploring what happens when you move from configuring automation to writing it.*
