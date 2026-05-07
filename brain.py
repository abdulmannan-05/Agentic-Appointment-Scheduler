import os
import json
import re
import gspread
from google import genai
from google.genai import types
from dotenv import load_dotenv

load_dotenv()


class AppointmentBrain:
    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not found in .env file")

        self.client = genai.Client(api_key=api_key)
        self.model_id = "gemini-2.5-flash-lite"

        # FIX: always initialise to None so later calls don't get AttributeError
        self.spreadsheet = None
        try:
            gc = gspread.service_account(filename='credentials.json')
            self.spreadsheet = gc.open("User_Preferences").sheet1
            print("Success: Connected to Google Sheets")
        except Exception as e:
            print(f"Warning:  Google Sheets unavailable — AI will run without rules: {e}")

    def get_rules_from_sheet(self):
        """Fetches all constraints from Google Sheets. Returns [] if unavailable."""
        # FIX: guard against spreadsheet being None
        if self.spreadsheet is None:
            return []
        try:
            return self.spreadsheet.get_all_records()
        except Exception as e:
            print(f"Error reading sheet: {e}")
            return []

    def _extract_email(self, user_text: str) -> str:
        """Extract the first email address from the raw Slack message text."""
        patterns = [
            (r"mailto:([^|>\s]+)", 1),
            (r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", 0),
        ]
        for pattern, group_index in patterns:
            match = re.search(pattern, user_text)
            if match:
                email = match.group(group_index).strip().rstrip(")].,;>")
                return email
        return ""

    def process_message(self, user_text: str) -> dict:
        """Core AI logic — validates a scheduling request against Abdul's rules."""
        current_rules = self.get_rules_from_sheet()
        extracted_email = self._extract_email(user_text)

        system_instruction = f"""
You are a high-end Scheduling Assistant for Abdul Mannan.

GROUNDING RULES (Abdul's Availability):
{json.dumps(current_rules)}

CONTEXT:
- Today is Thursday, May 8, 2026.
- Use PKT (Pakistan Standard Time, UTC+5) for all calculations.
- Default office hours are 09:00 to 18:00 unless a rule states otherwise.

TASK:
1. Extract: Name, Email, Date (YYYY-MM-DD), and Time (HH:mm) from the message.
2. Validate: Check if the requested time conflicts with any GROUNDING RULES.
3. Suggest: If a conflict exists, identify two 1-hour free windows on the same or next day.

OUTPUT FORMAT:
Return ONLY a raw JSON object with no markdown, no preamble.
{{
    "status": "success" | "conflict",
    "details": {{"name": "...", "email": "...", "date": "YYYY-MM-DD", "time": "HH:mm"}},
    "reason": "Explain the conflict clearly (empty string if no conflict)",
    "suggestions": ["HH:mm", "HH:mm"]
}}
"""

        response = self.client.models.generate_content(
            model=self.model_id,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json"
            ),
            contents=user_text
        )

        result = json.loads(response.text)
        details = result.setdefault("details", {})

        # Preserve any email that was already in the user message if the model omits it.
        if not details.get("email") and extracted_email:
            details["email"] = extracted_email

        return result


# --- LOCAL TEST ---
if __name__ == "__main__":
    brain = AppointmentBrain()
    test_msg = "Hi, I'm Ali (ali@fast.edu). Can we meet this coming Monday (May 11) at 11:00 AM?"

    print("AI is evaluating rules...")
    try:
        result = brain.process_message(test_msg)
        print(json.dumps(result, indent=4))
    except Exception as e:
        print(f"An error occurred: {e}")