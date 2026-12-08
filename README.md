# Enterprise AI Knowledge & Workflow Agent

Production-style Python application for grounded enterprise document
question-answering and controlled workflow actions.

## Current Status

Phases 1–8 provide the FastAPI and SQLAlchemy foundation, authenticated
conversations, document ingestion, pgvector-backed retrieval, source citations,
grounded answer generation, a controlled LangGraph workflow, ticket
authorization, persistent human approval for ticket closure, offline RAG
evaluation, structured observability, and Docker/CI setup.

The Streamlit frontend provides login, chat, document management for authorized
roles, ticket workflows, and approval review.

## Architecture

```mermaid
flowchart LR
    U[Authenticated User] --> API[FastAPI]
    API --> OBS[Request Context and Structured Logs]
    API --> AUTH[JWT Authentication and Role Checks]
    API --> CHAT[Chat Service]
    CHAT --> GRAPH[Controlled LangGraph]
    GRAPH --> RETRIEVE[Existing Retrieval Service]
    RETRIEVE --> PG[(PostgreSQL and pgvector)]
    GRAPH --> TICKETS[Validated Ticket Tools]
    TICKETS --> DB[(PostgreSQL)]
    GRAPH --> LLM[OpenAI or Mock LLM]
    GRAPH --> APPROVALS[Persistent Approval Requests]
    APPROVALS --> REVIEWER[Authorized Human Reviewer]
    REVIEWER --> TICKETS
    DOCS[Document Upload] --> LOAD[Validate, Extract, Chunk]
    LOAD --> EMBED[Embedding Service]
    EMBED --> PG
```

## Implemented Technology

- Python 3.12+
- FastAPI and Pydantic
- PostgreSQL and pgvector
- SQLAlchemy and Alembic
- OpenAI API
- LangGraph
- PyJWT and Argon2 password hashing
- pypdf and python-docx
- Docker Compose with PostgreSQL and pgvector
- Streamlit frontend with a reusable authenticated API client
- GitHub Actions
- pytest and Ruff

## Local Setup

Recommended local setup (Docker Compose starts PostgreSQL, applies migrations,
and then starts the API):

```bash
cp -n .env.example .env
# Replace the local database password before using shared environments.
docker compose up --build
```

Create `.env` only once; if it already exists, preserve it and merge any
required settings rather than overwriting local credentials.

The API documentation is available at `http://localhost:8000/docs`. To stop
the services without deleting the database or uploaded documents, run
`docker compose down`.

In another terminal, launch the frontend:

```bash
python -m venv .venv-frontend
source .venv-frontend/bin/activate
pip install -r frontend/requirements.txt
export BACKEND_URL=http://localhost:8000
streamlit run frontend/app.py
```

Open the Streamlit URL it prints (typically `http://localhost:8501`) and sign
in with a user provisioned through `enterprise-ai-create-user`. The frontend
keeps the bearer token only in Streamlit's current server-side session state;
it does not write credentials or tokens to browser storage or a local file.
Use HTTPS for the backend URL when connecting across an untrusted network.

To run the API directly on the host instead, install the project, start a
PostgreSQL/pgvector database, set `DATABASE_URL` in `.env`, apply migrations,
and run `make run`:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[test,dev]"
cp -n .env.example .env
alembic upgrade head
make run
```

The Compose file uses a named persistent volume for PostgreSQL and another for
uploaded documents. The example database password is only a local placeholder;
use a strong URL-safe password and keep real credentials out of source control.
For production, also set a persistent `AUTH_SECRET_KEY` and `OPENAI_API_KEY`
through the deployment's secret manager.

## Verification

```bash
pytest
ruff check .
ruff format --check .
git diff --check
python -m evals.run_rag_eval
curl http://localhost:8000/api/v1/health
curl http://localhost:8000/api/v1/ready
```

## Database Setup

The PostgreSQL database is managed through SQLAlchemy and Alembic. The Compose
setup uses the `pgvector/pgvector:pg16` image; the API waits for PostgreSQL's
health check and runs `alembic upgrade head` before serving requests.

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe schema change"
```

PostgreSQL integration tests are optional in the default SQLite-oriented test
suite. To run them, point `PGVECTOR_TEST_DATABASE_URL` and
`APPROVAL_TEST_DATABASE_URL` at a disposable PostgreSQL database with pgvector
enabled, then run:

```bash
pytest tests/integration/test_pgvector.py tests/integration/test_approval_postgres.py
```

