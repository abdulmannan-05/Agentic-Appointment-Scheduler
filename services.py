import sys
sys.stdout.reconfigure(encoding='utf-8')

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, timedelta

from google.oauth2 import service_account
from googleapiclient.discovery import build


# ─── Google Calendar ──────────────────────────────────────────────────────────

SCOPES_CALENDAR = ["https://www.googleapis.com/auth/calendar"]

def _get_calendar_service():
    creds = service_account.Credentials.from_service_account_file(
        "credentials.json", scopes=SCOPES_CALENDAR
    )
    return build("calendar", "v3", credentials=creds)


def create_calendar_event(details: dict) -> str:
    """
    Creates a 1-hour Google Calendar event for Abdul.
    details keys: name, email, date (YYYY-MM-DD), time (HH:mm)
    Returns the event HTML link on success.
    """
    service = _get_calendar_service()
    calendar_id = os.getenv("ABDUL_CALENDAR_ID", "primary")

    # Build start/end datetimes (PKT = UTC+5)
    start_str = f"{details['date']}T{details['time']}:00+05:00"
    start_dt  = datetime.fromisoformat(start_str)
    end_dt    = start_dt + timedelta(hours=1)
    end_str   = end_dt.isoformat()

    event_body = {
        "summary": f"Meeting with {details['name']}",
        "description": (
            f"Appointment booked via Slack bot.\n"
            f"Guest: {details['name']}\n"
            f"Email: {details.get('email', 'not provided')}"
        ),
        "start": {"dateTime": start_str, "timeZone": "Asia/Karachi"},
        "end":   {"dateTime": end_str,   "timeZone": "Asia/Karachi"},
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "popup", "minutes": 15},
            ],
        },
    }

    event = service.events().insert(
        calendarId=calendar_id,
        body=event_body,
        sendUpdates="none"
    ).execute()

    print(f"[CALENDAR] Event created: {event.get('htmlLink')}")
    return event.get("htmlLink", "")


# ─── Gmail (SMTP + App Password) ─────────────────────────────────────────────

def send_confirmation_email(details: dict, calendar_link: str) -> bool:
    """
    Sends a confirmation email to the guest (if email provided)
    AND a notification to Abdul.
    Uses Gmail SMTP with an App Password — no OAuth needed.
    """
    abdul_email = os.getenv("ABDUL_EMAIL")
    app_password = os.getenv("GMAIL_APP_PASSWORD")

    if not abdul_email:
        print("[EMAIL ERROR] ABDUL_EMAIL not set in .env")
        return False
    if not app_password:
        print("[EMAIL ERROR] GMAIL_APP_PASSWORD not set in .env")
        return False
    
    # Strip spaces from app password in case it was pasted with spaces
    app_password = app_password.replace(" ", "")
    print(f"[EMAIL] Attempting to send from {abdul_email}, password length={len(app_password)}")

    date_fmt = details["date"]   # YYYY-MM-DD
    time_fmt = details["time"]   # HH:mm
    guest_name  = details.get("name", "Guest")
    guest_email = details.get("email")

    print(f"[EMAIL] abdul_email={repr(abdul_email)}, app_password set={bool(app_password)}, len={len(app_password) if app_password else 0}")

    # ── Email to Abdul ────────────────────────────────────────────────────────
    _send_single_email(
        sender=abdul_email,
        password=app_password,
        to=abdul_email,
        subject=f"[Appointment] Meeting with {guest_name} on {date_fmt}",
        html=f"""
        <div style="font-family:Arial,sans-serif;max-width:520px;margin:0 auto">
          <h2 style="color:#2c3e50">New Appointment Confirmed</h2>
          <table style="width:100%;border-collapse:collapse">
            <tr><td style="padding:8px;color:#555;width:120px"><b>Guest</b></td>
                <td style="padding:8px">{guest_name}</td></tr>
            <tr style="background:#f9f9f9">
                <td style="padding:8px;color:#555"><b>Email</b></td>
                <td style="padding:8px">{guest_email or 'not provided'}</td></tr>
            <tr><td style="padding:8px;color:#555"><b>Date</b></td>
                <td style="padding:8px">{date_fmt}</td></tr>
            <tr style="background:#f9f9f9">
                <td style="padding:8px;color:#555"><b>Time</b></td>
                <td style="padding:8px">{time_fmt} PKT</td></tr>
          </table>
          <br>
          <a href="{calendar_link}" style="
              background:#4285F4;color:white;padding:10px 20px;
              border-radius:6px;text-decoration:none;font-weight:bold">
            View in Google Calendar
          </a>
        </div>
        """
    )

    # ── Email to Guest (only if email was provided) ───────────────────────────
    if guest_email:
        _send_single_email(
            sender=abdul_email,
            password=app_password,
            to=guest_email,
            subject=f"Your meeting with Abdul Mannan — {date_fmt} at {time_fmt}",
            html=f"""
            <div style="font-family:Arial,sans-serif;max-width:520px;margin:0 auto">
              <h2 style="color:#2c3e50">Appointment Confirmed</h2>
              <p>Hi {guest_name},</p>
              <p>Your meeting with <b>Abdul Mannan</b> has been confirmed.</p>
              <table style="width:100%;border-collapse:collapse">
                <tr><td style="padding:8px;color:#555;width:80px"><b>Date</b></td>
                    <td style="padding:8px">{date_fmt}</td></tr>
                <tr style="background:#f9f9f9">
                    <td style="padding:8px;color:#555"><b>Time</b></td>
                    <td style="padding:8px">{time_fmt} PKT (Pakistan Standard Time)</td></tr>
                <tr><td style="padding:8px;color:#555"><b>Duration</b></td>
                    <td style="padding:8px">1 hour</td></tr>
              </table>
              <br>
              <p style="color:#888;font-size:13px">
                If you need to reschedule, please reply to this email.
              </p>
            </div>
            """
        )
        print(f"[EMAIL] Confirmation sent to guest: {guest_email}")

    return True


def _send_single_email(sender: str, password: str, to: str, subject: str, html: str):
    """Internal helper — sends one HTML email via Gmail SMTP."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = sender
    msg["To"]      = to
    msg.attach(MIMEText(html, "html"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password)
            server.sendmail(sender, to, msg.as_string())
        print(f"[EMAIL] Sent '{subject}' -> {to}")
    except smtplib.SMTPAuthenticationError:
        print(f"[EMAIL ERROR] Authentication failed — check GMAIL_APP_PASSWORD in .env")
        print(f"[EMAIL ERROR] Make sure 2-Step Verification is ON and you used an App Password, not your regular password")
        raise
    except smtplib.SMTPException as e:
        print(f"[EMAIL ERROR] SMTP error: {e}")
        raise
    except Exception as e:
        print(f"[EMAIL ERROR] Unexpected error: {e}")
        raise