# WhatsApp Robot

[中文](../README.md) · [Run the offline replay](../demo.py) · [Read the handler](../main.py)

A FastAPI webhook turns incoming WhatsApp messages into short replies. Twilio delivers a signed form. The handler validates it, claims the message ID in SQL, asks OpenAI for a response and returns TwiML addressed to the original conversation.

![A local replay of one signed WhatsApp message with the model replaced by a stub.](delivery.svg)

**Why use the message ID?** Two identical questions can be separate requests. Two deliveries with the same `MessageSid` refer to one message. The [inbox](../models.py) uses a primary key and a time-limited claim to tell them apart, including when two workers receive the same message concurrently.

## Try it without an account

With Python 3.11 and a virtual environment active, run these commands from the repository root.

```sh
python -m pip install -r requirements-dev.txt
python demo.py
python -m pytest -q
```

The script signs a translation request, submits it twice to the ASGI app and checks the resulting SQLite conversation count. The model is a local function. No external requests are made. The first response contains “The meeting is at 3 PM on Friday.” The second contains no message. The final line reads `Model stub calls: 1 | Conversation rows: 1`.

## What happens on failure?

| Event | Behavior |
| --- | --- |
| Invalid signature | Reject with HTTP 403 before calling the model. |
| Empty or media-only message | Acknowledge with empty TwiML. |
| Model error or empty output | Release the claim and return HTTP 503 so a later delivery can retry. |
| Worker crash | A subsequent request may take over after 60 seconds. A stale worker cannot commit the replacement's result. |
| Response lost after commit | A retry is suppressed, so delivery to the user can be lost. |

Each database transaction is short. No transaction stays open during inference. A request that outlasts the lease may incur an additional model call. The service makes no end-to-end exactly-once guarantee.

## Connect a live webhook

Copy [`.env.example`](../.env.example) to `.env`, supply new credentials and set `DATABASE_URL` to a SQLite or PostgreSQL URL. Run `python -m uvicorn main:app --host 127.0.0.1 --port 8000` behind HTTPS. Configure both Twilio and `TWILIO_WEBHOOK_URL` with the identical public URL `https://your-host/message` and use POST without a query string. [Twilio documents the signature requirements here.](https://www.twilio.com/docs/usage/webhooks/webhooks-security)

The live path sends text to OpenAI and may incur charges. The database retains message receipts. Plaintext conversation storage is off unless `SAVE_CONVERSATIONS=true`. The demo enables it only inside a temporary directory.
