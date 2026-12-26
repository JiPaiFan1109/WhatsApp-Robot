"""Twilio WhatsApp webhook. Run the offline path with python demo.py."""

import logging
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request, Response
from openai import OpenAIError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from twilio.request_validator import RequestValidator

from models import Inbox
from utils import OpenAIReply, Settings, clean_reply, twiml

log = logging.getLogger(__name__)
MAX_FORM_BYTES = 64 * 1024


async def signed_form(request: Request, settings: Settings) -> dict[str, str]:
    signature = request.headers.get("X-Twilio-Signature", "")
    if not signature or not signature.isascii() or request.url.query:
        raise HTTPException(403, "Invalid signature")
    mime_type = request.headers.get("content-type", "").split(";")[0].strip()
    if mime_type.lower() != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Expected form data")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_FORM_BYTES:
            raise HTTPException(413, "Form too large")
        raw.extend(chunk)
    try:
        fields = parse_qsl(
            raw.decode("utf-8"),
            keep_blank_values=True,
            errors="strict",
            strict_parsing=True,
            max_num_fields=128,
        )
    except ValueError:
        raise HTTPException(400, "Malformed form") from None
    data = dict(fields)
    if len(data) != len(fields):
        raise HTTPException(400, "Ambiguous form")
    validator = RequestValidator(settings.auth_token)
    if not validator.validate(settings.webhook_url, data, signature):
        raise HTTPException(403, "Invalid signature")
    return data


def process(data: dict[str, str], inbox: Inbox, generate: Callable[[str], str]) -> str:
    sid = data.get("MessageSid", "")
    sender = data.get("From", "")
    message = data.get("Body", "").strip()
    if not re.fullmatch(r"(SM|MM)[0-9a-fA-F]{32}", sid) or not re.fullmatch(
        r"whatsapp:\+[1-9][0-9]{6,14}", sender
    ):
        raise HTTPException(400, "Expected a WhatsApp sender and MessageSid")
    if not message:
        return twiml()  # Media-only messages are acknowledged without a model call.
    if len(message) > 4096 or "\0" in message:
        raise HTTPException(400, "Invalid message text")

    owner = inbox.claim(sid)
    if not owner:
        return twiml()
    try:
        reply = clean_reply(generate(message))
        if not reply:
            raise ValueError("Empty model response")
        xml = twiml(reply)
    except (OpenAIError, TimeoutError, ValueError, IndexError):
        inbox.release(sid, owner)
        log.warning("Reply generation failed")
        raise HTTPException(503, "Reply temporarily unavailable") from None

    if inbox.complete(sid, owner, sender, message, reply):
        return xml
    return twiml()  # A different worker took over the expired lease.


def create_app(
    settings: Settings | None = None,
    generate: Callable[[str], str] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config = settings or Settings.load()
        inbox = Inbox(config.database_url, config.save_conversations)
        provider = None
        try:
            inbox.initialize()
            provider = OpenAIReply(config) if generate is None else None
            app.state.settings = config
            app.state.inbox = inbox
            app.state.generate = provider if provider is not None else generate
            yield
        finally:
            if provider is not None:
                provider.close()
            inbox.engine.dispose()

    app = FastAPI(title="WhatsApp Robot", lifespan=lifespan)

    @app.post("/message", response_class=Response)
    async def reply(request: Request):
        data = await signed_form(request, app.state.settings)
        try:
            xml = await run_in_threadpool(
                process, data, app.state.inbox, app.state.generate
            )
        except SQLAlchemyError:
            log.error("Message storage unavailable")
            raise HTTPException(503, "Storage temporarily unavailable") from None
        return Response(content=xml, media_type="application/xml")

    return app


app = create_app()