## Document Ingestion and RAG

Apply migrations before starting the API:

```bash
alembic upgrade head
make run
```

On an existing database, migration `20261208_0002` adds the managed upload
storage path and `20261208_0003` adds password hashes and approval requests.
These migrations do not change the embedding dimension:
`DocumentChunks.embedding` remains `VECTOR(1536)`, matching
`text-embedding-3-small`.

Create a local user after applying migrations. The command prompts for a
password and creates or updates the named user. Roles are `employee`
(default), `support`, `approver`, and `admin`.

```bash
enterprise-ai-create-user alice@example.com "Alice Example" --role admin
```

In deployments outside development, set `AUTH_SECRET_KEY` to a securely
generated value of at least 32 characters before starting the API. For example,
generate one locally with `python -c 'import secrets; print(secrets.token_urlsafe(48))'`
and store it in the deployment's secret manager or untracked `.env` file. Do not
commit secrets. Development mode can generate a process-local signing key when
the variable is blank; tokens issued that way stop working after an app restart.

Obtain a bearer token using the OAuth2 password form. The username is the
provisioned user's email:

```bash
TOKEN=$(curl -sS -X POST http://localhost:8000/api/v1/auth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "username=alice@example.com" \
  --data-urlencode "password=<password>" | python -c \
  'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl http://localhost:8000/api/v1/auth/me \
  -H "Authorization: Bearer $TOKEN"
```

Supported roles:

| Role | Permissions |
| --- | --- |
| `employee` | Authenticated chat, accessible document listing, ticket creation and own-ticket status, own approval requests |
| `support` | Employee permissions, document upload/ingestion/deletion, and ticket status across users |
| `approver` | Employee permissions and review of eligible approval requests |
| `admin` | Support permissions and approval review |

Document upload, re-ingestion, and deletion require `support` or `admin`.
Company document retrieval continues to apply the existing access-scope filters.

Upload and ingest a supported PDF, DOCX, TXT, or Markdown file as a document
manager:

```bash
curl -X POST http://localhost:8000/api/v1/documents/upload \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@company-policy.pdf" \
  -F "access_scope=employee"
```

Uploads are validated and ingested synchronously. To retry ingestion for a
stored document, send its ID:

```bash
curl -X POST http://localhost:8000/api/v1/documents/ingest \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"document_id":"<document-uuid>"}'
```

To replace a document's contents while keeping its document ID, include
`document_id` as another multipart form field with the upload:

```bash
curl -X POST http://localhost:8000/api/v1/documents/upload \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@updated-policy.pdf" \
  -F "document_id=<document-uuid>" \
  -F "access_scope=employee"
```

The chat endpoint retrieves accessible document chunks before generating
company-knowledge answers:

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"conversation_id":null,"message":"What does the travel policy say?"}'
```

Set `MOCK_LLM=false` and `OPENAI_API_KEY` for OpenAI chat and embeddings.
Mock embeddings are deterministic lexical vectors for local tests and demos;
they are not suitable for production semantic retrieval. Production vector
search requires PostgreSQL with the pgvector extension; SQLite is used only
for tests and does not implement vector similarity search.

Current retrieval and document-listing filters expose only `public` and
`employee` document scopes to authenticated users. `department` and
`restricted` documents are excluded; department-aware access has not been
implemented. Uploaded source files are stored under `DOCUMENT_STORAGE_PATH`
(default `data/uploads`); deploy this directory on persistent protected
storage.

## LangGraph Agent (Phases 6–7)

The existing `/api/v1/chat` endpoint invokes one bounded LangGraph workflow.
Intent routing is deterministic; the LLM generates general or grounded policy
answers but never selects arbitrary Python functions. The graph exposes only
three validated tools: `search_company_policy`, `create_support_ticket`, and
`get_ticket_status`. Policy search delegates to the existing retrieval service
and returns source citations. Ticket creation writes through the existing
ticket repository and records an audit event. Ticket status is read from the
repository and is not inferred by the model.

To create a ticket, include explicit fields in the chat message:

```text
Create a support ticket
Title: VPN access issue
Description: VPN client fails to connect for remote workers.
Priority: high
```

Ticket priorities are `low`, `medium`, `high`, or `urgent`. To look up a
ticket, include its ID, for example: `Check status of ticket TKT-ABC123`.
Ticket creation associates the ticket with the authenticated user. Employees
can inspect only their own tickets; `support` and `admin` can inspect tickets
across users. The chat API derives identity from the validated bearer token,
never from a request-body user ID.

### Persistent approval flow (Phase 7)

The only allowlisted approval action is `close_support_ticket`. A close request
through chat creates a persistent pending request and does not change the
ticket. An `approver` or `admin` other than the requester may approve or reject
it. Approval revalidates the action against the database, closes the ticket,
and records the approval and execution audit events in the same transaction.
Duplicate approval/execution requests conflict; expired requests cannot execute.
The user's chat message (including "I approve") is never an approval.

Create, inspect, approve, or reject an approval request:

```bash
curl -X POST http://localhost:8000/api/v1/approvals \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"requested_action":"close_support_ticket","ticket_id":"TKT-ABC123"}'

