# Learning Space

[![CI](https://github.com/ycl-berserk/learning-space/actions/workflows/ci.yml/badge.svg)](https://github.com/ycl-berserk/learning-space/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://www.postgresql.org/)

**A local-first learning workspace that turns LLM chat logs into a searchable, annotatable, and reviewable course knowledge base.**

Learning Space imports conversations from ChatGPT, DeepSeek, Codex, OpenCode, and Qoder, organizes them by course, and turns them into a personal study system: hybrid search, annotations, spaced repetition, quiz-based mastery tracking, and a read-only Text2SQL interface with hard guardrails.

| Dashboard | Mobile |
|---|---|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Mobile](docs/screenshots/mobile.png) |

## Why

A lot of learning now happens inside chat logs, but those logs are ephemeral: hard to search, hard to annotate, hard to review. Learning Space treats them as first-class course material and stores everything in PostgreSQL instead of a proprietary cloud.

- **Local-first** — data stays on your machine by default; the desktop build ships a trimmed PostgreSQL 16 sidecar.
- **Database-first** — permissions, visibility, and consistency are enforced in SQL, not only in the application layer.
- **Agent-ready** — a read-only MCP server and a guarded Text2SQL path let an LLM query study data without giving it write access.

## Features

- **Import** — ChatGPT / DeepSeek / Codex / OpenCode / Qoder exports, a browser extension, CLI, and `/api/ingest`.
- **Organize** — courses, sources, conversations, messages, tags, knowledge points, annotations, and groups.
- **Search** — `pg_trgm` lexical candidates plus pgvector HNSW semantic candidates, fused with reciprocal rank fusion (RRF); includes a Recall@K / MRR evaluation script.
- **Review** — FSRS scheduling with row locks and idempotent review events; quiz-based mastery updates (`0.6 × old + 0.4 × new`).
- **Mistake book** — `/error-book` groups unresolved questions, marked AI mistakes, low quiz scores, and review lapses by knowledge point with weighted priority; mark understood, create a review card, or jump back to the source message.
- **Knowledge nebula** — per-course star map at `/courses/{id}/nebula`: each knowledge point is a star whose brightness is your quiz mastery; links come from shared conversations, shared tags, or the tag prerequisite graph; views for tag clusters and weak points.
- **Ask your data** — natural language → SQL with four gates: AST whitelist, `EXPLAIN` cost cap, read-only role, and row-level visibility. Unsafe queries are rejected, not "best effort".
- **Agent interface** — read-only MCP stdio server; an explicit `annotate` scope is required for writes.
- **Desktop** — Tauri v2 app with local/server spaces and Windows NSIS / macOS DMG builds.
- **Groups** — share courses, conversations, or knowledge points with `read` / `comment` scopes; group mastery view suppresses small samples; group discussions and a shared group AI session keep Q&A visible to the whole group.
- **Manage** — delete course conversations, render LaTeX in messages, and reschedule early reviews without duplicating the queue.

## Architecture

```mermaid
flowchart LR
  A[ChatGPT / DeepSeek / Codex / OpenCode / Qoder] --> B[Importers / Extension / CLI]
  B --> C[FastAPI app]
  C --> D[(PostgreSQL 16 + pgvector)]
  C --> E[Text2SQL guard<br/>sqlglot AST + EXPLAIN + read-only role]
  C --> F[MCP server]
  C --> G[Tauri desktop]
  D --> H[Hybrid retrieval<br/>pg_trgm + HNSW + RRF]
```

## Design highlights

### 1. Database-first, not ORM-first

28 tables, 23 `security_barrier` views, 21 triggers, 22 functions, 86 indexes, and 16 numbered migrations. All application SQL is parameterized. Visibility is implemented once in `SECURITY DEFINER` functions and reused by application queries and Text2SQL views.

### 2. Text2SQL with guardrails

The LLM is allowed to propose SQL, not to execute arbitrary SQL. Every query passes:

1. `sqlglot` AST whitelist — one `SELECT` / `WITH`, no DML, no table functions, no locks, no dangerous functions;
2. `EXPLAIN` cost cap (default 2M) — rejects cartesian products before execution;
3. a read-only `t2s_reader` role, read-only transaction, and 3-second statement timeout;
4. row-level visibility through `app.user_id`.

Evaluation: 100% of generated SQL is syntactically valid, 12/12 unsafe queries blocked; mock-provider accuracy is 17/30 (56.7%), and `TEXT2SQL_MODE=llm` is configurable. The point is not that the model is perfect — the point is that bad SQL cannot hurt the database.

### 3. Hybrid retrieval

`pg_trgm` handles Chinese substring search; `vector(1536)` + HNSW handles semantic recall; RRF fuses the two rankings. `scripts/evaluate_retrieval.py` reports Recall@K and MRR.

### 4. Review and mastery

FSRS intervals are computed under `SELECT ... FOR UPDATE`; review events are idempotent. Mastery is updated only by quiz scoring, never by passive reading.

### 5. Local-first desktop

Tauri v2 plus a trimmed PostgreSQL 16 sidecar. Two spaces: local (offline, data stays on device) and server (same features as the web app). Local data is never uploaded automatically.

## Quickstart

### Docker Compose (recommended)

```bash
git clone https://github.com/ycl-berserk/learning-space.git
cd learning-space
docker compose up -d --build
# open http://127.0.0.1:8000
```

### Local development

```bash
docker compose up -d db
uv sync
uv run python scripts/init_db.py --reset
uv run python scripts/seed_demo.py
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Demo accounts (seeded only for local demos; change them before any deployment):

| Account | Password | Role |
|---|---|---|
| `alice` | `Alice123!` | student; owner of 5 courses |
| `bob` | `Bob123!` | student; viewer/editor |
| `admin` | `Admin123!` | admin; users, stats, audit, DB observability |

## Testing and evaluation

```bash
# 492 pytest tests (unit + integration)
uv run pytest

# 44/44 database acceptance checks
uv run python scripts/verify.py --json data/verification/report.json

# 15 Playwright E2E tests (start the app first)
npm run e2e

# Retrieval: Recall@K / MRR
uv run python scripts/evaluate_retrieval.py --user alice --k 10

# Text2SQL gold evaluation
uv run python scripts/eval_text2sql.py
```

CI runs lint, type checks, unit/integration tests, and E2E. [`docs/sql-showcase.md`](docs/sql-showcase.md) contains 23 real SQL snippets with execution plans and outputs.

## Project structure

```text
app/            FastAPI app, services, MCP server, CLI
sql/            schema, views, roles, 16 migrations
scripts/        init, seed, verify, evaluation, backup, migration
tests/          unit + integration tests
desktop/        Tauri v2 desktop shell
extension/      MV3 browser extension
docs/           design, SQL showcase, deployment, packaging
```

## Docs

- [Design](docs/design.md)
- [SQL showcase](docs/sql-showcase.md)
- [Requirements](docs/requirements.md)
- [Deployment](docs/deployment.md)
- [Desktop packaging](docs/desktop-packaging.md)
- [Student guide](docs/student-guide.md)

## Limitations

- Single-node course project; no distributed deployment or high-concurrency load test.
- Chinese lexical search uses `pg_trgm` + `ILIKE`; with 420 demo messages the planner may choose a sequential scan (index behavior is verified with `SET enable_seqscan = off`).
- Vector search requires `EMBEDDING_API_KEY`; without it, the app falls back to lexical search.
- macOS builds are CI-smoke-tested, not manually verified on real hardware; packages are unsigned.

## 中文简介

学习空间把与大模型的聊天记录变成可检索、可批注、可复习的课程资料库。它以 PostgreSQL 16 + pgvector 为核心，提供 Text2SQL 四道守卫、混合检索、FSRS 复习、知识点掌握度、群组共享与组内讨论/群内 AI、只读 MCP server 和 Tauri 桌面端。项目强调“数据库层保证正确性”：不把安全寄托在提示词上，而是用 AST 白名单、只读角色、`EXPLAIN` 预检和行级可见性把危险 SQL 拦在执行之前。

## Contributing

Issues and pull requests are welcome. For larger changes, open an issue first so we can discuss the design and the evaluation plan.

## License

MIT. See [LICENSE](LICENSE).
