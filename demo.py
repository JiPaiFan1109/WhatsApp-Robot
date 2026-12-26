"""Exercise the real ASGI route twice without credentials, HTTP or a paid API."""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from twilio.request_validator import RequestValidator

from main import create_app
from models import Conversation
from utils import Settings


def main():
    with TemporaryDirectory() as tmp:
        settings = Settings(
            auth_token="offline-demo-only",
            webhook_url="https://example.test/message",
            database_url=f"sqlite:///{Path(tmp).as_posix()}/demo.db",
            save_conversations=True,
        )
        form = {
            "MessageSid": "SM" + "1" * 32,
            "From": "whatsapp:+12025550123",
            "Body": "请把「周五下午三点开会」翻成英文。",
        }
        validator = RequestValidator(settings.auth_token)
        signature = validator.compute_signature(settings.webhook_url, form)
        calls = []

        def offline_reply(text):
            calls.append(text)
            return "The meeting is at 3 PM on Friday."

        app = create_app(settings, offline_reply)
        with TestClient(app) as client:
            print(f"Input: {form['Body']}")
            for label in ("First delivery", "Same MessageSid"):
                response = client.post(
                    "/message", data=form, headers={"X-Twilio-Signature": signature}
                )
                response.raise_for_status()
                print(
                    f"{label}: {response.status_code} {response.text.split('?>')[-1]}"
                )
            with app.state.inbox.sessions() as db:
                count = db.scalar(select(func.count()).select_from(Conversation))
            print(f"Model stub calls: {len(calls)} | Conversation rows: {count}")


if __name__ == "__main__":
    main()
