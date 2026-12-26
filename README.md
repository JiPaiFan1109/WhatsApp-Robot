# WhatsApp Robot · 消息自动回复服务

[English](docs/README.en.md) · [离线演示](demo.py) · [请求处理](main.py) · [并发测试](tests/test_webhook.py)

同一条 WhatsApp 消息投递两次，怎样避免回复两遍？**FastAPI** 先验证 Twilio 签名，再用数据库里的消息编号去重。只有首次处理时才请求 **OpenAI** 生成回复，由 Twilio 发回原会话。

![本地演示图。首次收到翻译请求时生成英文回复，同一条消息重投时跳过模型。](docs/delivery.svg)

## 用一次重投看懂整个流程

下面的例子来自 [`python demo.py`](demo.py)。脚本使用真实的路由、Twilio SDK 和临时 SQLite 数据库，只有模型回复是预设的。无需手机号、API 密钥或公网地址。

| 收到的请求 | 服务如何处理 | 返回给 Twilio |
| --- | --- | --- |
| 首次收到“请把「周五下午三点开会」翻成英文。” | 校验签名，登记 `MessageSid`，调用一次回复函数 | 含有 “The meeting is at 3 PM on Friday.” 的 `<Message>` |
| 同一个 `MessageSid` 再次到达 | 发现这条消息正在处理或已经完成 | 空 `<Response />`，不再要求发信 |
| 用户主动又发了一次相同的文字 | 新的 `MessageSid` 代表新消息 | 正常生成下一条回复 |

这里按**消息身份**去重。两个人发同一句话，或同一个人连续问两遍，都不会相互覆盖。示例特意开启对话保存，方便核对最终只有一条记录。正常启动时默认只保留处理回执。

## 设计取舍

- **谁发来的消息，回复就回到哪段会话。** [入口](main.py) 把完整表单和预先配置的公开 URL 交给 Twilio SDK 验签。响应使用 [TwiML](https://www.twilio.com/docs/messaging/twiml/message)，省去固定收件号码和额外的发送请求。XML 转义交给 SDK。
- **数据库只在关键步骤持有事务。** [`Inbox.claim`](models.py) 通过主键约束竞争处理权。等待模型时事务已结束，其他消息仍可进入。写入完成标记时再次核对处理者，过期的请求无法覆盖新结果。
- **失败可以重试。** 模型超时或返回空内容时，服务释放当前占用并返回 `503`。进程中断留下的未完成记录可在 60 秒后由后续请求接管。验签失败返回 `403`，纯媒体消息直接确认，两者都不调用模型。
- **把隐私选项放在明处。** 默认不把号码、正文或模型回复写入对话表，应用日志也不打印这三项。接入真实服务后，Twilio 会处理消息，正文会发给 OpenAI。启用明文保存前请先确定授权与保留期限。

### 哪些情况仍然可能丢消息？

完成标记写入数据库后，HTTP 响应仍可能在途中丢失。这时重投会被抑制，用户可能没有收到回复。处理超出占用期限时，也可能出现第二次模型调用。当前方案适合短文本问答，不保证端到端恰好投递一次。长任务可拆成持久队列、异步发送和回执跟踪。

## 本地运行

使用 Python 3.11，在仓库根目录执行以下命令。

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux 使用 source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python demo.py
python -m pytest -q
```

演示最后一行是 `Model stub calls: 1 | Conversation rows: 1`。另有一项 [PostgreSQL 集成测试](tests/postgres_integration.py)，把同一条消息并发投递 6 次，重启应用后再投递 1 次，检查模型只被调用一次、只有一条回复和一行对话记录。

## 接入真实 WhatsApp

1. 按 [`.env.example`](.env.example) 在项目根目录新建 `.env`。只使用自己新建的凭证，勿将它们加入版本控制。
2. 设置 `TWILIO_AUTH_TOKEN`、`OPENAI_API_KEY` 和 `DATABASE_URL`。本地可用 `sqlite:///./webhook.sqlite3`，PostgreSQL 使用 `postgresql+psycopg2://USER:PASSWORD@HOST:5432/DB`。启动时只创建缺少的表，不清空旧表。
3. 执行 `python -m uvicorn main:app --host 127.0.0.1 --port 8000`，通过自己的 HTTPS 入口转发到它。把 `TWILIO_WEBHOOK_URL` 和 Twilio 的接收消息回调都设为完全相同的 `https://你的域名/message`，方法选择 `POST`。本项目只接受无查询参数的此路径。
4. 模型由 `OPENAI_MODEL` 指定。默认 `SAVE_CONVERSATIONS=false`。首次接入时使用测试号码，并留意消息与模型费用。

[签名校验说明](https://www.twilio.com/docs/usage/webhooks/webhooks-security) · [入站消息字段](https://www.twilio.com/docs/messaging/guides/webhook-request) · [OpenAI Chat Completions](https://platform.openai.com/docs/api-reference/chat/create) · [依赖和验证说明](docs/engineering.md)