curl http://localhost:8000/api/v1/approvals/<approval-id> \
  -H "Authorization: Bearer $TOKEN"

curl -X POST http://localhost:8000/api/v1/approvals/<approval-id>/approve \
  -H "Authorization: Bearer <approver-token>"

curl -X POST http://localhost:8000/api/v1/approvals/<approval-id>/reject \
  -H "Authorization: Bearer <approver-token>"

curl http://localhost:8000/api/v1/approvals \
  -H "Authorization: Bearer <token>"
```

`POST /api/v1/auth/token` issues short-lived HS256 bearer tokens, and
`GET /api/v1/auth/me` returns the authenticated profile. Chat, document
listing, and approval endpoints require authentication. User provisioning is
an administrative CLI operation rather than a public registration API.
`GET /api/v1/approvals` returns the caller's own requests; approvers and admins
also see pending requests they may review. The frontend hides review controls
for an approver's own request, and the backend independently rejects
self-approval and self-rejection.

Known limitations: there is no SSO, MFA, refresh-token or password-reset flow,
login rate limiting, or UI for user/approval management. Approval expiry is
evaluated when an approval is retrieved or reviewed, not by a background
scheduler. SQLite is intended for tests; production approval execution should
use PostgreSQL transaction locking. Only ticket closure is implemented as an
approvable action; other sensitive actions are rejected without execution.

## RAG Evaluation (Phase 8)

Run the standalone synthetic evaluation separately from unit tests:

```bash
python -m evals.run_rag_eval
```

The dataset has 6 company-policy questions and 8 synthetic passages. It
includes answerable and unanswerable questions, a question needing multiple
passages, a similar but irrelevant passage, and a misleading assumption. The
offline mock-mode run at `k=5` produced:

| Metric | Result |
| --- | ---: |
| Recall@5 on answerable queries | 1.0000 |
| Precision@5 across all queries | 0.1667 |
| Citation precision | 0.8333 |
| Citation recall | 1.0000 |
| Expected-fact evidence coverage | 1.0000 |
| Exact expected-fact recall | 0.0000 |
| Unanswerable abstention accuracy | 0.5000 |
| Answerability accuracy | 0.8333 |
| Groundedness of matched expected facts | Not measurable (no matched generated claims) |

These are deterministic synthetic/mock results, not a production-model quality
score. Exact expected-fact matching is a conservative phrase-match proxy, not a
semantic judge. The low precision and abstention result expose a false-positive
retrieval on a similar policy passage; mock responses did not produce expected
answer facts, so answer correctness and semantic groundedness remain unmeasured.
Use `--live-llm` only with configured credentials to evaluate live embeddings
and completions; live-model results are not part of the checked-in metrics.

## Observability and Health (Phase 8)

HTTP requests receive a validated or generated `X-Request-ID`, echoed in the
response. JSON logs include request ID, authenticated user ID when available,
conversation ID, intent/route, status, duration, retrieval/LLM/tool timing,
available token counts, and approval outcomes. The formatter uses an allowlist
of structured fields and does not include credentials, prompts, or retrieved
document contents. Exceptions are summarized by type rather than exposing
stack traces to API logs.

`GET /api/v1/health` is the liveness endpoint. `GET /api/v1/ready` checks the
database and returns HTTP 503 when it is unavailable. The Compose health check
uses readiness.

## Environment Variables

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy database connection |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` | Compose PostgreSQL database and local port |
| `OPENAI_API_KEY` | OpenAI API key; not needed in mock mode |
| `OPENAI_MODEL`, `EMBEDDING_MODEL` | Chat and embedding models |
| `MOCK_LLM` | Use deterministic local/mock behavior (`true` by default) |
| `AUTH_SECRET_KEY` | JWT signing secret; set persistently outside development |
| `AUTH_ACCESS_TOKEN_MINUTES` | Access-token lifetime |
| `APPROVAL_EXPIRATION_MINUTES` | Pending approval lifetime |
| `API_HOST`, `API_PORT` | API bind address and port |
| `LOG_LEVEL` | Application log level |
| `DOCUMENT_STORAGE_PATH` | Protected persistent upload storage |
| `MAX_DOCUMENT_SIZE_BYTES` | Upload size limit |
| `CHUNK_SIZE`, `CHUNK_OVERLAP` | Document chunking parameters |
| `RAG_TOP_K`, `RAG_SIMILARITY_THRESHOLD` | Retrieval settings |
| `ENVIRONMENT` | Runtime environment (`development` enables local auth-secret fallback) |

