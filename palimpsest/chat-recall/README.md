# chat-recall · 零依赖全端 AI 记忆毫秒级检索引擎

`chat-recall` 是留白（Palimpsest）体系中的**轻量单文件记忆检索引擎**，仅依赖 Python 3.10+ 标准库内置的 `sqlite3`（FTS5），无需安装任何第三方包、无需启动数据库服务、零大模型 Token 消耗，即可把散落在本机各处的 AI 编程助手对话实时去噪并存入本地全文索引库。

## 核心特性

1. **单机开箱直扫五大原生数据源**：
   - `antigravity`：`~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` + `conversation_summaries.db`
   - `claude_code`：`~/.claude/projects/**/*.jsonl`（自动剥离 `tool_use` / `tool_result`、`thinking` 与 `isMeta` 系统注入）
   - `codex`：`~/.codex/sessions/**/*.jsonl`（自动剥离函数调用、`reasoning` 与 `<INSTRUCTIONS>` 环境包装）
   - `grok_build`：`~/.grok/agent-host-daemon/sessions/<sessionId>/{meta.json,session.sqlite}` 与 `~/.cursor/projects/*/agent-transcripts/` 下的 JSONL。同一 `sessionId` 只索引一次：有序 JSONL 优先，缺失时再只读打开 `session.sqlite` 提取 `user` / `assistant` 正文，并剔除 `tool-call`、system/tool 角色与 `<user_query>` 等包装标签。检索过滤可用 `-s grok_build` 或 `-s cursor`。
   - `memory_md`：`~/.claude/projects/*/memory/*.md`、`~/.agents/memory/*.md` 及 `CHAT_RECALL_MEMORY_DIRS`
2. **跨会话主动联想与双目录 Skill 挂载**：
   - `--install-skill` 同时安装技能至 `~/.agents/skills/chat-recall/` 与 `~/.claude/skills/chat-recall/`；
   - `--enable-proactive` 幂等为 Gemini / Claude Code / Codex 挂载跨会话灵感主动检索准则，开启新对话探讨创作、壁纸审美或技术偏好时自动联想数月前的历史原话。
3. **SQLite FTS5 + CJK Bigram + 二次原文精校**：
   - 连续汉字展开为双字 Bigram（4 字以内兼顾单字）并采用相邻短语 `MATCH`，最后做原文子串二次精校——十几万条跨端对话检索耗时通常在 2~15 ms 且零误报。
4. **抗畸形日志 Fuzz 加固**：对无权限文件、并发删除、非字典 JSON 行、非数字步骤号及毫秒/微秒/纳秒级时间戳均做安全容错，绝不因单行脏日志中断同步。

## 10 秒快速上手

### macOS / Linux

```bash
cd chat-recall

# 一键安装 recall 到 ~/.local/bin、双目录挂载 Skill、开启跨会话主动联想并注册每 10 分钟零 Token 自动同步
./install.sh --install-skill --enable-proactive --schedule

# 首次建立索引并查看统计（若 ~/.local/bin 已在 PATH 中可直接敲 recall，否则直接调 ~/.local/bin/recall）
~/.local/bin/recall sync
~/.local/bin/recall stats

# 毫秒级中日英混合检索
~/.local/bin/recall search "FTS5 分词" --chat-only
~/.local/bin/recall context <conv_id> --step <step_index> -w 4

# 启动仅本机可访问的零依赖网页浏览器（默认 http://127.0.0.1:8796）
~/.local/bin/recall web
~/.local/bin/recall web --host 127.0.0.1 --port 8796
```

> 提示：若使用 macOS `--schedule` 后台定时同步，请勿将仓库放在 `~/Downloads`、`~/Desktop` 或 `~/Documents` 等受 macOS TCC 权限保护的目录，推荐放在 `~/Projects/` 或 `~/.local/share/`。

### Windows (PowerShell)

```powershell
cd chat-recall

# 生成 recall.cmd、双目录挂载 Skill、开启主动联想并注册每 10 分钟计划任务
powershell -ExecutionPolicy Bypass -File .\install.ps1 -InstallSkill -EnableProactive -Schedule

# 首次同步与统计
& "$HOME\.local\bin\recall.cmd" sync
& "$HOME\.local\bin\recall.cmd" stats
```

## 环境变量参考

- `CHAT_RECALL_DB`：自定义 SQLite 数据库路径（默认 `~/.local/share/chat-recall/recall.db`）
- `CHAT_RECALL_ANTIGRAVITY_HOME`：自定义 Antigravity 数据根目录（默认 `~/.gemini/antigravity`）
- `CHAT_RECALL_CLAUDE_PROJECTS_DIR`：自定义 Claude Code 项目日志目录（默认 `~/.claude/projects`）
- `CHAT_RECALL_CODEX_SESSIONS_DIR`：自定义 Codex 会话日志目录（默认 `~/.codex/sessions`）
- `CHAT_RECALL_GROK_SESSIONS_DIR`：自定义 Grok Build 会话目录（默认 `~/.grok/agent-host-daemon/sessions`）
- `CHAT_RECALL_CURSOR_PROJECTS_DIR`：自定义 Cursor 项目目录（默认 `~/.cursor/projects`，扫描 `*/agent-transcripts/**/*.jsonl`）
- `CHAT_RECALL_MEMORY_DIRS`：额外 Markdown 记忆目录列表（macOS / Linux 下以英文冒号 `:` 分隔；**Windows 下以英文分号 `;` 分隔**）
- `CHAT_RECALL_METABOT_JSONL`：额外 Bot JSONL 日志路径列表（macOS / Linux 以 `:` 分隔；**Windows 以 `;` 分隔**）
- `CHAT_RECALL_CLAUDE_EXPORT_JSON`：可选导入 Claude 网页版导出的 `conversations.json`
- `CHAT_RECALL_PALIMPSEST_DSN`：可选增量同步留白 PostgreSQL（例如 `postgresql://127.0.0.1:55432/palimpsest`）
- `CHAT_RECALL_PALIMPSEST_JSONL`：可选导入留白清洗导出的 JSONL 文件

## Grok Build / Cursor 说明

本地 Grok Build 会话库只保存对话正文与标题、时间、工作区路径等元数据，**不包含**每轮 API `input_tokens` / `output_tokens`。因此 `chat-recall` 只做记忆检索，不会向 `ai-token-ledger` 伪造 Token 用量。

## 本地网页浏览器 `recall web`

`recall web` 用 Python 标准库 `http.server` 启动只读记忆浏览器，继续读取同一份 `recall.db`，无需 pip / npm。默认绑定 `127.0.0.1:8796`，避免把对话索引暴露到局域网。

页面提供：

- 总消息数、会话数，以及 `grok_build` / `codex` / `claude_code` / `antigravity` / `memory_md` 分源统计
- 「立即同步 (Sync)」按钮：`POST /api/sync` 触发增量 `sync` 并刷新计数（校验本机 Host / Origin，并要求自定义头 `X-Recall-Request: 1`）
- 即时全文检索（复用 FTS5 + CJK Bigram），可按来源、角色、工作区过滤
- 左侧会话列表（按最近时间排序）与右侧按时间顺序展开的对话详情；从检索命中打开时会跳到并高亮对应消息
- 前端对用户 / 助手原文做 HTML 转义，避免 XSS

```bash
python3 recall.py web
python3 recall.py web --host 127.0.0.1 --port 8796
```

常用接口：`GET /api/stats`、`GET /api/conversations`、`GET /api/conversations/<source:conv_id>`、`GET /api/search?q=`、`POST /api/sync`。

单元测试（纯标准库）：

```bash
python3 -m unittest discover -s tests -v
```
