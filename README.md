# Telegram Grok Bot MCP Server

![Telegram messages flow through an MCP bridge to an AI assistant](docs/images/hero.jpg)

This service lets allowlisted Telegram users chat with Grok Bot. Telegram messages are stored in Postgres, a Grok Bot routine webhook wakes the Bot, and the Bot reads and replies through token-authenticated MCP tools.

Grok Bot connects only to a public HTTPS MCP URL.

Deploy the server with [deployment.md](deployment.md).

## How it works

![User messages go from Telegram to the MCP server, which stores them in the database and wakes Grok Bot](docs/images/architecture.jpg)

1. An allowlisted user sends a private Telegram message.
2. The MCP server stores the message and wakes a Grok Bot routine.
3. Grok Bot claims the inbox through MCP tools and replies in the same Telegram chat.
4. Scheduled routines can send a proactive message with `send_telegram_message`, or with `send_telegram_reply` and an empty `message_ids` list.

## Generate an MCP token

After the stack is running, create a bearer token with the CLI:

```bash
docker compose exec app tg-grok token create --name grok-bot
```

The command prints an id, a name, and the token. Copy the token immediately. The server stores only a hash, so the plain token is shown once.

List or revoke tokens:

```bash
docker compose exec app tg-grok token list
docker compose exec app tg-grok token revoke <token-id>
```

For local development outside Docker, the same commands work after installing the package and pointing `DATABASE_URL` at Postgres:

```bash
tg-grok token create --name grok-bot
```

Do not paste the token into chat.

## Connect MCP to Grok Bot

![Connector form with a server URL and Authorization header next to a key icon](docs/images/connect.jpg)

1. Deploy the server so `https://grok-mcp.s-sidorov.ru/mcp` is publicly reachable. See [deployment.md](deployment.md).
2. Create a token as described above.
3. In Grok Bot, open Connect apps.
4. Choose Add a custom connector.
5. Set the name, for example `Telegram Grok Bridge`.
6. Choose type Remote HTTPS.
7. Set the server URL to `https://grok-mcp.s-sidorov.ru/mcp`.
8. Add HTTP header `Authorization` with value `Bearer <token>`.
9. Save the connector and confirm the tools appear:
   - `list_pending_messages`
   - `claim_messages`
   - `get_conversation`
   - `send_telegram_reply`
   - `send_telegram_message`
   - `release_messages`

After the connector is saved, finish allowlist and routine setup in [deployment.md](deployment.md). Then send the Telegram bot a private message.

## Local development

Python 3.12 and Postgres are enough for tests. Start Postgres, then:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
pytest
```

Tests expect Postgres at `127.0.0.1:5432` with user `tg`, password `tg`, and database `tg_grok_test`. Override with `TEST_POSTGRES_ADMIN_URL` and `TEST_DATABASE_URL` if needed.

GitHub Actions runs the same test suite on push and pull request. See [.github/workflows/tests.yml](.github/workflows/tests.yml). Production deploys use [.github/workflows/deploy-production.yml](.github/workflows/deploy-production.yml).

## License

This project is licensed under the [MIT License](LICENSE).