See [.env.example](./.env.example) for local defaults. Do not copy real
credentials into the repository or Docker image.

## Docker and Deployment (Phase 8)

Docker Compose starts the API and PostgreSQL with pgvector. It runs migrations
before the API and persists both database data and uploads in named volumes.
The Docker build excludes local `.env` files; secrets are provided at runtime.
For a local user-provisioning example, after the services are healthy:

```bash
docker compose exec api enterprise-ai-create-user alice@example.com \
  "Alice Example" --role admin
```

For deployment, build the Docker image, provide database/API secrets through a
secret manager, use a persistent PostgreSQL volume or managed PostgreSQL with
pgvector, protect upload storage, and terminate TLS at a trusted reverse proxy.
Set a stable `AUTH_SECRET_KEY`, disable mock LLM mode when using a configured
provider, restrict database/network access, and establish backups and
monitoring before exposing the service. The included Compose file is intended
for local development, not as a hardened production orchestrator.

## CI

`.github/workflows/ci.yml` installs the project, runs Ruff lint and format
checks, runs the test suite, and runs the offline evaluation without an API
key. Its PostgreSQL integration job is opt-in: set the repository variable
`RUN_POSTGRES_INTEGRATION` to `true` and configure the GitHub secret
`CI_POSTGRES_PASSWORD` with a URL-safe value. CI does not require OpenAI
credentials.

## Streamlit Frontend

The UI is kept separate from the FastAPI backend in `frontend/`. It calls the
existing authenticated API rather than querying the database directly:

- **Login:** OAuth2 password-form login and `/auth/me`; bearer token lives in
  Streamlit session state for the current browser session.
- **Chat:** displays the current session's messages, citations, source names,
  page numbers, insufficient-context notices, and approval-pending state.
- **Documents:** visible to all authenticated users for listing; upload and
  delete controls are shown only to `support` and `admin`. Upload invokes the
  existing synchronous upload-and-ingest endpoint.
- **Support tickets:** creates tickets through the existing chat agent, looks
  up status through chat, and can request ticket-closure approval through the
  approval API.
- **Approvals:** shows the current user's requests and reviewable pending
  requests. Backend role checks and the no-self-review rule remain authoritative.

Configure `BACKEND_URL` to the FastAPI origin; it defaults to
`http://localhost:8000`. Start the frontend after the backend is healthy:

```bash
pip install -r frontend/requirements.txt
BACKEND_URL=http://localhost:8000 streamlit run frontend/app.py
```

Run frontend API-client tests with `pytest tests/frontend`. Chat history in the
UI is scoped to the current Streamlit session; the backend persists messages,
but does not currently expose an endpoint to list or resume a user's past
conversations. The UI also has no user provisioning or approval administration
screen; use the documented CLI and role-protected APIs.

## Phase 8 Security Tests and Limitations

Tests cover malicious instructions in uploaded/retrieved text, user prompt
overrides, access-scope filtering, cross-user ticket access, approval bypass
attempts, tool argument validation, unknown tools, excessive tool calls, and
sensitive-content exclusion from logs. PostgreSQL-specific tests exercise
pgvector dimension/ingestion/retrieval, approval transaction rollback, and
concurrent approval attempts when a test database is available.

The evaluation data is small and synthetic; no production corpus, human
relevance judgments, semantic answer judge, or live-model score is included.
Department-specific document authorization is not implemented. Structured
logs are designed to avoid sensitive content, but deployments should still
apply access controls, retention limits, and centralized log redaction.
