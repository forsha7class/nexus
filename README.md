# NEXUS

Early Python agent architecture — a FastAPI service with an LLM planner, a read-only system tool layer behind an explicit policy, and tests.

> Work in progress: this repository is a checkpoint of the NEXUS agent foundation under `nexus/`.

## Layout

```
nexus/app/main.py            FastAPI app, logging, correlation IDs, validation errors
nexus/app/api/health.py      /health and /ready
nexus/app/api/v1/routes.py   API v1: agent execution and tool catalog/execution
nexus/app/agent/             planner, OpenAI-compatible adapter, agent service
nexus/app/tools/             read-only tools + ToolPolicy
nexus/app/core/              settings and logging
nexus/app/schemas/           request/response schemas
nexus/tests/                 Foundation, tool, API and agent tests
```

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Service identity |
| `GET` | `/health` | Health check |
| `GET` | `/ready` | Readiness check |
| `GET` | `/api/v1/` | API v1 root |
| `POST` | `/api/v1/agent/execute` | Run the agent planner/service |
| `GET` | `/api/v1/tools/catalog` | List tools allowed by the default policy |
| `POST` | `/api/v1/tools/execute` | Execute one allowed read-only tool |

Every response carries an `X-Request-ID` correlation header. Tool execution returns structured errors for disallowed tools (`403`), invalid arguments (`422`), timeouts (`504`) and output-limit / execution failures (`502`).

## Tools

The default policy exposes read-only system inspection tools: `hostname`, `uptime`, `disk_usage`, `memory_usage`, `processes` and `systemd_service_status`. Configuration is read from environment variables (see `nexus/app/core/config.py`), including `NEXUS_LLM_PROVIDER`, `NEXUS_LLM_MODEL`, `NEXUS_LLM_BASE_URL` and `NEXUS_LLM_API_KEY`.

## Run tests

From the repository root:

```bash
pip install fastapi httpx pytest
cd nexus
pytest -q
```

## Status

- Single checkpoint commit — the agent planner, tool policy and API are laid out and covered by tests, but the project is not deployed.
- No frontend and no persistent storage.
- No README existed before this one; details are taken from the source and tests.

## License

MIT — see [LICENSE](LICENSE).
