"""Opt-in checks against a disposable PostgreSQL database; no external messaging."""

import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import make_url
from twilio.request_validator import RequestValidator

from main import create_app
from models import Conversation, Receipt
from utils import Settings


def test_postgres_concurrent_delivery_and_restart():
    url = os.environ["TEST_POSTGRES_URL"]
    parsed = make_url(url)
    assert parsed.get_backend_name() == "postgresql"
    assert parsed.database and parsed.database.startswith("test_")
    settings = Settings(
        "local-test-token", "https://example.test/message", url, save_conversations=True
    )
    sid = "SM" + uuid4().hex
    data = {"From": "whatsapp:+12025550123", "MessageSid": sid, "Body": uuid4().hex}
    signature = RequestValidator(settings.auth_token).compute_signature(
        settings.webhook_url, data
    )
    generate = Mock(return_value="OK")

    def deliver(client):
        result = client.post(
            "/message", data=data, headers={"X-Twilio-Signature": signature}
        )
        assert result.status_code == 200
        return len(ET.fromstring(result.text).findall("Message"))

    with TestClient(create_app(settings, generate)) as client:
        with ThreadPoolExecutor(max_workers=6) as pool:
            deliveries = list(pool.map(deliver, [client] * 6))
        assert sum(deliveries) == 1

    with TestClient(create_app(settings, generate)) as client:
        assert deliver(client) == 0
        with client.app.state.inbox.sessions() as db:
            assert db.get(Receipt, sid).completed
            saved = db.scalars(
                select(Conversation).filter_by(message=data["Body"])
            ).one()
            assert saved.sender == data["From"] and saved.response == "OK"
    generate.assert_called_once_with(data["Body"])
