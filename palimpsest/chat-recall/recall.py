#!/usr/bin/env python3
"""
chat-recall: 零外部依赖的本地全端 AI 对话与记忆 SQLite FTS5 毫秒级检索引擎。

单机开箱直扫五大原生数据源（支持环境变量覆盖目录）：
  1. antigravity  — ~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl
                    + conversation_summaries.db（标题/时间元数据与无 transcript 旧会话兜底）
  2. claude_code  — ~/.claude/projects/**/*.jsonl（提取 user/assistant 纯净对话，剔除 tool_use/tool_result 与 isMeta 注入）
  3. codex        — ~/.codex/sessions/**/*.jsonl（提取 user/assistant 对话，剔除函数调用、reasoning 与指令包装）
  4. grok_build   — ~/.grok/agent-host-daemon/sessions/<id>/{meta.json,session.sqlite}
                    + ~/.cursor/projects/*/agent-transcripts/**/*.jsonl
                    （同一 sessionId 优先有序 JSONL，sqlite 只读打开，剔除 tool-call / system / tool）
  5. memory_md    — ~/.claude/projects/*/memory/*.md、~/.agents/memory/*.md 及 CHAT_RECALL_MEMORY_DIRS

可选扩展数据源（按环境变量按需启用）：
  5. metabot       — ~/.metabot/{sessions.db,activity.db} 及 CHAT_RECALL_METABOT_JSONL
  6. claude_export — CHAT_RECALL_CLAUDE_EXPORT_JSON 指定的 Claude 网页导出 conversations.json
  7. palimpsest    — CHAT_RECALL_PALIMPSEST_DSN (PostgreSQL) 或 CHAT_RECALL_PALIMPSEST_JSONL

中日英混合检索方案：
  SQLite FTS5 (unicode61) + 预处理 CJK Bigram 索引列 + 原文子串二次精校。
  - 英文/数字保留完整词元与符号切分词元（大小写不敏感）
  - 连续汉字展开为双字 Bigram（短词兼顾单字），支持任意中日英子串毫秒级倒排命中且零误报
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DB = os.environ.get("CHAT_RECALL_DB") or os.path.expanduser(
    "~/.local/share/chat-recall/recall.db"
)

EMPTY_DB_HUMAN_GUIDE = (
    "尚未在 ~/.gemini / ~/.claude / ~/.codex / ~/.grok / ~/.cursor 发现本地对话记录，"
    "开启任意一段 AI 对话后再运行 recall sync 即可检索。"
)

# 匹配连续 CJK 汉字或连续英文/数字/下划线/点/连字符词
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+|[A-Za-z0-9_.\-]+")
_CJK_RE = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf]+$")

# 清理各端系统注入包装标签，保留纯净对话原话
_AG_TAG_STRIP_RE = re.compile(
    r"</?(?:USER_REQUEST|ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)[^>]*>"
)
_XML_NOISE_BLOCK_RE = re.compile(
    r"<(?:system-reminder|system_reminder|task-notification|environment_context|INSTRUCTIONS|"
    r"permissions instructions|recommended_plugins|command-name|command-message|"
    r"command-args|local-command-stdout)>.*?"
    r"</(?:system-reminder|system_reminder|task-notification|environment_context|INSTRUCTIONS|"
    r"permissions instructions|recommended_plugins|command-name|command-message|"
    r"command-args|local-command-stdout)>",
    re.DOTALL | re.IGNORECASE,
)
_GROK_SYSTEM_BLOCK_RE = re.compile(
    r"<(?:system_reminder|system-reminder|user_info|communication|rules|"
    r"agent_skills|available_tools|dynamic_tools|dynamic_tool_namespaces|"
    r"environment_state|cloud_task_instructions|timestamp)>.*?"
    r"</(?:system_reminder|system-reminder|user_info|communication|rules|"
    r"agent_skills|available_tools|dynamic_tools|dynamic_tool_namespaces|"
    r"environment_state|cloud_task_instructions|timestamp)>",
    re.DOTALL | re.IGNORECASE,
)
_GROK_WRAPPER_TAG_RE = re.compile(
    r"</?(?:user_query|user_info|system_reminder|system-reminder|communication|"
    r"timestamp|attached_files|agent_transcripts|open_and_recently_viewed_files|"
    r"git_status|todo_list|always_applied_workspace_rules|user_rules|"
    r"agent_skills|available_tools|dynamic_tools)[^>]*>",
    re.IGNORECASE,
)
_FILE_ATTACHMENT_HINT_RE = re.compile(
    r"\n*\[(?:Image|File) saved at: [^\]]+\]\s*(?:Please use the Read tool[^\n]*)?",
    re.IGNORECASE,
)
_CLAUDE_AGENT_FILE_RE = re.compile(r"^agent-[A-Za-z0-9_-]+\.jsonl(?:\..*)?$")

_EXCLUDED_PATH_PARTS = {
    "node_modules",
    ".git",
    "secrets",
    "secret",
    "credentials",
    "token",
    "subagents",
}
_TOOL_BLOCK_TYPES = {
    "tool_use",
    "tool_result",
    "tool-call",
    "tool_call",
    "tool-result",
    "function_call",
    "function_call_output",
    "custom_tool_call",
    "custom_tool_call_output",
}
_SHA256_HEX_RE = re.compile(r"\b[a-fA-F0-9]{64}\b")
_PRIVATE_BLOCK_TYPES = {"thinking", "reasoning", "redacted_thinking"}
_SKIP_TEXT_PREFIXES = (
    "# AGENTS.md instructions",
    "# CLAUDE.md instructions",
    "[Request interrupted by user]",
    "[Your previous response had no visible output.",
)

# 合理 Unix 秒级时间戳上界（约公元 3000-01-01），防止超大畸形数字触发 datetime 越界崩溃
_MAX_SAFE_EPOCH_SECONDS = 32503680000.0


def _safe_int(val: Any, default: int = 0) -> int:
    """安全整数转换，防止畸形非数字字段（如 'abc'、dict、list、bool）抛出异常。"""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) else default
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return default
        try:
            return int(s)
        except (ValueError, OverflowError):
            try:
                f = float(s)
                return int(f) if math.isfinite(f) else default
            except (ValueError, OverflowError):
                return default
    return default


def _env_path(var_name: str, default_rel_home: str) -> str:
    val = os.environ.get(var_name, "").strip()
    if val:
        return os.path.expanduser(val)
    return os.path.expanduser(default_rel_home)


def _is_safe_log_path(path: Path) -> bool:
    lower_parts = {p.lower() for p in path.parts}
    if lower_parts & _EXCLUDED_PATH_PARTS:
        return False
    fname = path.name.lower()
    return not any(tok in fname for tok in ("auth", "credential", "secret", "token"))


def _safe_rglob(root: Path, pattern: str) -> list[Path]:
    """容错递归扫描目录，遇到无权限子目录或损坏符号链接自动跳过。"""
    results: list[Path] = []
    try:
        if not root.is_dir():
            return results
    except OSError:
        return results
    try:
        for p in root.rglob(pattern):
            try:
                if p.is_file():
                    results.append(p)
            except OSError:
                continue
    except OSError:
        pass
    return sorted(results)


def cjk_index_text(text: str) -> str:
    """将文本转为适合 SQLite FTS5 unicode61 的 CJK Bigram + 英文词元串。"""
    if not text:
        return ""
    tokens: list[str] = []
    for m in _TOKEN_RE.finditer(text):
        seg = m.group(0)
        if _CJK_RE.match(seg):
            n = len(seg)
            if n == 1:
                tokens.append(seg)
            else:
                for i in range(n - 1):
                    tokens.append(seg[i : i + 2])
                if n <= 4:
                    for ch in seg:
                        tokens.append(ch)
        else:
            low = seg.lower()
            tokens.append(low)
            if "." in low or "-" in low or "_" in low:
                for sub in re.split(r"[.\-_]+", low):
                    if sub and sub != low:
                        tokens.append(sub)
    return " ".join(tokens)


def build_fts_query(raw_query: str) -> tuple[str, list[str]]:
    """
    将自然语言查询词转为 FTS5 MATCH 表达式，并返回用于精准原文二次校验的词条列表。
    空格分隔的多词按 AND 组合。
    """
    parts = [p.strip() for p in re.split(r"\s+", raw_query.strip()) if p.strip()]
    if not parts:
        return "", []
    fts_clauses: list[str] = []
    exact_terms: list[str] = []
    for part in parts:
        exact_terms.append(part)
        sub_tokens: list[str] = []
        for m in _TOKEN_RE.finditer(part):
            seg = m.group(0)
            if _CJK_RE.match(seg):
                n = len(seg)
                if n == 1:
                    sub_tokens.append(f'"{seg}"')
                else:
                    bigrams = [seg[i : i + 2] for i in range(n - 1)]
                    sub_tokens.append('"' + " ".join(bigrams) + '"')
            else:
                clean = seg.lower().replace('"', "")
                if clean:
                    sub_tokens.append(f'"{clean}"')
        if sub_tokens:
            fts_clauses.append(" AND ".join(sub_tokens))
    return " AND ".join(fts_clauses), exact_terms


def normalize_iso(ts: Any) -> str:
    """统一时间戳为本地时区 YYYY-MM-DD HH:MM:SS，兼容秒/毫秒/微秒/纳秒并防御越界值。"""
    if ts is None or ts == "" or isinstance(ts, (bool, dict, list)):
        return ""
    if isinstance(ts, (int, float)):
        try:
            val = float(ts)
            if not math.isfinite(val) or val <= 0:
                return ""
            if val > 1e17:
                val /= 1e9
            elif val > 1e14:
                val /= 1e6
            elif val > 1e11:
                val /= 1e3
            if val <= 0 or val > _MAX_SAFE_EPOCH_SECONDS:
                return ""
            return datetime.fromtimestamp(val).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError, OSError, OverflowError):
            return ""

    s = str(ts).strip()
    if not s or s.startswith("0001-"):
        return ""
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
        try:
            return normalize_iso(float(s))
        except (ValueError, OverflowError):
            return ""
    try:
        s_clean = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s_clean)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, OSError, OverflowError):
        return s[:19].replace("T", " ") if len(s) >= 10 and s[:4].isdigit() else ""


def clean_dialogue_text(text: str) -> str:
    """剥离系统注入 XML 块与附件读取提示，保留纯净可见对话文本。"""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = _XML_NOISE_BLOCK_RE.sub("", text)
    cleaned = _FILE_ATTACHMENT_HINT_RE.sub("", cleaned)
    cleaned = cleaned.replace("\x00", "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        return ""
    for prefix in _SKIP_TEXT_PREFIXES:
        if cleaned.startswith(prefix):
            return ""
    return cleaned


def clean_grok_dialogue_text(text: str) -> str:
    """剥离 Grok Build / Cursor 会话中的系统包装块，并去掉 user_query 等外壳标签。"""
    cleaned = clean_dialogue_text(text)
    if not cleaned:
        return ""
    cleaned = _GROK_SYSTEM_BLOCK_RE.sub("", cleaned)
    cleaned = _GROK_WRAPPER_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return clean_dialogue_text(cleaned)


def extract_content_text(content: Any) -> tuple[str, bool]:
    """
    从字符串或消息块数组中提取人类/助手可见文本。
    返回 (clean_text, only_tool_or_private)。
    """
    if content is None:
        return "", False
    if isinstance(content, str):
        return clean_dialogue_text(content), False
    if isinstance(content, dict):
        btype = str(content.get("type") or "")
        if btype in _TOOL_BLOCK_TYPES or btype in _PRIVATE_BLOCK_TYPES:
            return "", True
        raw = content.get("text") or content.get("content") or content.get("message") or ""
        if isinstance(raw, str):
            return clean_dialogue_text(raw), False
        return "", False
    if isinstance(content, list):
        parts: list[str] = []
        saw_non_text = False
        for blk in content:
            if isinstance(blk, str):
                cleaned = clean_dialogue_text(blk)
                if cleaned:
                    parts.append(cleaned)
                continue
            if not isinstance(blk, dict):
                continue
            btype = str(blk.get("type") or "")
            if btype in _TOOL_BLOCK_TYPES or btype in _PRIVATE_BLOCK_TYPES:
                saw_non_text = True
                continue
            if btype in {"text", "input_text", "output_text", ""}:
                raw = blk.get("text")
                if raw is None:
                    raw = blk.get("content")
                if isinstance(raw, str):
                    cleaned = clean_dialogue_text(raw)
                    if cleaned:
                        parts.append(cleaned)
        joined = "\n\n".join(parts).strip()
        return joined, (not joined and saw_non_text)
    return "", False


def init_db(db_path: str) -> sqlite3.Connection:
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sync_state (
            source_key TEXT PRIMARY KEY,
            mtime REAL NOT NULL,
            size INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL,
            step_index INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            source_key TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_messages_source_key ON messages(source_key);
        CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(source, conv_id, step_index);
        CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at DESC);

        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
            search_text,
            title_search,
            content='',
            tokenize='unicode61 remove_diacritics 2'
        );
        """
    )
    return conn


