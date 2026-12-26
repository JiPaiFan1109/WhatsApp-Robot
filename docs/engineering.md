# How the webhook was checked

[中文介绍](../README.md) · [English overview](README.en.md)

## Verification paths

| Environment | Check | What it exercises |
| --- | --- | --- |
| Python 3.11, SQLite | `python -m pytest -q` | Signed form validation, XML escaping, input limits, contention, retries, storage failures and restart behavior. |
| Offline ASGI demo | `python demo.py` | Two requests with one ID, a single stub response and one saved conversation. |
| PostgreSQL 17.12 | `python -m pytest tests/postgres_integration.py -q` | Six simultaneous deliveries followed by another delivery after the app restarts. Checks the number of model calls, TwiML messages and committed rows. |

The PostgreSQL check is opt-in. Set `TEST_POSTGRES_URL` in the shell to a dedicated disposable PostgreSQL database whose name starts with `test_`. It creates missing tables and appends a row with a random ID. It never clears an existing table. Do not point it at application data.

The integration tests replace model inference with a deterministic function. They exercise the Twilio SDK locally and never send a WhatsApp message. Live Twilio delivery, latency, provider limits and billing require a separate environment.

## Components

| Component | License | Role |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi) / [Uvicorn](https://github.com/encode/uvicorn) | MIT / BSD-3-Clause | ASGI route and server |
| [Twilio Python](https://github.com/twilio/twilio-python) | MIT | RequestValidator and TwiML serialization |
| [OpenAI Python](https://github.com/openai/openai-python) | Apache-2.0 | Single-turn generation, configurable model, bounded network timeout |
| [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) / [psycopg2](https://www.psycopg.org/docs/license.html) | MIT / LGPL with exceptions | Shared transaction logic for SQLite and PostgreSQL |
| [python-decouple](https://github.com/HBNetwork/python-decouple) | MIT | Environment and local configuration |
| [HTTPX2](https://github.com/pydantic/httpx2) | BSD-3-Clause | In-process requests via Starlette TestClient |
| [pytest](https://github.com/pytest-dev/pytest) / [Ruff](https://github.com/astral-sh/ruff) | MIT | Tests, linting and formatting |

The original `conversations` columns remain compatible. A separate `message_receipts` table stores the SID, lease owner, expiry and completion state. Provision that table before launching several workers at once. Completed receipts accumulate until you choose a retention policy. Removing a receipt permits the same SID to be processed again. The example does not implement a background queue, delivery-status callbacks, account-specific quotas or multi-turn memory.
