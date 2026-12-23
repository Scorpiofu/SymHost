#!/usr/bin/env python3
"""Unit tests for the zero-dependency chat-recall local web viewer."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import recall  # noqa: E402
import web  # noqa: E402


XSS_PAYLOAD = '<script>alert("xss")</script><img src=x onerror=alert(1)>'


def _http(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


class RecallWebApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db_path = self.tmp / "recall.db"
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
        os.environ["CHAT_RECALL_GROK_SESSIONS_DIR"] = str(empty / "grok")
        os.environ["CHAT_RECALL_CURSOR_PROJECTS_DIR"] = str(empty / "cursor")
        os.environ["CHAT_RECALL_ANTIGRAVITY_HOME"] = str(empty / "ag")
        os.environ["CHAT_RECALL_CLAUDE_PROJECTS_DIR"] = str(empty / "claude")
        os.environ["CHAT_RECALL_CODEX_SESSIONS_DIR"] = str(empty / "codex")
        os.environ["CHAT_RECALL_AGENTS_MEMORY_DIR"] = str(empty / "memory")
        os.environ["CHAT_RECALL_MEMORY_DIRS"] = ""
        os.environ["CHAT_RECALL_METABOT_HOME"] = str(empty / "metabot")
        os.environ["CHAT_RECALL_DB"] = str(self.db_path)

        conn = recall.init_db(str(self.db_path))
        try:
            with conn:
                recall.insert_messages(
                    conn,
                    [
                        (
                            "grok_build",
                            "sess-web-1",
                            "[SymHost] 网页检索讨论",
                            "user",
                            0,
                            "2026-12-23 10:00:00",
                            "如何给 chat-recall 加上本地网页浏览器 WEB_HIT_MARKER",
                            "grok_build:sess-web-1",
                        ),
                        (
                            "grok_build",
                            "sess-web-1",
                            "[SymHost] 网页检索讨论",
                            "assistant",
                            1,
                            "2026-12-23 10:01:00",
                            "可以启动 recall web，并用 FTS5 做即时检索。",
                            "grok_build:sess-web-1",
                        ),
                        (
                            "codex",
                            "codex-web-1",
                            "[ledger] Codex 会话",
                            "user",
                            0,
                            "2026-12-22 09:00:00",
                            "Codex 旧会话不应被 grok 过滤命中 CODEX_ONLY",
                            "codex:codex-web-1",
                        ),
                        (
                            "claude_code",
                            "claude-web-1",
                            "[demo] XSS 防护",
                            "assistant",
                            0,
                            "2026-12-21 08:00:00",
                            f"助手回复里夹带了危险片段 {XSS_PAYLOAD} XSS_MARKER",
                            "claude_code:claude-web-1",
                        ),
                    ],
                )
        finally:
            conn.close()

        self.app = web.RecallWebApp(str(self.db_path))
        self.server = web.create_http_server("127.0.0.1", 0, self.app)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _json(self, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> tuple[int, dict]:
        status, _, body = _http(self.base + path, method=method, headers=headers, body=b"{}" if method == "POST" else None)
        return status, json.loads(body.decode("utf-8"))

    def test_html_index_is_served_and_escapes_in_client(self) -> None:
        status, headers, body = _http(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        html = body.decode("utf-8")
        self.assertIn("Chat Recall", html)
        self.assertIn("立即同步 (Sync)", html)
        self.assertIn("function escapeHtml", html)
        self.assertIn("仅本机", html)
        self.assertNotIn(XSS_PAYLOAD, html)
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))

    def test_stats_endpoint_counts_sources(self) -> None:
        status, payload = self._json("/api/stats")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total_messages"], 4)
        self.assertEqual(payload["total_conversations"], 3)
        by_source = {item["source"]: item for item in payload["sources"]}
        self.assertEqual(by_source["grok_build"]["messages"], 2)
        self.assertEqual(by_source["codex"]["messages"], 1)
        self.assertEqual(by_source["claude_code"]["messages"], 1)
        self.assertIn("SymHost", payload["workspaces"])
        self.assertIn("ledger", payload["workspaces"])

    def test_conversations_list_and_detail(self) -> None:
        status, payload = self._json("/api/conversations?source=grok_build")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        conv = payload["conversations"][0]
        self.assertEqual(conv["source"], "grok_build")
        self.assertEqual(conv["workspace"], "SymHost")
        self.assertEqual(conv["message_count"], 2)

        encoded = urllib.parse.quote(conv["id"], safe="")
        status, detail = self._json("/api/conversations/" + encoded)
        self.assertEqual(status, 200)
        self.assertEqual(detail["conv_id"], "sess-web-1")
        self.assertEqual(len(detail["messages"]), 2)
        self.assertEqual(detail["messages"][0]["role"], "user")
        self.assertIn("WEB_HIT_MARKER", detail["messages"][0]["content"])
        self.assertEqual(detail["messages"][1]["role"], "assistant")

        status, missing = self._json("/api/conversations/" + urllib.parse.quote("grok_build:missing", safe=""))
        self.assertEqual(status, 404)
        self.assertEqual(missing["error"], "not_found")

    def test_search_uses_fts_and_filters(self) -> None:
        status, payload = self._json("/api/search?q=" + urllib.parse.quote("网页浏览器"))
        self.assertEqual(status, 200)
        self.assertGreaterEqual(payload["hits"], 1)
        self.assertEqual(payload["results"][0]["source"], "grok_build")
        self.assertIn("WEB_HIT_MARKER", payload["results"][0]["snippet"])

        status, filtered = self._json(
            "/api/search?q=" + urllib.parse.quote("CODEX_ONLY") + "&source=grok_build"
        )
        self.assertEqual(status, 200)
        self.assertEqual(filtered["hits"], 0)

        status, role_filtered = self._json(
            "/api/search?q=" + urllib.parse.quote("即时检索") + "&role=assistant"
        )
        self.assertEqual(status, 200)
        self.assertGreaterEqual(role_filtered["hits"], 1)
        self.assertTrue(all(item["role"] == "assistant" for item in role_filtered["results"]))

        status, workspace_filtered = self._json(
            "/api/search?q=" + urllib.parse.quote("网页浏览器") + "&workspace=SymHost"
        )
        self.assertEqual(status, 200)
        self.assertGreaterEqual(workspace_filtered["hits"], 1)

        status, empty = self._json("/api/search?q=")
        self.assertEqual(status, 400)
        self.assertEqual(empty["error"], "empty_query")

    def test_search_and_detail_keep_xss_payload_as_json_text(self) -> None:
        status, payload = self._json("/api/search?q=XSS_MARKER")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(payload["hits"], 1)
        snippet = payload["results"][0]["snippet"]
        self.assertIn("<script>", snippet)

        conv_id = urllib.parse.quote(payload["results"][0]["conversation_id"], safe="")
        status, detail = self._json("/api/conversations/" + conv_id)
        self.assertEqual(status, 200)
        joined = "\n".join(msg["content"] for msg in detail["messages"])
        self.assertIn(XSS_PAYLOAD, joined)

        _, _, html = _http(self.base + "/")
        page = html.decode("utf-8")
        self.assertIn("highlightHtml", page)
        self.assertIn("escapeHtml(raw.slice", page)

    def test_sync_requires_local_csrf_header_and_refreshes(self) -> None:
        status, denied = self._json("/api/sync", method="POST")
        self.assertEqual(status, 403)
        self.assertEqual(denied["error"], "csrf_header_required")

        status, _, origin_denied = _http(
            self.base + "/api/sync",
            method="POST",
            headers={
                "X-Recall-Request": "1",
                "Origin": "http://evil.example",
                "Content-Type": "application/json",
            },
            body=b"{}",
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(origin_denied.decode("utf-8"))["error"], "origin_forbidden")

        status, payload = self._json(
            "/api/sync",
            method="POST",
            headers={"X-Recall-Request": "1", "Origin": self.base, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["total_messages"], 4)
        self.assertIn("sync", payload)

    def test_cli_help_lists_web_subcommand(self) -> None:
        import subprocess

        proc = subprocess.run(
            [sys.executable, str(ROOT / "recall.py"), "web", "--help"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--host", proc.stdout)
        self.assertIn("--port", proc.stdout)
        self.assertIn("8796", proc.stdout)


if __name__ == "__main__":
    unittest.main()
