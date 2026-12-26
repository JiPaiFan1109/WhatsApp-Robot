from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, update
from sqlalchemy.exc import SQLAlchemyError
from twilio.request_validator import RequestValidator

from main import create_app
from models import Conversation, Inbox, Receipt
from utils import Settings

SID = "SM" + "a" * 32
FROM = "whatsapp:+12025550111"


@pytest.fixture
def config(tmp_path):
    return Settings(
        auth_token="test-only",
        webhook_url="https://example.test/message",
        database_url=f"sqlite:///{tmp_path.as_posix()}/test.sqlite",
        save_conversations=True,
    )


@pytest.fixture
def client(config):
    with TestClient(create_app(config, Mock(return_value="A & B <reply>"))) as client:
        yield client


def deliver(client, *, signed=True, **overrides):
    config = client.app.state.settings
    data = {"MessageSid": SID, "From": FROM, "Body": "hello", "NumMedia": "0"}
    data.update(overrides)
    signature = RequestValidator(config.auth_token).compute_signature(
        config.webhook_url, data
    )
    headers = {"X-Twilio-Signature": signature} if signed else {}
    return client.post("/message", data=data, headers=headers)


def test_signed_message_records_sender_and_escapes_xml(client):
    response = deliver(client, NewField="accepted")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    node = ET.fromstring(response.text).find("Message")
    assert node is not None
    assert "to" not in node.attrib
    assert "".join(node.itertext()) == "A & B <reply>"
    with client.app.state.inbox.sessions() as db:
        stored = db.scalars(select(Conversation)).one()
        assert (stored.sender, stored.message, stored.response) == (
            FROM,
            "hello",
            "A & B <reply>",
        )


def test_replay_skips_model_and_has_no_second_message(client):
    assert deliver(client).status_code == 200
    assert ET.fromstring(deliver(client).text).find("Message") is None
    client.app.state.generate.assert_called_once_with("hello")
    with client.app.state.inbox.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Conversation)) == 1


def test_same_text_different_sid_is_a_new_message(client):
    deliver(client)
    assert deliver(
        client, From="whatsapp:+12025550122", MessageSid="SM" + "b" * 32
    ).is_success
    assert client.app.state.generate.call_count == 2
    with client.app.state.inbox.sessions() as db:
        assert set(db.scalars(select(Conversation.sender))) == {
            FROM,
            "whatsapp:+12025550122",
        }


def test_missing_or_wrong_signature_cannot_reach_model(client):
    assert deliver(client, signed=False).status_code == 403
    fields = {"From": FROM, "MessageSid": SID, "Body": "hello"}
    signature = RequestValidator("test-only").compute_signature(
        "https://example.test/message", fields
    )
    fields["Body"] = "edited"
    assert (
        client.post(
            "/message", data=fields, headers={"X-Twilio-Signature": signature}
        ).status_code
        == 403
    )
    client.app.state.generate.assert_not_called()


@pytest.mark.parametrize(
    "fields", [{"From": "+12025550111"}, {"MessageSid": ""}, {"Body": "x" * 4097}]
)
def test_invalid_fields(client, fields):
    assert deliver(client, **fields).status_code == 400
    client.app.state.generate.assert_not_called()


def test_media_only_is_acknowledged(client):
    assert (
        ET.fromstring(deliver(client, Body="  ", NumMedia="1").text).find("Message")
        is None
    )
    client.app.state.generate.assert_not_called()


@pytest.mark.parametrize("failure", [TimeoutError(), "", "\x00"])
def test_provider_failure_can_retry_without_leaking_content(client, failure, caplog):
    client.app.state.generate.side_effect = [failure, "ok"]
    assert deliver(client, Body="private input").status_code == 503
    assert "private input" not in caplog.text
    assert FROM not in caplog.text
    assert "ok" in deliver(client, Body="private input").text


def test_db_failure_is_not_reported_as_a_reply(client, monkeypatch, caplog):
    mock = Mock(side_effect=SQLAlchemyError("sensitive database detail"))
    monkeypatch.setattr(client.app.state.inbox, "claim", mock)
    response = deliver(client)
    assert response.status_code == 503
    assert "sensitive database detail" not in caplog.text + response.text
    client.app.state.generate.assert_not_called()


def test_initialization_preserves_existing_rows(config):
    for _ in range(2):
        with TestClient(create_app(config, lambda _: "ok")) as client:
            deliver(client)
    inbox = Inbox(config.database_url)
    with inbox.sessions() as db:
        assert db.scalar(select(func.count()).select_from(Conversation)) == 1
        assert db.get(Receipt, SID).completed
    inbox.engine.dispose()


def test_private_by_default(config):
    from dataclasses import replace

    with TestClient(
        create_app(replace(config, save_conversations=False), lambda _: "ok")
    ) as client:
        assert deliver(client).status_code == 200
        assert inspect(client.app.state.inbox.engine).get_table_names() == [
            "message_receipts"
        ]


def test_concurrent_claims_and_expired_lease(client):
    inbox = client.app.state.inbox
    with ThreadPoolExecutor(max_workers=4) as executor:
        owners = [o for o in executor.map(inbox.claim, [SID] * 4) if o]
    assert len(owners) == 1
    with inbox.sessions.begin() as db:
        db.execute(update(Receipt).values(lease_until=0))
    successor = inbox.claim(SID)
    assert successor and successor != owners[0]
    inbox.release(SID, owners[0])
    assert not inbox.complete(SID, owners[0], FROM, "old", "old")
    assert inbox.complete(SID, successor, FROM, "new", "new")
    assert inbox.claim(SID) is None


def test_malformed_large_or_ambiguous_form(client):
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Twilio-Signature": "invalid",
    }
    for payload, status in [
        (b"\xff", 400),
        (b"a=a&a=b", 400),
        (b"x=" + b"x" * 65536, 413),
    ]:
        assert (
            client.post("/message", content=payload, headers=headers).status_code
            == status
        )
    assert (
        client.post(
            "/message", json={}, headers={"X-Twilio-Signature": "x"}
        ).status_code
        == 415
    )


def test_unconfigured_service_does_not_start(monkeypatch):
    monkeypatch.setenv("TWILIO_WEBHOOK_URL", "https://example.test/message")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "")
    with (
        pytest.raises(RuntimeError, match="TWILIO_AUTH_TOKEN"),
        TestClient(create_app()),
    ):
        pass


def test_real_provider_adapter_using_local_response(monkeypatch):
    from types import SimpleNamespace

    import utils

    fake = Mock()
    factory = Mock(return_value=fake)
    monkeypatch.setattr(utils, "OpenAI", factory)
    settings = Settings(
        "local-only", "https://example.test/message", "sqlite://", "placeholder"
    )
    completion = fake.chat.completions.create
    completion.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="answer"))]
    )
    provider = utils.OpenAIReply(settings)
    assert provider("question") == "answer"
    assert completion.call_args.kwargs["messages"][-1]["content"] == "question"
    assert not completion.call_args.kwargs["store"]
    assert factory.call_args.kwargs["max_retries"] == 0
    provider.close()
    fake.close.assert_called_once()