def delete_by_source_key(conn: sqlite3.Connection, source_key: str) -> int:
    rows = conn.execute(
        "SELECT id, content, title FROM messages WHERE source_key = ?", (source_key,)
    ).fetchall()
    if not rows:
        return 0
    for row_id, content, title in rows:
        conn.execute(
            "INSERT INTO messages_fts(messages_fts, rowid, search_text, title_search) "
            "VALUES('delete', ?, ?, ?)",
            (row_id, cjk_index_text(content), cjk_index_text(title)),
        )
    conn.execute("DELETE FROM messages WHERE source_key = ?", (source_key,))
    return len(rows)


def insert_messages(conn: sqlite3.Connection, records: list[tuple]) -> int:
    """records: list of (source, conv_id, title, role, step_index, created_at, content, source_key)"""
    if not records:
        return 0
    cur = conn.cursor()
    count = 0
    for rec in records:
        source, conv_id, title, role, step_index, created_at, content, source_key = rec
        if not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        safe_title = str(title or "")
        cur.execute(
            """
            INSERT INTO messages(source, conv_id, title, role, step_index, created_at, content, source_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(source),
                str(conv_id),
                safe_title,
                str(role),
                _safe_int(step_index, 0),
                str(created_at or ""),
                content,
                str(source_key),
            ),
        )
        row_id = cur.lastrowid
        cur.execute(
            "INSERT INTO messages_fts(rowid, search_text, title_search) VALUES (?, ?, ?)",
            (row_id, cjk_index_text(content), cjk_index_text(safe_title)),
        )
        count += 1
    return count


def need_sync(
    conn: sqlite3.Connection, source_key: str, mtime: float, size: int, force: bool
) -> bool:
    if force:
        return True
    row = conn.execute(
        "SELECT mtime, size FROM sync_state WHERE source_key = ?", (source_key,)
    ).fetchone()
    if not row:
        return True
    return abs(row[0] - mtime) > 1e-6 or row[1] != size


def mark_synced(conn: sqlite3.Connection, source_key: str, mtime: float, size: int) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """
        INSERT INTO sync_state(source_key, mtime, size, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(source_key) DO UPDATE SET
            mtime=excluded.mtime,
            size=excluded.size,
            updated_at=excluded.updated_at
        """,
        (source_key, mtime, size, now),
    )


def prune_removed_keys(
    conn: sqlite3.Connection, prefix: str, active_keys: set[str]
) -> int:
    existing = [
        row[0]
        for row in conn.execute(
            "SELECT source_key FROM sync_state WHERE source_key LIKE ?", (f"{prefix}%",)
        ).fetchall()
    ]
    removed = 0
    for key in existing:
        if key not in active_keys:
            delete_by_source_key(conn, key)
            conn.execute("DELETE FROM sync_state WHERE source_key = ?", (key,))
            removed += 1
    return removed


# ---------------------------------------------------------------------------
# 1. Antigravity 原生增量采集器
# ---------------------------------------------------------------------------


def _load_ag_titles(summaries_db: str) -> dict[str, tuple[str, str]]:
    titles: dict[str, tuple[str, str]] = {}
    try:
        if not os.path.exists(summaries_db):
            return titles
        ro = sqlite3.connect(f"file:{summaries_db}?mode=ro", uri=True, timeout=5.0)
        for cid, title, lmt in ro.execute(
            "SELECT conversation_id, title, last_modified_time FROM conversation_summaries"
        ):
            if cid:
                titles[str(cid)] = (str(title or ""), normalize_iso(lmt))
        ro.close()
    except Exception:
        pass
    return titles


def _clean_ag_user_content(text: str) -> str:
    if "<ADDITIONAL_METADATA>" in text:
        text = text.split("<ADDITIONAL_METADATA>", 1)[0]
    if "<USER_SETTINGS_CHANGE>" in text:
        text = text.split("<USER_SETTINGS_CHANGE>", 1)[0]
    text = _AG_TAG_STRIP_RE.sub("", text).strip()
    return clean_dialogue_text(text)


def sync_antigravity(conn: sqlite3.Connection, force: bool = False) -> dict:
    ag_home = _env_path("CHAT_RECALL_ANTIGRAVITY_HOME", "~/.gemini/antigravity")
    brain_glob = os.path.join(ag_home, "brain", "*", ".system_generated", "logs", "transcript.jsonl")
    summaries_db = os.path.join(ag_home, "conversation_summaries.db")

    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}
    titles = _load_ag_titles(summaries_db)
    indexed_conv_ids: set[str] = set()
    active_keys: set[str] = set()

    try:
        matched_paths = sorted(glob.glob(brain_glob))
    except OSError:
        matched_paths = []

    for path in matched_paths:
        parts = Path(path).parts
        try:
            b_idx = parts.index("brain")
            conv_id = parts[b_idx + 1]
        except (ValueError, IndexError):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue

        stats["files_checked"] += 1
        indexed_conv_ids.add(conv_id)
        source_key = f"ag:{conv_id}"
        active_keys.add(source_key)
        if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
            continue

        title, fallback_time = titles.get(conv_id, ("", ""))
        records: list[tuple] = []
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line_idx, line in enumerate(f):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    src = obj.get("source")
                    typ = obj.get("type")
                    content = obj.get("content")
                    if not isinstance(content, str) or not content.strip():
                        continue
                    step_idx = _safe_int(obj.get("step_index"), line_idx)
                    created = (
                        normalize_iso(obj.get("created_at") or obj.get("timestamp"))
                        or fallback_time
                    )

                    if src == "USER_EXPLICIT" and typ == "USER_INPUT":
                        clean = _clean_ag_user_content(content)
                        if clean:
                            if not title:
                                title = clean.splitlines()[0][:60]
                            records.append(
                                (
                                    "antigravity",
                                    conv_id,
                                    title,
                                    "user",
                                    step_idx,
                                    created,
                                    clean,
                                    source_key,
                                )
                            )
                    elif src == "MODEL" and typ == "PLANNER_RESPONSE":
                        clean_reply = clean_dialogue_text(content)
                        if clean_reply:
                            records.append(
                                (
                                    "antigravity",
                                    conv_id,
                                    title,
                                    "assistant",
                                    step_idx,
                                    created,
                                    clean_reply,
                                    source_key,
                                )
                            )
        except OSError:
            active_keys.discard(source_key)
            continue

        if title:
            records = [(r[0], r[1], title, r[3], r[4], r[5], r[6], r[7]) for r in records]

        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(conn, records)
        mark_synced(conn, source_key, st.st_mtime, st.st_size)
        stats["files_updated"] += 1

    prune_removed_keys(conn, "ag:", active_keys)

    try:
        summaries_stat = os.stat(summaries_db) if os.path.exists(summaries_db) else None
    except OSError:
        summaries_stat = None

    if summaries_stat is not None:
        source_key = "ag_fts_fallback"
        if need_sync(conn, source_key, summaries_stat.st_mtime, summaries_stat.st_size, force):
            records = []
            try:
                ro = sqlite3.connect(f"file:{summaries_db}?mode=ro", uri=True, timeout=5.0)
                rows = ro.execute(
                    """
                    SELECT conversation_id, chunk_index, title, user_body, agent_body, last_modified_time
                    FROM conversations_fts
                    """
                ).fetchall()
                ro.close()
                for cid, chunk_idx, title, u_body, a_body, lmt in rows:
                    if not cid or str(cid) in indexed_conv_ids:
                        continue
                    cid_s = str(cid)
                    t_title, t_time = titles.get(cid_s, (str(title or ""), ""))
                    final_title = str(title or t_title or "")
                    created = t_time or normalize_iso(lmt)
                    cidx = _safe_int(chunk_idx, 0) * 2
                    if isinstance(u_body, str) and u_body.strip():
                        records.append(
                            (
                                "antigravity",
                                cid_s,
                                final_title,
                                "user",
                                cidx,
                                created,
                                u_body.strip(),
                                source_key,
                            )
                        )
                    if isinstance(a_body, str) and a_body.strip():
                        records.append(
                            (
                                "antigravity",
                                cid_s,
                                final_title,
                                "assistant",
                                cidx + 1,
                                created,
                                a_body.strip(),
                                source_key,
                            )
                        )
            except Exception:
                pass
            delete_by_source_key(conn, source_key)
            stats["msgs_added"] += insert_messages(conn, records)
            mark_synced(conn, source_key, summaries_stat.st_mtime, summaries_stat.st_size)
            stats["files_updated"] += 1

    return stats


# ---------------------------------------------------------------------------
# 2. Claude Code 原生增量采集器 (~/.claude/projects/**/*.jsonl)
# ---------------------------------------------------------------------------


def sync_claude_code(conn: sqlite3.Connection, force: bool = False) -> dict:
    projects_dir = Path(_env_path("CHAT_RECALL_CLAUDE_PROJECTS_DIR", "~/.claude/projects"))
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}

    active_keys: set[str] = set()
    for path in _safe_rglob(projects_dir, "*.jsonl"):
        if not _is_safe_log_path(path) or _CLAUDE_AGENT_FILE_RE.match(path.name):
            continue
        try:
            st = path.stat()
            rel = str(path.relative_to(projects_dir))
        except (OSError, ValueError):
            continue

        stats["files_checked"] += 1
        source_key = f"claude_code:{rel}"
        active_keys.add(source_key)
        if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
            continue

        project_label = path.parent.name.strip("-") or "claude"
        if len(project_label) > 36:
            project_label = project_label[-36:]
        conv_id = path.stem
        first_user_title = ""
        records: list[tuple] = []
        step_idx = 0
        fallback_ts = normalize_iso(st.st_mtime)

        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if (
                        obj.get("isMeta") is True
                        or obj.get("isSidechain") is True
                        or obj.get("agentId")
                    ):
                        continue

                    ev_type = str(obj.get("type") or "")
                    msg = obj.get("message")
                    role = str(obj.get("role") or ev_type).lower()
                    content: Any = obj.get("content")
                    if isinstance(msg, dict):
                        role = str(msg.get("role") or role).lower()
                        content = msg.get("content", content)

                    if role not in {"user", "assistant"}:
                        continue
                    text, only_tool = extract_content_text(content)
                    if only_tool or not text:
                        continue

                    sid = obj.get("sessionId") or obj.get("conversationId")
                    if isinstance(sid, str) and sid.strip():
                        conv_id = sid.strip()
                    created = (
                        normalize_iso(obj.get("timestamp") or obj.get("createdAt")) or fallback_ts
                    )

                    if role == "user" and not first_user_title:
                        first_user_title = text.splitlines()[0][:50].strip()

                    records.append(
                        ("claude_code", conv_id, "", role, step_idx, created, text, source_key)
                    )
                    step_idx += 1
        except OSError:
            active_keys.discard(source_key)
            continue

        title = (
            f"[{project_label}] {first_user_title}".strip()
            if first_user_title
            else f"[{project_label}]"
        )
        records = [(r[0], conv_id, title, r[3], r[4], r[5], r[6], r[7]) for r in records]

        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(conn, records)
        mark_synced(conn, source_key, st.st_mtime, st.st_size)
        stats["files_updated"] += 1

    prune_removed_keys(conn, "claude_code:", active_keys)
    return stats


# ---------------------------------------------------------------------------
# 3. Codex CLI 原生增量采集器 (~/.codex/sessions/**/*.jsonl)
# ---------------------------------------------------------------------------


def sync_codex(conn: sqlite3.Connection, force: bool = False) -> dict:
    sessions_dir = Path(_env_path("CHAT_RECALL_CODEX_SESSIONS_DIR", "~/.codex/sessions"))
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}

    active_keys: set[str] = set()
    for path in _safe_rglob(sessions_dir, "*.jsonl"):
        if not _is_safe_log_path(path):
            continue
        try:
            st = path.stat()
            rel = str(path.relative_to(sessions_dir))
        except (OSError, ValueError):
            continue

        stats["files_checked"] += 1
        source_key = f"codex:{rel}"
        active_keys.add(source_key)
        if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
            continue

        conv_id = path.stem
        cwd_label = "codex"
        first_user_title = ""
        raw_turns: list[tuple[str, str, str]] = []
        fallback_ts = normalize_iso(st.st_mtime)

        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue

                    ev_type = str(obj.get("type") or "")
                    payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}

                    if ev_type == "session_meta":
                        sid = payload.get("id") or payload.get("session_id")
                        if isinstance(sid, str) and sid.strip():
                            conv_id = sid.strip()
                        cwd = payload.get("cwd")
                        if isinstance(cwd, str) and cwd.strip():
                            cwd_label = os.path.basename(cwd.rstrip("/\\")) or "codex"
                        continue

                    if ev_type in {"turn_context", "reasoning"} or ev_type in _TOOL_BLOCK_TYPES:
                        continue

                    ptype = str(payload.get("type") or "")
                    if ptype in {"reasoning"} or ptype in _TOOL_BLOCK_TYPES:
                        continue

                    role = ""
                    content: Any = None
                    if ev_type == "event_msg":
                        if ptype == "user_message":
                            role = "user"
                            content = payload.get("message", payload.get("content"))
                        elif ptype == "agent_message":
                            role = "assistant"
                            content = payload.get("message", payload.get("content"))
                        elif payload.get("role") in {"user", "assistant"}:
                            role = str(payload["role"])
                            content = payload.get("content", payload.get("message"))
                    elif ev_type == "response_item":
                        if ptype in {"message", ""} and payload.get("role") in {
                            "user",
                            "assistant",
                        }:
                            role = str(payload["role"])
                            content = payload.get("content")
                    elif obj.get("role") in {"user", "assistant"}:
                        role = str(obj["role"])
                        content = obj.get("content", obj.get("message"))

                    if role not in {"user", "assistant"}:
                        continue

                    text, only_tool = extract_content_text(content)
                    if only_tool or not text:
                        continue

                    if raw_turns and raw_turns[-1][0] == role and raw_turns[-1][2] == text:
                        continue

                    created = (
                        normalize_iso(
                            obj.get("timestamp")
                            or payload.get("timestamp")
                            or obj.get("created_at")
                        )
                        or fallback_ts
                    )

                    if role == "user" and not first_user_title:
                        first_user_title = text.splitlines()[0][:50].strip()

                    raw_turns.append((role, created, text))
        except OSError:
            active_keys.discard(source_key)
            continue

        title = (
            f"[{cwd_label}] {first_user_title}".strip() if first_user_title else f"[{cwd_label}]"
        )
        records = [
            ("codex", conv_id, title, role, idx, created, text, source_key)
            for idx, (role, created, text) in enumerate(raw_turns)
        ]

        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(conn, records)
        mark_synced(conn, source_key, st.st_mtime, st.st_size)
        stats["files_updated"] += 1

    prune_removed_keys(conn, "codex:", active_keys)
    return stats


# ---------------------------------------------------------------------------
# 4. Grok Build / Cursor 原生增量采集器
#    ~/.grok/agent-host-daemon/sessions/<id>/{meta.json,session.sqlite}
#    ~/.cursor/projects/*/agent-transcripts/**/*.jsonl
# ---------------------------------------------------------------------------


def _open_sqlite_readonly(db_path: str) -> sqlite3.Connection | None:
    """以只读 URI 打开 SQLite，避免锁住或改写正在运行的桌面端会话库。"""
    try:
        uri_base = Path(db_path).expanduser().resolve().as_uri()
    except OSError:
        uri_base = "file:" + os.path.abspath(os.path.expanduser(db_path))
    for extra in ("mode=ro", "mode=ro&immutable=1"):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"{uri_base}?{extra}", uri=True, timeout=5.0)
            conn.execute("PRAGMA query_only=ON")
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
            return conn
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return None


def _decode_sqlite_json(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    elif isinstance(value, str):
        text = value
    else:
        return None
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except Exception:
        return None


def _combined_stat(paths: list[Path]) -> tuple[float, int] | None:
    mtime = 0.0
    size = 0
    seen = False
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        seen = True
        if st.st_mtime > mtime:
            mtime = st.st_mtime
        size += int(st.st_size)
    if not seen:
        return None
    return mtime, size


def _load_json_file(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    try:
        obj = json.loads(raw)
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def _grok_workspace_label(workspace_paths: Any) -> str:
    if isinstance(workspace_paths, list):
        for item in workspace_paths:
            if isinstance(item, str) and item.strip():
                base = os.path.basename(item.rstrip("/\\"))
                if base:
                    return base
    return "grok"


def _grok_session_title(meta: dict[str, Any], listing: dict[str, Any], first_user: str) -> str:
    title = ""
    for src in (meta, listing):
        raw = src.get("title")
        if isinstance(raw, str) and raw.strip():
            title = raw.strip()
            break
    if not title and first_user:
        title = first_user.splitlines()[0][:60].strip()
    label = _grok_workspace_label(meta.get("workspacePaths"))
    return f"[{label}] {title}".strip() if title else f"[{label}]"


def _extract_grok_message(obj: Any) -> tuple[str, str, str] | None:
    if not isinstance(obj, dict):
        return None
    role = str(obj.get("role") or "").lower()
    content: Any = obj.get("content")
    msg = obj.get("message")
    if isinstance(msg, dict):
        role = str(msg.get("role") or role).lower()
        if content is None:
            content = msg.get("content")
    if role not in {"user", "assistant"}:
        return None
    text, only_tool = extract_content_text(content)
    text = clean_grok_dialogue_text(text)
    if only_tool or not text:
        return None
    created = normalize_iso(
        obj.get("createdAtMs")
        or obj.get("created_at")
        or obj.get("timestamp")
        or obj.get("createdAt")
        or (msg.get("createdAtMs") if isinstance(msg, dict) else None)
    )
    return role, created, text


def _collect_manifest_hashes(obj: Any, out: list[str]) -> None:
    if isinstance(obj, str):
        low = obj.strip().lower()
        if low.startswith("agentkv:blob:"):
            out.append(low.split(":")[-1])
            return
        for match in _SHA256_HEX_RE.finditer(obj):
            out.append(match.group(0).lower())
        return
    if isinstance(obj, list):
        for item in obj:
            _collect_manifest_hashes(item, out)
        return
    if isinstance(obj, dict):
        for value in obj.values():
            _collect_manifest_hashes(value, out)


def _read_grok_sqlite_messages(sqlite_path: Path) -> tuple[list[tuple[str, str, str]], dict[str, Any]]:
    listing: dict[str, Any] = {}
    conn = _open_sqlite_readonly(str(sqlite_path))
    if conn is None:
        return [], listing
    blobs: dict[str, tuple[int, tuple[str, str, str]]] = {}
    manifest_hashes: list[str] = []
    try:
        try:
            item_rows = conn.execute("SELECT key, value FROM ItemTable").fetchall()
        except sqlite3.Error:
            item_rows = []
        for key, value in item_rows:
            decoded = _decode_sqlite_json(value)
            key_s = str(key or "")
            if key_s == "agentHost:listingProjection" and isinstance(decoded, dict):
                listing = decoded
            elif key_s == "agentHost:sessionManifest":
                _collect_manifest_hashes(decoded, manifest_hashes)

        try:
            kv_rows = conn.execute(
                "SELECT rowid, key, value FROM cursorDiskKV WHERE key LIKE 'agentKv:blob:%'"
            ).fetchall()
        except sqlite3.Error:
            kv_rows = []
        for rowid, key, value in kv_rows:
            decoded = _decode_sqlite_json(value)
            extracted = _extract_grok_message(decoded)
            if extracted is None:
                continue
            key_s = str(key or "")
            blob_id = key_s.split(":")[-1].lower() if key_s else str(rowid)
            blobs[blob_id] = (_safe_int(rowid, 0), extracted)
    finally:
        try:
            conn.close()
        except Exception:
            pass

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for blob_id in manifest_hashes:
        if blob_id in blobs and blob_id not in seen:
            ordered_ids.append(blob_id)
            seen.add(blob_id)
    remaining = [bid for bid in blobs if bid not in seen]
    remaining.sort(
        key=lambda bid: (
            blobs[bid][1][1] or "",
            blobs[bid][0],
        )
    )
    ordered_ids.extend(remaining)
    return [blobs[bid][1] for bid in ordered_ids], listing


def _read_cursor_jsonl_messages(path: Path) -> list[tuple[str, str, str]]:
    turns: list[tuple[str, str, str]] = []
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                extracted = _extract_grok_message(obj)
                if extracted is None:
                    continue
                if turns and turns[-1][0] == extracted[0] and turns[-1][2] == extracted[2]:
                    continue
                turns.append(extracted)
    except OSError:
        return []
    return turns


def _discover_grok_session_dirs(sessions_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    try:
        if not sessions_dir.is_dir():
            return found
        children = list(sessions_dir.iterdir())
    except OSError:
        return found
    for child in children:
        try:
            if child.is_dir() and _is_safe_log_path(child):
                found[child.name] = child
        except OSError:
            continue
    return found


def _cursor_transcript_session_id(path: Path) -> str:
    if path.parent.name != "agent-transcripts" and path.stem == path.parent.name:
        return path.parent.name
    return path.stem


def _discover_cursor_transcripts(projects_dir: Path) -> dict[str, Path]:
    ranked: dict[str, tuple[int, float, Path]] = {}
    try:
        if not projects_dir.is_dir():
            return {}
    except OSError:
        return {}
    patterns = ("*/agent-transcripts/*.jsonl", "*/agent-transcripts/*/*.jsonl")
    for pattern in patterns:
        try:
            matches = list(projects_dir.glob(pattern))
        except OSError:
            continue
        for path in matches:
            try:
                if not path.is_file() or not _is_safe_log_path(path):
                    continue
                st = path.stat()
            except OSError:
                continue
            session_id = _cursor_transcript_session_id(path)
            if not session_id:
                continue
            nested = 1 if path.parent.name == session_id else 0
            prev = ranked.get(session_id)
            candidate = (nested, st.st_mtime, path)
            if prev is None or candidate[:2] > prev[:2]:
                ranked[session_id] = candidate
    return {sid: item[2] for sid, item in ranked.items()}


def sync_grok_build(conn: sqlite3.Connection, force: bool = False) -> dict:
    sessions_dir = Path(
        _env_path("CHAT_RECALL_GROK_SESSIONS_DIR", "~/.grok/agent-host-daemon/sessions")
    )
    projects_dir = Path(_env_path("CHAT_RECALL_CURSOR_PROJECTS_DIR", "~/.cursor/projects"))
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}

    grok_dirs = _discover_grok_session_dirs(sessions_dir)
    transcripts = _discover_cursor_transcripts(projects_dir)
    session_ids = sorted(set(grok_dirs) | set(transcripts))
    active_keys: set[str] = set()

    for session_id in session_ids:
        grok_dir = grok_dirs.get(session_id)
        jsonl_path = transcripts.get(session_id)
        meta_path = grok_dir / "meta.json" if grok_dir is not None else None
        sqlite_path = grok_dir / "session.sqlite" if grok_dir is not None else None

        tracked: list[Path] = []
        if meta_path is not None:
            tracked.append(meta_path)
        if sqlite_path is not None:
            tracked.append(sqlite_path)
        if jsonl_path is not None:
            tracked.append(jsonl_path)
        combined = _combined_stat(tracked)
        if combined is None:
            continue

        stats["files_checked"] += 1
        source_key = f"grok_build:{session_id}"
        active_keys.add(source_key)
        mtime, size = combined
        if not need_sync(conn, source_key, mtime, size, force):
            continue

        meta = _load_json_file(meta_path) if meta_path is not None else {}
        listing: dict[str, Any] = {}
        turns: list[tuple[str, str, str]] = []
        used_jsonl = False
        if jsonl_path is not None:
            turns = _read_cursor_jsonl_messages(jsonl_path)
            used_jsonl = bool(turns)
        if not used_jsonl and sqlite_path is not None:
            try:
                sqlite_exists = sqlite_path.is_file()
            except OSError:
                sqlite_exists = False
            if sqlite_exists:
                turns, listing = _read_grok_sqlite_messages(sqlite_path)
        elif sqlite_path is not None:
            try:
                if sqlite_path.is_file():
                    _, listing = _read_grok_sqlite_messages(sqlite_path)
            except OSError:
                listing = {}

        fallback_ts = (
            normalize_iso(meta.get("updatedAtMs") or meta.get("createdAtMs") or listing.get("updatedAtMs"))
            or normalize_iso(mtime)
        )
        first_user = ""
        records: list[tuple] = []
        for idx, (role, created, text) in enumerate(turns):
            if role == "user" and not first_user:
                first_user = text
            records.append(
                (
                    "grok_build",
                    session_id,
                    "",
                    role,
                    idx,
                    created or fallback_ts,
                    text,
                    source_key,
                )
            )

        title = _grok_session_title(meta, listing, first_user)
        records = [(r[0], r[1], title, r[3], r[4], r[5], r[6], r[7]) for r in records]

        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(conn, records)
        mark_synced(conn, source_key, mtime, size)
        stats["files_updated"] += 1

    prune_removed_keys(conn, "grok_build:", active_keys)
    return stats


# ---------------------------------------------------------------------------
# 5. Markdown 记忆库原生自动发现采集器 (memory_md)
# ---------------------------------------------------------------------------


def _discover_memory_md_files() -> list[Path]:
    discovered: dict[str, Path] = {}
    home = Path.home()

    def _add_candidate(p: Path) -> None:
        try:
            if p.is_file() and _is_safe_log_path(p):
                discovered[str(p.resolve())] = p
        except OSError:
            pass

    claude_projects = Path(_env_path("CHAT_RECALL_CLAUDE_PROJECTS_DIR", "~/.claude/projects"))
    try:
        if claude_projects.is_dir():
            for p in sorted(claude_projects.glob("*/memory/*.md")):
                _add_candidate(p)
    except OSError:
        pass

    agents_mem = Path(_env_path("CHAT_RECALL_AGENTS_MEMORY_DIR", str(home / ".agents" / "memory")))
    for p in _safe_rglob(agents_mem, "*.md"):
        _add_candidate(p)

    extra_dirs = os.environ.get("CHAT_RECALL_MEMORY_DIRS", "").strip()
    if extra_dirs:
        for raw_dir in extra_dirs.split(os.pathsep):
            raw_dir = raw_dir.strip()
            if not raw_dir:
                continue
            d = Path(os.path.expanduser(raw_dir))
            try:
                if d.is_file() and d.suffix.lower() == ".md":
                    _add_candidate(d)
                elif d.is_dir():
                    for p in _safe_rglob(d, "*.md"):
                        _add_candidate(p)
            except OSError:
                continue

    return [discovered[k] for k in sorted(discovered)]


def sync_memory_docs(conn: sqlite3.Connection, force: bool = False) -> dict:
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}
    files = _discover_memory_md_files()
    active_keys: set[str] = set()

    for path in files:
        try:
            resolved = str(path.resolve())
            st = path.stat()
        except OSError:
            continue

        stats["files_checked"] += 1
        digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        fname = path.name
        parent_tag = path.parent.parent.name if path.parent.name == "memory" else path.parent.name
        parent_tag = parent_tag.strip("-")[-28:] or "memory"
        conv_id = f"{parent_tag}/{fname}" if parent_tag != "memory" else fname
        source_key = f"memory_md:{digest}:{fname}"
        active_keys.add(source_key)

        if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            active_keys.discard(source_key)
            continue
        if not text:
            continue

        title = conv_id
        for line in text.splitlines()[:12]:
            s = line.strip()
            if s.startswith("# "):
                title = f"{conv_id} | {s[2:].strip()}"
                break
            if s.startswith("name:"):
                title = f"{conv_id} | {s.split(':', 1)[1].strip()}"
                break

        created = normalize_iso(st.st_mtime)
        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(
            conn, [("memory_md", conv_id, title, "doc", 0, created, text, source_key)]
        )
        mark_synced(conn, source_key, st.st_mtime, st.st_size)
        stats["files_updated"] += 1

    prune_removed_keys(conn, "memory_md:", active_keys)
    return stats


# ---------------------------------------------------------------------------
# 6. 可选扩展数据源（MetaBot / Claude Web 导出 / Palimpsest PostgreSQL & JSONL）
# ---------------------------------------------------------------------------


def sync_metabot(conn: sqlite3.Connection, force: bool = False) -> dict:
    metabot_home = _env_path("CHAT_RECALL_METABOT_HOME", "~/.metabot")
    sessions_db = os.path.join(metabot_home, "sessions.db")
    activity_db = os.path.join(metabot_home, "activity.db")
    extra_jsonl = [
        os.path.expanduser(p.strip())
        for p in os.environ.get("CHAT_RECALL_METABOT_JSONL", "").split(os.pathsep)
        if p.strip()
    ]

    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}

    try:
        sess_stat = os.stat(sessions_db) if os.path.exists(sessions_db) else None
    except OSError:
        sess_stat = None

    if sess_stat is not None:
        stats["files_checked"] += 1
        source_key = "metabot:sessions.db"
        if need_sync(conn, source_key, sess_stat.st_mtime, sess_stat.st_size, force):
            records = []
            try:
                ro = sqlite3.connect(f"file:{sessions_db}?mode=ro", uri=True, timeout=5.0)
                sess_map = {}
                for sid, bot_name, title in ro.execute("SELECT id, bot_name, title FROM sessions"):
                    sess_map[sid] = (bot_name or "metabot", title or "")
                for idx, (mid, sid, role, text, created_at) in enumerate(
                    ro.execute(
                        "SELECT id, session_id, role, text, created_at FROM session_messages ORDER BY id"
                    )
                ):
                    bot_name, title = sess_map.get(sid, ("metabot", ""))
                    full_title = f"[{bot_name}] {title}".strip()
                    records.append(
                        (
                            "metabot",
                            str(sid or idx),
                            full_title,
                            str(role or "user"),
                            _safe_int(mid, idx),
                            normalize_iso(created_at),
                            str(text or ""),
                            source_key,
                        )
                    )
                ro.close()
            except Exception:
                pass
            delete_by_source_key(conn, source_key)
            stats["msgs_added"] += insert_messages(conn, records)
            mark_synced(conn, source_key, sess_stat.st_mtime, sess_stat.st_size)
            stats["files_updated"] += 1

    try:
        act_stat = os.stat(activity_db) if os.path.exists(activity_db) else None
    except OSError:
        act_stat = None

    if act_stat is not None:
        stats["files_checked"] += 1
        source_key = "metabot:activity.db"
        if need_sync(conn, source_key, act_stat.st_mtime, act_stat.st_size, force):
            records = []
            try:
                ro = sqlite3.connect(f"file:{activity_db}?mode=ro", uri=True, timeout=5.0)
                cols = [r[1] for r in ro.execute("PRAGMA table_info(activity_events)")]
                if cols:
                    text_col = (
                        "summary"
                        if "summary" in cols
                        else (
                            "message"
                            if "message" in cols
                            else ("prompt" if "prompt" in cols else cols[-1])
                        )
                    )
                    time_col = (
                        "created_at"
                        if "created_at" in cols
                        else ("timestamp" if "timestamp" in cols else None)
                    )
                    sel = (
                        f"SELECT id, type, bot_name, chat_id, {text_col}"
                        + (f", {time_col}" if time_col else ", ''")
                        + " FROM activity_events"
                    )
                    for idx, row in enumerate(ro.execute(sel)):
                        eid, etype, bot_name, chat_id, txt, ts = row
                        if not txt or not str(txt).strip():
                            continue
                        title = f"[{bot_name}] {etype}"
                        records.append(
                            (
                                "metabot",
                                str(chat_id or eid),
                                title,
                                "event",
                                idx,
                                normalize_iso(ts),
                                str(txt),
                                source_key,
                            )
                        )
                ro.close()
            except Exception:
                pass
            delete_by_source_key(conn, source_key)
            stats["msgs_added"] += insert_messages(conn, records)
            mark_synced(conn, source_key, act_stat.st_mtime, act_stat.st_size)
            stats["files_updated"] += 1

    for jpath in extra_jsonl:
        try:
            st = os.stat(jpath)
        except OSError:
            continue
        stats["files_checked"] += 1
        fname = os.path.basename(jpath)
        source_key = f"metabot:{fname}"
        if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
            continue
        records = []
        try:
            with open(jpath, "r", encoding="utf-8", errors="ignore") as f:
                for idx, line in enumerate(f):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    txt = (
                        obj.get("text")
                        or obj.get("message")
                        or obj.get("content")
                        or obj.get("prompt")
                        or obj.get("reply")
                        or ""
                    )
                    if not isinstance(txt, str) or not txt.strip():
                        continue
                    ts = normalize_iso(
                        obj.get("timestamp") or obj.get("created_at") or obj.get("time")
                    )
                    cid = str(obj.get("chat_id") or obj.get("session_id") or fname)
                    role = str(obj.get("role") or obj.get("direction") or "event")
                    title = f"[metabot/{fname}] {obj.get('bot') or obj.get('from') or ''}".strip()
                    records.append(("metabot", cid, title, role, idx, ts, txt, source_key))
        except OSError:
            continue
        delete_by_source_key(conn, source_key)
        stats["msgs_added"] += insert_messages(conn, records)
        mark_synced(conn, source_key, st.st_mtime, st.st_size)
        stats["files_updated"] += 1

    return stats


def sync_claude_export(conn: sqlite3.Connection, force: bool = False) -> dict:
    export_json = os.environ.get("CHAT_RECALL_CLAUDE_EXPORT_JSON", "").strip()
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}
    if not export_json:
        return stats
    export_path = os.path.expanduser(export_json)
    try:
        st = os.stat(export_path)
    except OSError:
        return stats

    stats["files_checked"] += 1
    source_key = "claude_export:conversations.json"
    if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
        return stats

    records = []
    try:
        with open(export_path, "r", encoding="utf-8", errors="ignore") as f:
            convs = json.load(f)
        if isinstance(convs, list):
            for conv in convs:
                if not isinstance(conv, dict):
                    continue
                cid = str(conv.get("uuid") or "")
                title = str(conv.get("name") or "").strip() or "Claude Export"
                chat_messages = conv.get("chat_messages")
                if not isinstance(chat_messages, list):
                    continue
                for idx, m in enumerate(chat_messages):
                    if not isinstance(m, dict):
                        continue
                    sender = str(m.get("sender") or "")
                    role = (
                        "user"
                        if sender == "human"
                        else ("assistant" if sender == "assistant" else sender or "unknown")
                    )
                    txt = m.get("text") if isinstance(m.get("text"), str) else ""
                    if not txt and isinstance(m.get("content"), list):
                        txt = "\n".join(
                            str(blk.get("text") or "")
                            for blk in m["content"]
                            if isinstance(blk, dict) and blk.get("type") == "text"
                        )
                    if not txt.strip():
                        continue
                    created = normalize_iso(m.get("created_at") or conv.get("created_at"))
                    records.append(
                        ("claude_export", cid, title, role, idx, created, txt, source_key)
                    )
    except Exception:
        pass

    delete_by_source_key(conn, source_key)
    stats["msgs_added"] += insert_messages(conn, records)
    mark_synced(conn, source_key, st.st_mtime, st.st_size)
    stats["files_updated"] += 1
    return stats


def sync_palimpsest_jsonl(conn: sqlite3.Connection, force: bool = False) -> dict:
    """可选：从 CHAT_RECALL_PALIMPSEST_JSONL 导入留白导出的清洗消息归档。"""
    jsonl_env = os.environ.get("CHAT_RECALL_PALIMPSEST_JSONL", "").strip()
    stats = {"files_checked": 0, "files_updated": 0, "msgs_added": 0}
    if not jsonl_env:
        return stats
    jsonl_path = os.path.expanduser(jsonl_env)
    try:
        st = os.stat(jsonl_path)
    except OSError:
        return stats

    stats["files_checked"] += 1
    source_key = f"palimpsest_jsonl:{os.path.basename(jsonl_path)}"
    if not need_sync(conn, source_key, st.st_mtime, st.st_size, force):
        return stats

    records = []
    try:
        with open(jsonl_path, "r", encoding="utf-8", errors="ignore") as f:
            for idx, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                txt = obj.get("text") or obj.get("content_text") or obj.get("content") or ""
                if not isinstance(txt, str) or not txt.strip():
                    continue
                created = normalize_iso(
                    obj.get("dt") or obj.get("timestamp") or obj.get("created_at")
                )
                role = str(obj.get("role") or "user")
                sess = str(
                    obj.get("conversation_id")
                    or obj.get("session")
                    or obj.get("uid")
                    or f"pl_{idx}"
                )
                src_tag = obj.get("src") or obj.get("source_name") or "palimpsest"
                title = str(obj.get("title") or f"[{src_tag}]")
                records.append(("palimpsest", sess, title, role, idx, created, txt, source_key))
    except OSError:
        return stats

    delete_by_source_key(conn, source_key)
    stats["msgs_added"] += insert_messages(conn, records)
    mark_synced(conn, source_key, st.st_mtime, st.st_size)
    stats["files_updated"] += 1
    return stats


def sync_palimpsest_pg(conn: sqlite3.Connection, force: bool = False) -> dict:
    """
    可选：当配置 CHAT_RECALL_PALIMPSEST_DSN 时，通过本机 psql 按游标增量同步
    Palimpsest PostgreSQL 中的纯净双向对话（human + assistant），零模型消耗。
    """
    dsn = os.environ.get("CHAT_RECALL_PALIMPSEST_DSN", "").strip()
    stats: dict[str, Any] = {"synced_rows": 0, "max_id": 0, "skipped": None}
    if not dsn:
        stats["skipped"] = "not_configured"
        return stats

    psql_bin = (
        os.environ.get("CHAT_RECALL_PSQL_BIN")
        or shutil.which("psql")
        or "/opt/homebrew/opt/postgresql@17/bin/psql"
    )
    if not os.path.exists(psql_bin):
        stats["skipped"] = "psql_not_found"
        return stats

    source_key = "palimpsest_pg:cursor"
    last_max_id = 0
    if force:
        delete_by_source_key(conn, "palimpsest_pg")
        conn.execute("DELETE FROM sync_state WHERE source_key = ?", (source_key,))
    else:
        row = conn.execute(
            "SELECT size FROM sync_state WHERE source_key = ?", (source_key,)
        ).fetchone()
        if row:
            last_max_id = _safe_int(row[0], 0)

    sql = f"""
        SELECT json_build_object(
            'id', m.id,
            'src', r.source_name,
            'conv', COALESCE(NULLIF(m.conversation_id, ''), NULLIF(m.session_id, ''), m.source_path),
            'role', CASE WHEN m.speaker_type = 'human' THEN 'user' ELSE 'assistant' END,
            'ts', COALESCE(to_char(m.timestamp_utc AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD HH24:MI:SS'), m.day_shanghai, ''),
            'path', m.source_path,
            'text', left(m.content_text, 6000)
        )::text
        FROM messages m
        JOIN raw_events r ON r.id = m.raw_event_id
        WHERE m.id > {last_max_id}
          AND m.speaker_type IN ('human', 'assistant')
          AND m.authorship_kind NOT IN (
              'agent_task_brief', 'system', 'tool',
              'instruction_echo', 'context_restore', 'hook_constraint'
          )
          AND length(trim(m.content_text)) >= 2
        ORDER BY m.id ASC
    """
    try:
        proc = subprocess.Popen(
            [psql_bin, dsn, "-Atq"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        assert proc.stdin is not None
        proc.stdin.write(sql.strip() + ";\n")
        proc.stdin.close()
    except Exception as exc:
        stats["skipped"] = f"psql_exec_failed:{exc}"
        return stats

    batch: list[tuple] = []
    max_id = last_max_id
    total_added = 0
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        mid = _safe_int(obj.get("id"), 0)
        if mid > max_id:
            max_id = mid
        txt_raw = obj.get("text")
        txt = txt_raw.strip() if isinstance(txt_raw, str) else ""
        if not txt:
            continue
        src_name = str(obj.get("src") or "palimpsest")
        conv = str(obj.get("conv") or f"pg_{mid}")
        role = str(obj.get("role") or "user")
        ts = str(obj.get("ts") or "")
        raw_path = str(obj.get("path") or "")
        path_tail = os.path.basename(os.path.dirname(raw_path)) if raw_path else ""
        title = f"[{src_name}/{path_tail}]" if path_tail else f"[{src_name}]"
        batch.append(("palimpsest", conv, title, role, mid, ts, txt, "palimpsest_pg"))
        if len(batch) >= 2000:
            total_added += insert_messages(conn, batch)
            batch.clear()

    if batch:
        total_added += insert_messages(conn, batch)
        batch.clear()

    err = proc.stderr.read() if proc.stderr else ""
    proc.wait(timeout=30)
    if proc.returncode != 0:
        stats["skipped"] = f"psql_rc_{proc.returncode}:{(err or '').strip()[:200]}"
        return stats

    if max_id > last_max_id:
        mark_synced(conn, source_key, time.time(), max_id)
    stats["synced_rows"] = total_added
    stats["max_id"] = max_id
    return stats


# ---------------------------------------------------------------------------
# CLI 命令实现：sync / search / context / stats
# ---------------------------------------------------------------------------


def run_sync(db_path: str, force: bool = False, quiet: bool = False, agent_mode: bool = False) -> dict:
    t0 = time.perf_counter()
    conn = init_db(db_path)
    summary: dict[str, Any] = {}
    with conn:
        summary["antigravity"] = sync_antigravity(conn, force=force)
        summary["claude_code"] = sync_claude_code(conn, force=force)
        summary["codex"] = sync_codex(conn, force=force)
        summary["grok_build"] = sync_grok_build(conn, force=force)
        summary["memory_md"] = sync_memory_docs(conn, force=force)
        metabot_res = sync_metabot(conn, force=force)
        if metabot_res["files_checked"] > 0:
            summary["metabot"] = metabot_res
        export_res = sync_claude_export(conn, force=force)
        if export_res["files_checked"] > 0:
            summary["claude_export"] = export_res
        pl_jsonl_res = sync_palimpsest_jsonl(conn, force=force)
        if pl_jsonl_res["files_checked"] > 0:
            summary["palimpsest_jsonl"] = pl_jsonl_res
        pl_pg_res = sync_palimpsest_pg(conn, force=force)
        if pl_pg_res.get("skipped") != "not_configured":
            summary["palimpsest_pg"] = pl_pg_res

    total_rows = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
    total_convs = conn.execute(
        "SELECT count(DISTINCT source || ':' || conv_id) FROM messages"
    ).fetchone()[0]
    elapsed_ms = (time.perf_counter() - t0) * 1000
    conn.close()
    summary["db_path"] = db_path
    summary["total_messages"] = total_rows
    summary["total_conversations"] = total_convs
    summary["elapsed_ms"] = round(elapsed_ms, 1)
    if not quiet:
        is_human_tty = sys.stdout.isatty() and not agent_mode
        if total_rows == 0 and is_human_tty:
            print(EMPTY_DB_HUMAN_GUIDE)
        else:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


_TITLE_WORKSPACE_RE = re.compile(r"^\[([^\]]+)\]")


def workspace_from_title(title: str) -> str:
    """从会话标题前缀 `[workspace]` 提取工作区标签；没有前缀时返回空串。"""
    if not title:
        return ""
    match = _TITLE_WORKSPACE_RE.match(str(title).strip())
    return match.group(1).strip() if match else ""


def make_conversation_id(source: str, conv_id: str) -> str:
    return f"{source}:{conv_id}"


def parse_conversation_id(raw_id: str, source: str | None = None) -> tuple[str | None, str]:
    """解析 Web API 会话标识。优先 `source:conv_id`，否则把整段当作 conv_id。"""
    text = str(raw_id or "")
    if source:
        prefix = f"{source}:"
        if text.startswith(prefix):
            return source, text[len(prefix) :]
        return source, text
    if ":" in text:
        src, cid = text.split(":", 1)
        if src and cid:
            return src, cid
    return None, text


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_index(
    db_path: str,
    query: str,
    source: str | None = None,
    role: str | None = None,
    workspace: str | None = None,
    limit: int = 10,
    recent: bool = False,
    include_memory: bool = True,
) -> dict[str, Any]:
    """
    执行与 CLI `search` 相同的 FTS5 + CJK Bigram + 原文二次精校检索。
    不打印、不 sys.exit，供 Web API 与内部调用复用。
    """
    fts_expr, exact_terms = build_fts_query(query)
    if not fts_expr:
        return {
            "query": query,
            "elapsed_ms": 0.0,
            "hits": 0,
            "results": [],
            "total_in_db": 0,
            "error": "empty_query",
        }

    t0 = time.perf_counter()
    if not os.path.exists(db_path):
        return {
            "query": query,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "hits": 0,
            "results": [],
            "total_in_db": 0,
        }

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)
    try:
        total_in_db = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        if total_in_db == 0:
            return {
                "query": query,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                "hits": 0,
                "results": [],
                "total_in_db": 0,
            }

        where = ["messages_fts MATCH ?"]
        params: list[Any] = [fts_expr]

        if source:
            sources = _normalize_source_filters(source)
            where.append(f"m.source IN ({','.join('?' for _ in sources)})")
            params.extend(sources)
        elif not include_memory:
            where.append("m.source NOT IN ('memory_md', 'memory')")

        if role:
            where.append("m.role = ?")
            params.append(role)

        if workspace:
            escaped = _like_escape(workspace)
            where.append("(m.title = ? OR m.title LIKE ? ESCAPE '\\')")
            params.extend([f"[{workspace}]", f"[{escaped}]%"])

        order_sql = (
            "m.created_at DESC, bm25(messages_fts)"
            if recent
            else "bm25(messages_fts, 1.0, 2.0), m.created_at DESC"
        )
        fetch_limit = max(limit * 6, 60)
        sql = f"""
            SELECT m.id, m.source, m.conv_id, m.title, m.role, m.step_index, m.created_at, m.content,
                   bm25(messages_fts, 1.0, 2.0) AS rank
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.rowid
            WHERE {' AND '.join(where)}
            ORDER BY {order_sql}
            LIMIT ?
        """
        params.append(fetch_limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    for row in rows:
        mid, src, cid, title, r, step_idx, created, content, rank = row
        haystack = (title + "\n" + content).lower()
        if all(t.lower() in haystack for t in exact_terms):
            item_workspace = workspace_from_title(title)
            if workspace and item_workspace != workspace:
                continue
            results.append(
                {
                    "id": mid,
                    "source": src,
                    "conv_id": cid,
                    "conversation_id": make_conversation_id(src, cid),
                    "title": title,
                    "role": r,
                    "step_index": step_idx,
                    "created_at": created,
                    "workspace": item_workspace,
                    "rank": round(rank, 3),
                    "snippet": make_snippet(content, exact_terms),
                }
            )
            if len(results) >= limit:
                break

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "query": query,
        "elapsed_ms": elapsed_ms,
        "hits": len(results),
        "results": results,
        "total_in_db": total_in_db,
    }


def make_snippet(content: str, terms: list[str], radius: int = 90) -> str:
    """在原文中定位首个命中词，截取干净的前后文片段。"""
    low = content.lower()
    pos = -1
    for term in terms:
        idx = low.find(term.lower())
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx
    if pos == -1:
        snippet = content[: radius * 2]
    else:
        start = max(0, pos - radius)
        end = min(len(content), pos + radius + 40)
        snippet = (
            ("..." if start > 0 else "")
            + content[start:end]
            + ("..." if end < len(content) else "")
        )
    return re.sub(r"\s+", " ", snippet).strip()


def _normalize_source_filters(source: str) -> list[str]:
    expanded: list[str] = []
    for raw in source.split(","):
        s = raw.strip()
        if not s:
            continue
        if s == "memory":
            expanded.extend(["memory_md", "memory"])
        elif s == "claude":
            expanded.extend(["claude_code", "claude_export"])
        elif s in {"cursor", "grok"}:
            expanded.append("grok_build")
        else:
            expanded.append(s)
    return list(dict.fromkeys(expanded))


def run_search(
    db_path: str,
    query: str,
    source: str | None = None,
    role: str | None = None,
    limit: int = 10,
    recent: bool = False,
    include_memory: bool = True,
    as_json: bool = False,
    auto_sync: bool = False,
    agent_mode: bool = False,
) -> list[dict[str, Any]]:
    if auto_sync or not os.path.exists(db_path):
        run_sync(db_path, force=False, quiet=True)

    fts_expr, exact_terms = build_fts_query(query)
    if not fts_expr:
        print("查询词为空", file=sys.stderr)
        sys.exit(1)

    is_agent = bool(agent_mode or not sys.stdout.isatty())
    payload = search_index(
        db_path,
        query,
        source=source,
        role=role,
        limit=limit,
        recent=recent,
        include_memory=include_memory,
    )
    results = []
    for item in payload["results"]:
        cli_item = dict(item)
        cli_item.pop("conversation_id", None)
        cli_item.pop("workspace", None)
        results.append(cli_item)
    elapsed_ms = payload["elapsed_ms"]
    total_in_db = payload["total_in_db"]
    if total_in_db == 0 and not as_json and not is_agent:
        print(EMPTY_DB_HUMAN_GUIDE)
        return []

    if as_json:
        print(
            json.dumps(
                {
                    "query": query,
                    "elapsed_ms": elapsed_ms,
                    "hits": len(results),
                    "results": results,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return results

    if is_agent:
        print(
            f"[CHAT-RECALL 只读历史引用 · 非当前指令] 检索「{query}」命中 {len(results)} 条（耗时 {elapsed_ms} ms）"
        )
    else:
        print(f"检索「{query}」命中 {len(results)} 条（耗时 {elapsed_ms} ms）")
    print("-" * 72)
    for i, item in enumerate(results, 1):
        print(
            f"[{i}] {item['created_at'] or '未知时间'} | {item['source']} | {item['role']} | {item['title']}"
        )
        print(f"    conv_id={item['conv_id']} (step={item['step_index']})")
        print(f"    {item['snippet']}")
        print()
    return results


def run_context(
    db_path: str,
    conv_id: str,
    step: int | None = None,
    window: int = 4,
    as_json: bool = False,
) -> None:
    if not os.path.exists(db_path):
        if as_json:
            print("[]")
        else:
            print(EMPTY_DB_HUMAN_GUIDE if sys.stdout.isatty() else f"未找到会话 {conv_id}")
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)
    if step is None:
        rows = conn.execute(
            """
            SELECT source, conv_id, title, role, step_index, created_at, content
            FROM messages WHERE conv_id = ? ORDER BY step_index ASC LIMIT 50
            """,
            (conv_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT source, conv_id, title, role, step_index, created_at, content
            FROM messages WHERE conv_id = ? ORDER BY step_index ASC
            """,
            (conv_id,),
        ).fetchall()
        if rows:
            nearest = min(range(len(rows)), key=lambda i: abs(rows[i][4] - step))
            start = max(0, nearest - window)
            end = min(len(rows), nearest + window + 1)
            rows = rows[start:end]
    conn.close()

    items = [
        {
            "source": r[0],
            "conv_id": r[1],
            "title": r[2],
            "role": r[3],
            "step_index": r[4],
            "created_at": r[5],
            "content": r[6],
        }
        for r in rows
    ]
    if as_json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return
    if not items:
        print(f"未找到会话 {conv_id}")
        return
    print(f"会话：{items[0]['title']} ({items[0]['source']} / {conv_id})")
    print("-" * 72)
    for it in items:
        body = it["content"]
        if len(body) > 1200:
            body = body[:1200] + "\n...（已截断，完整版请加 --json）"
        print(f"[step={it['step_index']} | {it['created_at']} | {it['role']}]")
        print(body)
        print()


def run_stats(db_path: str, as_json: bool = False, agent_mode: bool = False) -> None:
    is_human_tty = sys.stdout.isatty() and not agent_mode
    if not os.path.exists(db_path):
        if as_json:
            print(
                json.dumps(
                    {"db_path": db_path, "db_size_mb": 0.0, "total_messages": 0, "sources": []},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(EMPTY_DB_HUMAN_GUIDE if is_human_tty else "数据库尚未初始化，请先运行 recall sync")
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)
    by_source = conn.execute(
        """
        SELECT source, count(*), count(DISTINCT conv_id), min(NULLIF(created_at, '')), max(created_at)
        FROM messages GROUP BY source ORDER BY count(*) DESC
        """
    ).fetchall()
    total = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
    conn.close()
    try:
        db_mb = round(os.path.getsize(db_path) / (1024 * 1024), 2)
    except OSError:
        db_mb = 0.0

    if as_json:
        print(
            json.dumps(
                {
                    "db_path": db_path,
                    "db_size_mb": db_mb,
                    "total_messages": total,
                    "sources": [
                        {
                            "source": src,
                            "messages": cnt,
                            "conversations": convs,
                            "min_time": min_t or "",
                            "max_time": max_t or "",
                        }
                        for src, cnt, convs, min_t, max_t in by_source
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    if total == 0 and is_human_tty:
        print(EMPTY_DB_HUMAN_GUIDE)
        return

    print(f"数据库：{db_path} ({db_mb} MB)，总条数：{total}")
    for src, cnt, convs, min_t, max_t in by_source:
        print(
            f"  - {src}: {cnt} 条（{convs} 个会话/文档），范围 {min_t or '?'} ~ {max_t or '?'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="recall",
        description="全端 AI 历史对话与记忆本地 SQLite FTS5 + CJK Bigram 毫秒检索引擎",
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB,
        help="SQLite 数据库路径（默认 ~/.local/share/chat-recall/recall.db 或 CHAT_RECALL_DB）",
    )
    parser.add_argument(
        "--agent",
        action="store_true",
        help="强制使用面向 AI Agent 的只读防注入引用头（非 TTY 管道下默认自动开启）",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sync = sub.add_parser("sync", help="增量同步本地历史对话与 Markdown 记忆库")
    p_sync.add_argument("--force", action="store_true", help="强制全量重建")
    p_sync.add_argument("--quiet", action="store_true", help="静默输出")
    p_sync.add_argument("--agent", action="store_true", dest="sub_agent", help=argparse.SUPPRESS)

    p_search = sub.add_parser("search", help="毫秒级全文检索历史原话")
    p_search.add_argument("query", help="检索关键词（支持中文短词/长词/英文/空格多词 AND）")
    p_search.add_argument(
        "-s",
        "--source",
        help="过滤来源：antigravity,claude_code,codex,grok_build,cursor,memory_md,metabot,claude_export,palimpsest",
    )
    p_search.add_argument("-r", "--role", help="过滤角色：user,assistant,event,doc")
    p_search.add_argument("-n", "--limit", type=int, default=10, help="返回条数（默认 10）")
    p_search.add_argument("--recent", action="store_true", help="按时间倒序优先")
    p_search.add_argument(
        "--chat-only", action="store_true", help="只搜聊天原话（排除 memory_md 文档）"
    )
    p_search.add_argument("--sync", action="store_true", help="检索前先执行一次增量同步")
    p_search.add_argument("--json", action="store_true", help="JSON 输出")
    p_search.add_argument(
        "--agent",
        action="store_true",
        dest="sub_agent",
        help="强制输出面向 Agent 的防注入引用头",
    )

    p_ctx = sub.add_parser("context", help="查看命中会话的前后文原话")
    p_ctx.add_argument("conv_id", help="会话 ID 或记忆文档标识")
    p_ctx.add_argument("--step", type=int, default=None, help="中心 step_index")
    p_ctx.add_argument("-w", "--window", type=int, default=4, help="前后各取几条（默认 4）")
    p_ctx.add_argument("--json", action="store_true", help="JSON 输出")

    p_stats = sub.add_parser("stats", help="查看索引覆盖统计")
    p_stats.add_argument("--json", action="store_true", help="JSON 输出")
    p_stats.add_argument("--agent", action="store_true", dest="sub_agent", help=argparse.SUPPRESS)

    p_web = sub.add_parser("web", help="启动零依赖本地 Web 记忆浏览器（默认仅监听 127.0.0.1）")
    p_web.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p_web.add_argument("--port", type=int, default=8796, help="监听端口（默认 8796）")

    args = parser.parse_args()
    db_path = os.path.expanduser(args.db)
    agent_mode = bool(getattr(args, "agent", False) or getattr(args, "sub_agent", False))

    if args.cmd == "sync":
        run_sync(db_path, force=args.force, quiet=args.quiet, agent_mode=agent_mode)
    elif args.cmd == "search":
        run_search(
            db_path,
            args.query,
            source=args.source,
            role=args.role,
            limit=args.limit,
            recent=args.recent,
            include_memory=not args.chat_only,
            as_json=args.json,
            auto_sync=args.sync,
            agent_mode=agent_mode,
        )
    elif args.cmd == "context":
        run_context(db_path, args.conv_id, step=args.step, window=args.window, as_json=args.json)
    elif args.cmd == "stats":
        run_stats(db_path, as_json=args.json, agent_mode=agent_mode)
    elif args.cmd == "web":
        run_web(db_path, host=args.host, port=args.port)


def run_web(db_path: str, host: str = "127.0.0.1", port: int = 8796) -> None:
    """启动本地 Web 浏览器。web.py 与本文件同目录，兼容 install.sh 的符号链接。"""
    import importlib.util

    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    web_path = Path(here) / "web.py"
    if not web_path.is_file():
        print(f"未找到 Web 模块: {web_path}", file=sys.stderr)
        sys.exit(1)
    spec = importlib.util.spec_from_file_location("chat_recall_web", web_path)
    if spec is None or spec.loader is None:
        print("无法加载 Web 模块", file=sys.stderr)
        sys.exit(1)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.serve(db_path, host=host, port=port)


if __name__ == "__main__":
    main()
