import sys
sys.stdout.reconfigure(encoding='utf-8')

import os
import json
import time
import threading
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slack_bolt import App
from slack_bolt.request import BoltRequest
from brain import AppointmentBrain
from services import create_calendar_event, send_confirmation_email
from dotenv import load_dotenv

load_dotenv()

slack_app = App(
    token=os.getenv("SLACK_BOT_TOKEN"),
    signing_secret=os.getenv("SLACK_SIGNING_SECRET")
)
brain = AppointmentBrain()
api = FastAPI()


def dispatch_to_bolt(body_bytes: bytes, headers: dict):
    """
    Calls bolt directly with raw bytes — no double-read problem.
    This replaces SlackRequestHandler entirely.
    """
    body_str = body_bytes.decode("utf-8")
    bolt_req = BoltRequest(body=body_str, headers=headers)
    bolt_resp = slack_app.dispatch(bolt_req)
    return bolt_resp


# ─── FastAPI entrypoint ───────────────────────────────────────────────────────
@api.post("/slack/events")
async def slack_events(req: Request):
    body_bytes = await req.body()   # read ONCE
    headers    = dict(req.headers)

    # URL verification
    if b"url_verification" in body_bytes:
        data = json.loads(body_bytes)
        return JSONResponse(content={"challenge": data["challenge"]})

    content_type = req.headers.get("content-type", "")

    if "application/x-www-form-urlencoded" in content_type:
        # Button interaction — handle in thread so we return 200 fast
        # bolt's ack() inside the handler fires before Calendar/email work starts
        print("DEBUG: received interaction (button click)")
        t = threading.Thread(
            target=dispatch_to_bolt,
            args=(body_bytes, headers),
            daemon=True
        )
        t.start()
    else:
        # Event callback — also thread so Gemini doesn't block the response
        print("DEBUG: received event callback")
        t = threading.Thread(
            target=dispatch_to_bolt,
            args=(body_bytes, headers),
            daemon=True
        )
        t.start()

    return JSONResponse(content={"ok": True})


# ─── Message handler ──────────────────────────────────────────────────────────
@slack_app.event("message")
def handle_message_events(event, say):
    if event.get("bot_id") or event.get("subtype"):
        return

    user_text = event.get("text", "").strip()
    if not user_text:
        return

    # Strip Slack link markup before sending to AI
    # <mailto:x@y.com|x@y.com> -> x@y.com  |  <url|label> -> label
    import re
    user_text = re.sub(r'<mailto:([^|>]+)[|][^>]+>', r'\1', user_text)
    user_text = re.sub(r'<[^|>]+[|]([^>]+)>', r'\1', user_text)
    user_text = re.sub(r'<(https?://[^>]+)>', r'\1', user_text)

    print(f"[RECEIVED CLEANED]: {repr(user_text)}")
    say(text="Checking Abdul's schedule, please wait...", thread_ts=event.get("ts"))

    result = None
    for attempt in range(3):
        try:
            result = brain.process_message(user_text)
            break
        except Exception as e:
            err = str(e)
            if "503" in err and attempt < 2:
                print(f"[RETRY] Gemini 503 attempt {attempt+1}/3, waiting 4s...")
                time.sleep(4)
            else:
                print(f"[ERROR] processing: {e}")
                say(text="Sorry, the AI is temporarily unavailable. Please try again.",
                    thread_ts=event.get("ts"))
                return

    print(f"[AI RESULT]: {result}")
    print(f"[EMAIL EXTRACTED]: {repr(result.get('details', {}).get('email'))}")

    if result["status"] == "success":
        details = result["details"]
        email_note = (
            "\n_Note: No email provided — confirmation email will be skipped._"
            if not details.get("email") else ""
        )
        say(
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": (
                            f"*Ready to book!*\n"
                            f"*Guest:* {details['name']}\n"
                            f"*Email:* {details.get('email') or '_not provided_'}\n"
                            f"*Date:* {details['date']}  *Time:* {details['time']} PKT"
                            f"{email_note}"
                        )
                    }
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Confirm & Book"},
                            "style": "primary",
                            "value": json.dumps(details),
                            "action_id": "approve_booking"
                        },
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Cancel"},
                            "style": "danger",
                            "value": "cancel",
                            "action_id": "cancel_booking"
                        }
                    ]
                }
            ],
            text=f"Ready to book meeting with {details['name']} on {details['date']}",
            thread_ts=event.get("ts")
        )
    else:
        suggestions = result.get("suggestions") or []
        suggestions_text = ", ".join(suggestions) if suggestions else "none available"
        say(
            text=(
                f"*Conflict:* {result['reason']}\n"
                f"Suggested free windows: *{suggestions_text}*"
            ),
            thread_ts=event.get("ts")
        )


# ─── Button: Confirm & Book ───────────────────────────────────────────────────
@slack_app.action("approve_booking")
def handle_approve_booking(ack, body, client):
    ack()  # Fires immediately — bolt handles this before calendar/email work

    channel_id = body["channel"]["id"]
    thread_ts  = body["message"]["ts"]

    def post(text, blocks=None):
        kwargs = {"channel": channel_id, "thread_ts": thread_ts, "text": text}
        if blocks:
            kwargs["blocks"] = blocks
        client.chat_postMessage(**kwargs)

    try:
        details = json.loads(body["actions"][0]["value"])
        print(f"[BOOKING] Confirmed: {details}")

        post("Creating Google Calendar event...")
        calendar_link = create_calendar_event(details)
        print(f"[CALENDAR] Created: {calendar_link}")

        post("Sending confirmation emails...")
        email_sent = send_confirmation_email(details, calendar_link)

        guest_email = details.get("email")
        email_line = (
            f"Confirmation email sent to *{guest_email}*."
            if guest_email and email_sent
            else "_No guest email provided — email skipped._"
        )

        post(
            text=f"Booked: {details['name']} on {details['date']}",
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": (
                            f"*Booked successfully!*\n"
                            f"*Guest:* {details['name']}\n"
                            f"*Date:* {details['date']}  *Time:* {details['time']} PKT\n"
                            f"*Calendar:* <{calendar_link}|View event>\n"
                            f"{email_line}"
                        )
                    }
                }
            ]
        )

    except Exception as e:
        print(f"[ERROR] booking: {e}")
        post(text=f"Failed to complete booking: `{e}`")


# ─── Button: Cancel ───────────────────────────────────────────────────────────
@slack_app.action("cancel_booking")
def handle_cancel_booking(ack, body, client):
    ack()
    client.chat_postMessage(
        channel=body["channel"]["id"],
        thread_ts=body["message"]["ts"],
        text="Booking cancelled. No changes made."
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(api, host="0.0.0.0", port=8001)