#!/usr/bin/env python3
"""Unit tests for Grok Build / Cursor chat-recall sync, denoise, dedup, and FTS5."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import recall  # noqa: E402


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _build_session_sqlite(path: Path, blobs: list[tuple[str, object]], listing: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE ItemTable (key TEXT UNIQUE, value BLOB)")
    conn.execute("CREATE TABLE cursorDiskKV (key TEXT UNIQUE, value BLOB)")
    if listing is not None:
        conn.execute(
            "INSERT INTO ItemTable(key, value) VALUES (?, ?)",
            ("agentHost:listingProjection", json.dumps(listing, ensure_ascii=False).encode("utf-8")),
        )
    manifest = {"blobIds": [f"agentKv:blob:{blob_id}" for blob_id, _ in blobs]}
    conn.execute(
        "INSERT INTO ItemTable(key, value) VALUES (?, ?)",
        ("agentHost:sessionManifest", json.dumps(manifest).encode("utf-8")),
    )
    for blob_id, payload in blobs:
        if isinstance(payload, (bytes, bytearray)):
            value = bytes(payload)
        else:
            value = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn.execute(
            "INSERT INTO cursorDiskKV(key, value) VALUES (?, ?)",
            (f"agentKv:blob:{blob_id}", value),
        )
    conn.commit()
    conn.close()


class GrokBuildSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.grok_sessions = self.tmp / "grok-sessions"
        self.cursor_projects = self.tmp / "cursor-projects"
        self.db_path = self.tmp / "recall.db"
        self.grok_sessions.mkdir()
        self.cursor_projects.mkdir()
        self._old_env = {
            key: os.environ.get(key)
            for key in (
                "CHAT_RECALL_GROK_SESSIONS_DIR",
                "CHAT_RECALL_CURSOR_PROJECTS_DIR",
                "CHAT_RECALL_ANTIGRAVITY_HOME",
                "CHAT_RECALL_CLAUDE_PROJECTS_DIR",
                "CHAT_RECALL_CODEX_SESSIONS_DIR",
                "CHAT_RECALL_AGENTS_MEMORY_DIR",
                "CHAT_RECALL_MEMORY_DIRS",
                "CHAT_RECALL_METABOT_HOME",
                "CHAT_RECALL_DB",
            )
        }
        empty = self.tmp / "empty"
        empty.mkdir()
        os.environ["CHAT_RECALL_GROK_SESSIONS_DIR"] = str(self.grok_sessions)
        os.environ["CHAT_RECALL_CURSOR_PROJECTS_DIR"] = str(self.cursor_projects)
        os.environ["CHAT_RECALL_ANTIGRAVITY_HOME"] = str(empty / "ag")
        os.environ["CHAT_RECALL_CLAUDE_PROJECTS_DIR"] = str(empty / "claude")
        os.environ["CHAT_RECALL_CODEX_SESSIONS_DIR"] = str(empty / "codex")
        os.environ["CHAT_RECALL_AGENTS_MEMORY_DIR"] = str(empty / "memory")
        os.environ["CHAT_RECALL_MEMORY_DIRS"] = ""
        os.environ["CHAT_RECALL_METABOT_HOME"] = str(empty / "metabot")
        os.environ["CHAT_RECALL_DB"] = str(self.db_path)

    def tearDown(self) -> None:
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _sync(self, force: bool = False) -> dict:
        conn = recall.init_db(str(self.db_path))
        try:
            with conn:
                stats = recall.sync_grok_build(conn, force=force)
            return stats
        finally:
            conn.close()

    def _messages(self, conv_id: str | None = None) -> list[tuple]:
        conn = sqlite3.connect(self.db_path)
        try:
            if conv_id is None:
                rows = conn.execute(
                    "SELECT conv_id, title, role, step_index, content, source FROM messages "
                    "WHERE source = 'grok_build' ORDER BY conv_id, step_index"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT conv_id, title, role, step_index, content, source FROM messages "
                    "WHERE source = 'grok_build' AND conv_id = ? ORDER BY step_index",
                    (conv_id,),
                ).fetchall()
            return rows
        finally:
            conn.close()

    def test_sqlite_session_indexes_user_and_assistant_text(self) -> None:
        session_id = "sess-sqlite-only"
        session_dir = self.grok_sessions / session_id
        user_blob = _sha("user")
        assistant_blob = _sha("assistant")
        _write_json(
            session_dir / "meta.json",
            {
                "schemaVersion": 1,
                "sessionId": session_id,
                "origin": "grok",
                "createdAtMs": 1766400000000,
                "updatedAtMs": 1766403600000,
                "title": "检索方案讨论",
                "isArchived": False,
                "pinnedAtMs": 0,
                "marksAtMs": 0,
                "workspacePaths": ["/Users/aaron/Projects/SymHost"],
                "latestRootBlobIdHex": assistant_blob,
            },
        )
        before_hash = None
        _build_session_sqlite(
            session_dir / "session.sqlite",
            [
                (
                    user_blob,
                    {
                        "role": "user",
                        "content": "<user_query>\n如何给 chat-recall 接入 Grok Build？\n</user_query>",
                    },
                ),
                (
                    assistant_blob,
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "text", "text": "可以新增 sync_grok_build 并写入 FTS5。"},
                            {"type": "tool-call", "name": "Read", "arguments": {"path": "recall.py"}},
                        ],
                    },
                ),
                (_sha("system"), {"role": "system", "content": "you are a helpful assistant"}),
                (_sha("tool"), {"role": "tool", "content": [{"type": "tool-result", "text": "secret"}]}),
                (_sha("binary"), b"\x00\x01protobuf-not-json"),
                (_sha("other"), {"title": "not a message", "isArchived": False}),
            ],
            listing={"title": "检索方案讨论", "isArchived": False, "pinnedAtMs": 0, "updatedAtMs": 1766403600000},
        )
        sqlite_path = session_dir / "session.sqlite"
        before_hash = hashlib.sha256(sqlite_path.read_bytes()).hexdigest()

        stats = self._sync()
        self.assertEqual(stats["files_checked"], 1)
        self.assertEqual(stats["msgs_added"], 2)
        rows = self._messages(session_id)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][2], "user")
        self.assertIn("如何给 chat-recall 接入 Grok Build？", rows[0][4])
        self.assertNotIn("<user_query>", rows[0][4])
        self.assertEqual(rows[1][2], "assistant")
        self.assertIn("sync_grok_build", rows[1][4])
        self.assertNotIn("tool-call", rows[1][4])
        self.assertIn("[SymHost]", rows[0][1])
        self.assertIn("检索方案讨论", rows[0][1])
        after_hash = hashlib.sha256(sqlite_path.read_bytes()).hexdigest()
        self.assertEqual(before_hash, after_hash)

    def test_jsonl_preferred_over_sqlite_and_deduped(self) -> None:
        session_id = "sess-both-stores"
        session_dir = self.grok_sessions / session_id
        _write_json(
            session_dir / "meta.json",
            {
                "schemaVersion": 1,
                "sessionId": session_id,
                "createdAtMs": 1766400000000,
                "updatedAtMs": 1766403600000,
                "title": "JSONL 优先会话",
                "workspacePaths": ["/tmp/demo-workspace"],
            },
        )
        _build_session_sqlite(
            session_dir / "session.sqlite",
            [
                (_sha("sqlite-user"), {"role": "user", "content": "这条 sqlite 文本不应被索引 SQLITE_ONLY_MARKER"}),
                (
                    _sha("sqlite-assistant"),
                    {"role": "assistant", "content": [{"type": "text", "text": "sqlite assistant"}]},
                ),
            ],
        )
        jsonl_path = (
            self.cursor_projects
            / "demo-workspace"
            / "agent-transcripts"
            / session_id
            / f"{session_id}.jsonl"
        )
        _write_jsonl(
            jsonl_path,
            [
                {
                    "role": "user",
                    "message": {
                        "content": [
                            {
                                "type": "text",
                                "text": "<system_reminder>ignore this</system_reminder>\n请按 JSONL 顺序索引 JSONL_PREFERRED_MARKER",
                            }
                        ]
                    },
                },
                {
                    "role": "assistant",
                    "message": {
                        "content": [
                            {"type": "text", "text": "已按 JSONL 顺序写入索引。"},
                            {"type": "tool_use", "name": "Grep", "input": {"pattern": "x"}},
                        ]
                    },
                },
            ],
        )

        stats = self._sync()
        self.assertEqual(stats["files_checked"], 1)
        rows = self._messages(session_id)
        self.assertEqual(len(rows), 2)
        joined = "\n".join(row[4] for row in rows)
        self.assertIn("JSONL_PREFERRED_MARKER", joined)
        self.assertNotIn("SQLITE_ONLY_MARKER", joined)
        self.assertNotIn("ignore this", joined)
        self.assertNotIn("tool_use", joined)
        self.assertEqual(rows[0][1], "[demo-workspace] JSONL 优先会话")
        conv_ids = {row[0] for row in self._messages()}
        self.assertEqual(conv_ids, {session_id})

    def test_flat_jsonl_transcript_is_discovered(self) -> None:
        session_id = "sess-flat-jsonl"
        jsonl_path = self.cursor_projects / "flat-proj" / "agent-transcripts" / f"{session_id}.jsonl"
        _write_jsonl(
            jsonl_path,
            [
                {
                    "role": "user",
                    "message": {"content": [{"type": "text", "text": "扁平 jsonl 路径也能检索 FLAT_JSONL_HIT"}]},
                },
                {
                    "role": "assistant",
                    "message": {"content": [{"type": "text", "text": "已经收录扁平 transcript。"}]},
                },
            ],
        )
        stats = self._sync()
        self.assertEqual(stats["msgs_added"], 2)
        rows = self._messages(session_id)
        self.assertEqual(rows[0][4], "扁平 jsonl 路径也能检索 FLAT_JSONL_HIT")

    def test_cjk_fts5_search_hits_grok_build(self) -> None:
        session_id = "sess-cjk"
        session_dir = self.grok_sessions / session_id
        _write_json(
            session_dir / "meta.json",
            {
                "sessionId": session_id,
                "title": "记忆检索",
                "createdAtMs": 1766400000000,
                "updatedAtMs": 1766400000000,
                "workspacePaths": ["/tmp/recall-lab"],
            },
        )
        _build_session_sqlite(
            session_dir / "session.sqlite",
            [
                (_sha("cjk-user"), {"role": "user", "content": "上次怎么修的毫秒级记忆检索？"}),
                (
                    _sha("cjk-assistant"),
                    {"role": "assistant", "content": "用 SQLite FTS5 和 CJK Bigram 做倒排。"},
                ),
            ],
        )
        self._sync()
        conn = sqlite3.connect(self.db_path)
        try:
            fts_expr, exact_terms = recall.build_fts_query("记忆检索")
            rows = conn.execute(
                """
                SELECT m.content, m.title
                FROM messages_fts
                JOIN messages m ON m.id = messages_fts.rowid
                WHERE messages_fts MATCH ? AND m.source = 'grok_build'
                """,
                (fts_expr,),
            ).fetchall()
        finally:
            conn.close()
        self.assertTrue(rows)
        haystack = "\n".join(f"{title}\n{content}" for content, title in rows)
        self.assertTrue(all(term.lower() in haystack.lower() for term in exact_terms))
        self.assertIn("毫秒级记忆检索", haystack)

        hits = recall.run_search(
            str(self.db_path),
            "CJK Bigram",
            source="cursor",
            as_json=True,
            auto_sync=False,
        )
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source"], "grok_build")
        self.assertIn("CJK Bigram", hits[0]["snippet"])

    def test_incremental_skip_and_prune(self) -> None:
        session_id = "sess-prune"
        session_dir = self.grok_sessions / session_id
        _write_json(session_dir / "meta.json", {"sessionId": session_id, "title": "待删除"})
        _build_session_sqlite(
            session_dir / "session.sqlite",
            [(_sha("prune-user"), {"role": "user", "content": "这条会话稍后会被删掉 PRUNE_ME"})],
        )
        first = self._sync()
        self.assertEqual(first["files_updated"], 1)
        second = self._sync()
        self.assertEqual(second["files_checked"], 1)
        self.assertEqual(second["files_updated"], 0)
        self.assertEqual(second["msgs_added"], 0)

        for child in session_dir.iterdir():
            child.unlink()
        session_dir.rmdir()
        third = self._sync()
        self.assertEqual(third["files_checked"], 0)
        self.assertEqual(self._messages(), [])

    def test_run_sync_includes_grok_build_and_preserves_claude(self) -> None:
        claude_dir = Path(os.environ["CHAT_RECALL_CLAUDE_PROJECTS_DIR"])
        claude_file = claude_dir / "demo-proj" / "claude-sess.jsonl"
        _write_jsonl(
            claude_file,
            [
                {
                    "type": "user",
                    "sessionId": "claude-sess",
                    "timestamp": "2026-12-23T01:00:00Z",
                    "message": {"role": "user", "content": "Claude 旧采集器仍应工作 CLAUDE_KEEP_MARKER"},
                }
            ],
        )
        session_id = "sess-run-sync"
        _write_jsonl(
            self.cursor_projects / "ws" / "agent-transcripts" / f"{session_id}.jsonl",
            [
                {
                    "role": "user",
                    "message": {"content": [{"type": "text", "text": "Grok 会话进入全量 sync GROK_SYNC_MARKER"}]},
                }
            ],
        )
        summary = recall.run_sync(str(self.db_path), force=True, quiet=True)
        self.assertIn("grok_build", summary)
        self.assertGreaterEqual(summary["grok_build"]["msgs_added"], 1)
        self.assertGreaterEqual(summary["claude_code"]["msgs_added"], 1)
        conn = sqlite3.connect(self.db_path)
        try:
            sources = {
                row[0]
                for row in conn.execute("SELECT DISTINCT source FROM messages").fetchall()
            }
            grok_text = " ".join(
                row[0]
                for row in conn.execute(
                    "SELECT content FROM messages WHERE source = 'grok_build'"
                ).fetchall()
            )
            claude_text = " ".join(
                row[0]
                for row in conn.execute(
                    "SELECT content FROM messages WHERE source = 'claude_code'"
                ).fetchall()
            )
        finally:
            conn.close()
        self.assertIn("grok_build", sources)
        self.assertIn("claude_code", sources)
        self.assertIn("GROK_SYNC_MARKER", grok_text)
        self.assertIn("CLAUDE_KEEP_MARKER", claude_text)

    def test_clean_grok_dialogue_text_strips_wrappers(self) -> None:
        raw = (
            "<system_reminder>内部提示不要入库</system_reminder>\n"
            "<user_query>\n真正的用户原话 KEEP_USER_QUERY\n</user_query>"
        )
        cleaned = recall.clean_grok_dialogue_text(raw)
        self.assertIn("KEEP_USER_QUERY", cleaned)
        self.assertNotIn("内部提示不要入库", cleaned)
        self.assertNotIn("<user_query>", cleaned)


if __name__ == "__main__":
    unittest.main()
