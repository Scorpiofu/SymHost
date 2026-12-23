# Architecture

Palimpsest adopts a local-first, dual-module architecture combining a zero-dependency millisecond recall engine (`chat-recall/`) with a full provenance-preserving archive and diary platform (`backend/` + `frontend/`).

## 1. Source Discovery & Optional Remote Mirroring

`palimpsest.ingest.inventory` discovers local transcript roots dynamically from `$HOME` (overridable via `.env`):

- `~/.claude/projects` (`claude`: Claude Code JSONL transcripts)
- `~/.codex/sessions` (`codex`: Codex CLI session JSONL files)
- `~/.gemini/antigravity/brain` (`antigravity`: Antigravity `transcript.jsonl` logs)
- `~/.metabot` (`metabot`: optional local bot SQLite session/activity databases)
- Optional Feishu chat archive when `PALIMPSEST_FEISHU_OWNER_OPEN_ID` / `PALIMPSEST_FEISHU_CHAT_IDS` are configured
- Optional read-only SSH mirroring across multiple machines when `PALIMPSEST_REMOTE_HOSTS` is configured (disabled by default)

Credential-like paths (`auth`, `credential`, `secret`, `token`, `node_modules`, `.git`) are excluded before file reads.

## 2. Immutable Raw Archive & Resumable Ingest

Every imported JSONL file is snapshotted into `data/raw_archive` with SHA-256 verification and `0600` file permissions. Ingest tracks `ingest_cursors` by byte offset and first-chunk digest so appended files resume incrementally while truncated or rotated files reset cleanly without duplicating existing `raw_events`. Malformed complete JSON lines are quarantined rather than crashing the pipeline; incomplete trailing lines are deferred until finished.

## 3. Conservative Authorship Normalization

Source adapters (`palimpsest/adapters/{antigravity,claude,codex,metabot,authorship}.py`) normalize raw events into `messages` while preserving original offsets, line numbers, timestamps, `Asia/Shanghai` day keys, and structural identity metadata.

Transport role `user` is never blindly trusted as human diary evidence:
- Claude `isMeta`, `isSidechain`, `agentId`, `agent-*.jsonl`, and temporary automation session directories are classified as `system` or `agent_task_brief` and excluded from diary evidence.
- Codex `session_meta`, `turn_context`, `<INSTRUCTIONS>`, `<environment_context>`, and orchestrated task prompts are excluded.
- Tool calls and outputs are classified as `tool` (`observed`), and model outputs as `assistant` (`reported`).

## 4. Dual-Track Daily Log & Grounded AI Diary

- **Deterministic Daily Log (`diary/daily_log.py`)**: Built without any LLM call. Preserves full threads, conservative statement states (`discussed`, `requested`, `decided`, `reported_completed`, `reported_failure`), and exact `[msg:<id>]` citations with read-only historical repair lineage.
- **No-Tools Prose Diary Writers (`diary/{writer,gemini_cli,claude_cli}.py`)**:
  - Disabled by default (`PALIMPSEST_MODEL_PROVIDER_ENABLED=false`), falling back to an explicitly labelled extractive preview.
  - Supports **Gemini CLI (`GeminiCliWriter`)** and **Claude Code CLI (`ClaudeCliWriter`)** in strict no-tools isolation (temporary empty working directory, slash commands/tools/plugins/MCP/session persistence disabled, automatic ephemeral conversation cleanup).
  - Sends only bounded (`<= 48 KB` upper-bound HTTP body), redacted (`diary/redaction.py`) same-day human evidence plus conservative state metadata, gated by persistent daily/monthly call and byte budgets (`diary/budget.py`).
  - Every returned paragraph must cite valid `evidence_ids` actually sent in that request; user-edited or approved drafts are protected by optimistic version checks and day-level locks.

## 5. Local Semantic Knowledge & Fast FTS5 Synergy

- **pgvector Knowledge Graph (`services/knowledge.py`)**: Uses local `intfloat/multilingual-e5-small` (384 dimensions) embeddings stored in PostgreSQL `pgvector` so private text never leaves the machine for semantic clustering, period reviews, or cited Q&A.
- **`chat-recall` FTS5 Engine (`chat-recall/recall.py`)**: Standalone Python stdlib SQLite FTS5 + CJK Bigram indexer that scans local Antigravity, Claude Code, Codex, Grok Build / Cursor, and Markdown memory directories directly (and can optionally stream clean bidirectional dialogues from Palimpsest PostgreSQL via `CHAT_RECALL_PALIMPSEST_DSN`) for sub-15ms agent memory lookups.
