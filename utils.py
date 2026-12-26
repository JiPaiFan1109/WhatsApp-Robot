"""Configuration and the two provider adapters. No network calls at import time."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from decouple import Config, RepositoryEmpty, RepositoryEnv
from openai import OpenAI
from twilio.twiml.messaging_response import MessagingResponse


@dataclass(frozen=True)
class Settings:
    auth_token: str = field(repr=False)
    webhook_url: str
    database_url: str = field(repr=False)
    api_key: str = field(repr=False, default="")
    model: str = "gpt-4o-mini"
    save_conversations: bool = False

    @classmethod
    def load(cls):
        path = Path(__file__).with_name(".env")
        read = Config(RepositoryEnv(str(path)) if path.exists() else RepositoryEmpty())

        def required(name):
            value = read(name, default="").strip()
            if not value:
                raise RuntimeError(
                    f"Missing {name}. See .env.example or run python demo.py"
                )
            return value

        url = required("TWILIO_WEBHOOK_URL")
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.path != "/message"
            or parts.query
            or parts.fragment
        ):
            raise RuntimeError("TWILIO_WEBHOOK_URL must be https://your-host/message")
        return cls(
            auth_token=required("TWILIO_AUTH_TOKEN"),
            webhook_url=url,
            database_url=required("DATABASE_URL"),
            api_key=required("OPENAI_API_KEY"),
            model=read("OPENAI_MODEL", default="gpt-4o-mini"),
            save_conversations=read("SAVE_CONVERSATIONS", cast=bool, default=False),
        )


class OpenAIReply:
    def __init__(self, settings: Settings):
        self.client = OpenAI(api_key=settings.api_key, timeout=6.0, max_retries=0)
        self.model = settings.model

    def __call__(self, message: str) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": "Reply briefly in the user's language."},
                {"role": "user", "content": message},
            ],
            max_completion_tokens=200,
            store=False,
        )
        return response.choices[0].message.content or ""

    def close(self):
        self.client.close()


def clean_reply(text: str) -> str:
    # Remove characters that would make the TwiML invalid XML 1.0.
    return re.sub(
        r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text
    ).strip()[:1500]


def twiml(text: str | None = None) -> str:
    response = MessagingResponse()
    if text:
        # Twilio routes an unaddressed reply back to the current sender.
        response.message(text)
    return str(response)
