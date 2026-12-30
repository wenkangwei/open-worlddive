#!/usr/bin/env python3
"""notify-queue SQLite 存储层（仅标准库）。

数据默认落 .agent/data/skills/hardware/phone-use/notify-queue/queue.sqlite
（目录法：skill 目录不放运行数据；NOTIFY_QUEUE_DB 可覆盖，测试用临时库）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]          # skills/hardware/phone-use
REPO = Path(__file__).resolve().parents[5]                # 仓库根
DEFAULT_DB = (REPO / ".agent/data/skills/hardware/phone-use/notify-queue/queue.sqlite")

DEFAULT_SETTINGS = {
    "ingest_packages": "com.tencent.mm",     # 默认只收微信；逗号分隔包名，* 表示全收
    "initial_lookback_s": "300",             # 首次启动只把最近 N 秒的通知入池为 pooled，更早记为 baseline
    "threshold": "10",                       # 粗筛通过阈值
    "top_k": "5",                            # 每轮最多进 Niji 精筛的会话数
    "worker_batch": "1",                     # 每轮 worker 最多处理任务数（串行）
    "worker_timeout_s": "240",               # worker 单次 agent 调用超时秒数（超时会 cancel bridge 会话）
    "mention_markers": "@,[有人@我],有人@我",
    "mention_only_exempt": "",              # 逗号分隔联系人/群名片段：命中者不受 mention_only 限制（如饲主私聊 Alex）
    "quiet_hours_penalty": "-20",            # 静默时段扣分（白名单 +30 可抵消）
    "summary_max_chars": "800",
    "filter_enabled": "1",                 # 0 = 关闭粗筛+精筛：入池后直接 queued 交给 Niji worker
    "fine_filter_enabled": "1",
    "agent_enabled": "0",                    # 默认关闭 agent 调用：只入池/召回/粗筛观察
    "auto_reply_enabled": "0",               # 默认不自动发微信；开启且命中 auto_reply_contact 才可自动回
    "auto_reply_all": "0",                   # 1 = 自动回复不限 auto_reply_contact 白名单（仍需 auto_reply_enabled=1）
    "home_after_worker": "1",                # worker 处理完让手机回桌面（微信退后台→新消息继续产生通知）
    "paused": "0",
    "bridge_url": "http://127.0.0.1:8791",
    "agent_session_triage": "",
    "agent_session_worker": "",
    "agent_session_triage_calls": "0",       # 当前专用会话已调用次数
    "agent_session_worker_calls": "0",
    "agent_session_max_calls": "20",         # 专用会话调用 N 次后自动轮换（0=不轮换）
    "initialized": "0",
    "last_poll_at": "",
    "last_poll_ok": "",
    "last_poll_error": "",
    # ---- 会话记忆 / 过期清理（prune 机制已实现但未自动启用） ----
    "raw_message_ttl_hours": "72",           # 原始消息保留小时数
    "raw_keep_last": "20",                   # 每会话至少保留最近 N 条消息（TTL 前不删）
    "thread_summary_max_chars": "600",       # 会话摘要最大字符数
    "closed_thread_ttl_days": "30",          # 关闭会话超过 N 天清理摘要/记忆/消息
    "task_retention_days": "14",             # 已结束任务/pool 保留天数
    "event_retention_days": "90",            # 审计事件保留天数
    "summarize_on_exit": "1",                # worker 结束时回写会话摘要（worker 返回 thread_summary 优先）
    # ---- 单一驾驶员：队列任务走 Niji 主会话 + 手机控制租约 ----
    "niji_main_session_id": "",              # Niji 主会话 bridge session id（空=自动选最新 Niji Phone 会话）
    "driver_lease_ttl_s": "600",             # 手机控制租约过期秒数
    "bubble_status_enabled": "1",            # worker 状态联动手机气泡表情（thinking/happy/pout/default）
    "bubble_status_messages": "1",           # worker 状态消息写入手机 App ChatHub（可见执行状态）
    "quick_ack_enabled": "1",                # 长任务先给联系人发一句简短确认（Niji 按 SOP 执行）
    "niji_work_session_id": "",              # Niji 工作会话（队列任务专用，避免堵住用户实时聊天）
    "worker_session_max_turns": "20",        # 工作会话累计轮数达到后自动轮换
    "call_policy": "needs_user",             # 通话类通知策略：needs_user=不静默跳过并主动提醒用户；skip=可跳过
}

RULE_KINDS = (
    "include_contact",     # +weight（默认 +30）：联系人/群名包含 target
    "exclude_contact",     # 直接过滤：联系人/群名包含 target
    "include_keyword",     # +weight（默认 +10）：消息含 target
    "exclude_keyword",     # 直接过滤：消息含 target
    "mention_only",        # target 匹配会话时，必须含提及标记，否则过滤；命中则 +weight（默认 +15）
    "quiet_hours",         # target="23:00-08:00"，时段内 fixed penalty（weight 默认取 quiet_hours_penalty）
    "auto_reply_contact",  # 仅用于 worker 策略：该联系人允许自动回复（需 auto_reply_enabled=1）
    "require_keyword",     # 仅查看含关键词的消息（target 支持 | 分隔多个可选词）；否则 filtered_out
)
DEFAULT_RULE_WEIGHTS = {
    "include_contact": 30.0,
    "include_keyword": 10.0,
    "mention_only": 15.0,
}


def now_ms() -> int:
    return int(time.time() * 1000)


def now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def default_db() -> Path:
    env = os.environ.get("NOTIFY_QUEUE_DB")
    return Path(env).expanduser() if env else DEFAULT_DB


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path).expanduser() if db_path else default_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fp TEXT UNIQUE NOT NULL,
        thread_key TEXT NOT NULL,
        notif_key TEXT,
        title TEXT,
        text TEXT,
        big_text TEXT,
        post_time INTEGER,
        ingested_at INTEGER NOT NULL,
        removed INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL DEFAULT 'pooled',
        task_id INTEGER,
        score REAL,
        score_detail TEXT,
        filter_reason TEXT,
        raw TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_pool_state ON pool(state);
    CREATE INDEX IF NOT EXISTS idx_pool_thread ON pool(thread_key);
    CREATE INDEX IF NOT EXISTS idx_pool_notifkey ON pool(notif_key);

    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_key TEXT NOT NULL,
        title TEXT,
        item_ids TEXT NOT NULL,
        summary TEXT,
        msg_count INTEGER NOT NULL DEFAULT 1,
        score REAL NOT NULL DEFAULT 0,
        score_detail TEXT,
        status TEXT NOT NULL DEFAULT 'pending_triage',
        priority TEXT NOT NULL DEFAULT 'normal',
        reason TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        result TEXT,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
    CREATE INDEX IF NOT EXISTS idx_tasks_thread ON tasks(thread_key);

    CREATE TABLE IF NOT EXISTS rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '',
        weight REAL,
        enabled INTEGER NOT NULL DEFAULT 1,
        note TEXT,
        app TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS channels (
        pkg TEXT PRIMARY KEY,
        app TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        auto_reply INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        kind TEXT NOT NULL,
        ref_id INTEGER,
        detail TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);

    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS threads (
        thread_id TEXT PRIMARY KEY,
        app TEXT NOT NULL,
        thread_key TEXT NOT NULL,
        title TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'idle',
        last_activity_at INTEGER NOT NULL DEFAULT 0,
        summary TEXT NOT NULL DEFAULT '',
        summary_updated_at INTEGER NOT NULL DEFAULT 0,
        worker_session_id TEXT NOT NULL DEFAULT '',
        worker_session_calls INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL,
        direction TEXT NOT NULL,
        sender TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL,
        ts INTEGER NOT NULL,
        fp TEXT UNIQUE NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        task_id INTEGER,
        created_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_messages_thread_ts ON messages(thread_id, ts, id);

    CREATE TABLE IF NOT EXISTS thread_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL,
        note TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        task_id INTEGER,
        created_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_thread_memory_thread ON thread_memory(thread_id, id);

    CREATE TABLE IF NOT EXISTS driver_lease (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        owner TEXT NOT NULL,
        task_id INTEGER,
        acquired_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL
    );

    CREATE VIEW IF NOT EXISTS thread_brief AS
        SELECT t.thread_id, t.app, t.title, t.status, t.summary,
               t.last_activity_at,
               (SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.thread_id) AS message_count,
               (SELECT COUNT(*) FROM tasks k WHERE k.thread_id = t.thread_id
                  AND k.status IN ('pending_triage','queued','processing','deferred')) AS open_tasks
        FROM threads t;
    """)
    _migrate(conn)
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    _seed_channels(conn)


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


KNOWN_CHANNELS = {
    "wechat": {"pkg": "com.tencent.mm", "label": "微信", "aliases": ["微信", "wechat", "weixin", "wx"]},
    "bilibili": {"pkg": "tv.danmaku.bili", "label": "B站", "aliases": ["b站", "bilibili", "哔哩哔哩"]},
    "zhihu": {"pkg": "com.zhihu.android", "label": "知乎", "aliases": ["知乎", "zhihu"]},
    "douyin": {"pkg": "com.ss.android.ugc.aweme", "label": "抖音", "aliases": ["抖音", "douyin", "tiktok"]},
    "xiaohongshu": {"pkg": "com.xingin.xhs", "label": "小红书", "aliases": ["小红书", "xhs", "xiaohongshu"]},
    "weibo": {"pkg": "com.sina.weibo", "label": "微博", "aliases": ["微博", "weibo"]},
    "x": {"pkg": "com.twitter.android", "label": "X", "aliases": ["x", "twitter", "推特"]},
    "linkedin": {"pkg": "com.linkedin.android", "label": "LinkedIn", "aliases": ["linkedin", "领英"]},
    "facebook": {"pkg": "com.facebook.katana", "label": "Facebook", "aliases": ["facebook", "fb", "脸书"]},
    "whatsapp": {"pkg": "com.whatsapp", "label": "WhatsApp", "aliases": ["whatsapp", "wa"]},
    "discord": {"pkg": "com.discord", "label": "Discord", "aliases": ["discord"]},
    "xianyu": {"pkg": "com.taobao.idlefish", "label": "闲鱼", "aliases": ["闲鱼", "xianyu", "idlefish"]},
}
_PKG_TO_APP = {v["pkg"]: k for k, v in KNOWN_CHANNELS.items()}


def app_from_package(pkg: str) -> str:
    pkg = (pkg or "").strip()
    if pkg in _PKG_TO_APP:
        return _PKG_TO_APP[pkg]
    if pkg.startswith("tv.danmaku.bili"):
        return "bilibili"
    if pkg == "com.tencent.mm":
        return "wechat"
    return pkg.split(".")[-1] if pkg else "unknown"


def resolve_channel_ref(raw: str) -> tuple[str, str, str]:
    """把 app 名/中文别名/包名解析为 (pkg, app, label)；未知包名也可作为自定义 channel。"""
    v = (raw or "").strip()
    if not v:
        raise ValueError("需要 app 名或 package 名")
    vl = v.lower()
    for app, cfg in KNOWN_CHANNELS.items():
        if vl == app or vl == cfg["pkg"].lower() or vl in {a.lower() for a in cfg["aliases"]} or vl == cfg["label"].lower():
            return cfg["pkg"], app, cfg["label"]
    if "." in v:
        return v, app_from_package(v), v
    raise ValueError(f"未知 App/通道：{raw}（可用已知: {', '.join(KNOWN_CHANNELS)}；或直接传 package_name）")


def _seed_channels(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] > 0:
        return
    raw_pkgs = get_setting(conn, "ingest_packages", "com.tencent.mm")
    pkgs = [p.strip() for p in raw_pkgs.split(",") if p.strip()]
    if not pkgs:
        pkgs = ["com.tencent.mm"]
    # 微信沿用旧自动回复策略；其他新通道默认 auto_reply=0，需显式开启
    now = now_ms()
    for pkg in pkgs:
        if pkg == "*":
            conn.execute(
                "INSERT OR IGNORE INTO channels(pkg, app, label, enabled, auto_reply, created_at, updated_at) "
                "VALUES ('*', 'all', '全部应用', 1, 0, ?, ?)", (now, now))
            continue
        app = app_from_package(pkg)
        label = KNOWN_CHANNELS.get(app, {}).get("label", pkg)
        auto = 1 if app == "wechat" else 0
        conn.execute(
            "INSERT OR IGNORE INTO channels(pkg, app, label, enabled, auto_reply, created_at, updated_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?)", (pkg, app, label, auto, now, now))
    conn.commit()


def _sync_channels_from_setting(conn: sqlite3.Connection) -> None:
    """兼容旧 ingest_packages 接口：配置变更时同步 channels 启用状态（保留 auto_reply/label）。"""
    raw = get_setting(conn, "ingest_packages", "com.tencent.mm")
    pkgs = [p.strip() for p in raw.split(",") if p.strip()]
    now = now_ms()
    existing = {r["pkg"]: r for r in conn.execute("SELECT * FROM channels").fetchall()}
    for pkg in pkgs:
        if pkg in existing:
            if not existing[pkg]["enabled"]:
                conn.execute("UPDATE channels SET enabled=1, updated_at=? WHERE pkg=?", (now, pkg))
            continue
        app = app_from_package(pkg)
        label = KNOWN_CHANNELS.get(app, {}).get("label", pkg)
        conn.execute(
            "INSERT OR IGNORE INTO channels(pkg, app, label, enabled, auto_reply, created_at, updated_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?)", (pkg, app, label, 1 if app == "wechat" else 0, now, now))
    for pkg, row in existing.items():
        if pkg not in pkgs and row["enabled"]:
            conn.execute("UPDATE channels SET enabled=0, updated_at=? WHERE pkg=?", (now, pkg))
    conn.commit()


def _write_ingest_packages(conn: sqlite3.Connection) -> None:
    pkgs = [r["pkg"] for r in conn.execute(
        "SELECT pkg FROM channels WHERE enabled=1 ORDER BY pkg").fetchall()]
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('ingest_packages', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (",".join(pkgs),))
    conn.commit()


def enabled_channel_packages(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT pkg FROM channels WHERE enabled=1 ORDER BY pkg").fetchall()
    if rows:
        return [r["pkg"] for r in rows]
    raw = get_setting(conn, "ingest_packages", "com.tencent.mm")
    return [p.strip() for p in raw.split(",") if p.strip()]


def get_channel(conn: sqlite3.Connection, ref: str) -> dict | None:
    v = (ref or "").strip()
    if not v:
        return None
    try:
        pkg, app, _ = resolve_channel_ref(v)
    except ValueError:
        pkg, app = v, v
    row = conn.execute("SELECT * FROM channels WHERE pkg=? OR app=?", (pkg, app)).fetchone()
    if row is None and app:
        row = conn.execute("SELECT * FROM channels WHERE app=?", (app,)).fetchone()
    return row_to_dict(row) if row else None


def list_channels(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM channels ORDER BY app, pkg").fetchall():
        d = row_to_dict(r)
        d["enabled"] = bool(d.get("enabled"))
        d["auto_reply"] = bool(d.get("auto_reply"))
        out.append(d)
    return out


def add_channel(conn: sqlite3.Connection, app: str = "", package: str = "",
                label: str = "", auto_reply: bool = False) -> dict:
    ref = (package or app or "").strip()
    if not ref:
        raise ValueError("channel_add 需要 app 或 package_name")
    pkg, app_key, default_label = resolve_channel_ref(ref)
    label = (label or default_label or pkg).strip()
    now = now_ms()
    existing = conn.execute("SELECT * FROM channels WHERE pkg=?", (pkg,)).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE channels SET app=?, label=?, enabled=1, auto_reply=?, updated_at=? WHERE pkg=?",
            (app_key, label, 1 if auto_reply else existing["auto_reply"], now, pkg))
    else:
        conn.execute(
            "INSERT INTO channels(pkg, app, label, enabled, auto_reply, created_at, updated_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?)",
            (pkg, app_key, label, 1 if auto_reply else 0, now, now))
    conn.commit()
    _write_ingest_packages(conn)
    add_event(conn, "channel_added", None, {"pkg": pkg, "app": app_key, "label": label,
                                            "auto_reply": bool(auto_reply)})
    return get_channel(conn, pkg)


def set_channel(conn: sqlite3.Connection, ref: str, enabled: bool | None = None,
                auto_reply: bool | None = None, label: str | None = None) -> dict:
    row = get_channel(conn, ref)
    if row is None:
        raise ValueError(f"通道不存在: {ref}（先 channel_add）")
    pkg = row["pkg"]
    sets = []
    args: list = []
    if enabled is not None:
        sets.append("enabled=?")
        args.append(1 if enabled else 0)
    if auto_reply is not None:
        sets.append("auto_reply=?")
        args.append(1 if auto_reply else 0)
    if label is not None and label.strip():
        sets.append("label=?")
        args.append(label.strip())
    if not sets:
        raise ValueError("channel_set 需要 enabled / auto_reply / label 至少一项")
    sets.append("updated_at=?")
    args.append(now_ms())
    args.append(pkg)
    conn.execute(f"UPDATE channels SET {', '.join(sets)} WHERE pkg=?", args)
    conn.commit()
    _write_ingest_packages(conn)
    add_event(conn, "channel_updated", None, {"pkg": pkg, "enabled": enabled,
                                              "auto_reply": auto_reply, "label": label})
    return get_channel(conn, pkg)


def thread_id_for(app: str, thread_key: str) -> str:
    return f"{app}:{thread_key}"


def _migrate(conn: sqlite3.Connection) -> None:
    """兼容旧库：补 app/thread_id 列、回填 threads/messages。"""
    _ensure_column(conn, "pool", "app", "TEXT DEFAULT ''")
    _ensure_column(conn, "pool", "thread_id", "TEXT DEFAULT ''")
    _ensure_column(conn, "tasks", "thread_id", "TEXT DEFAULT ''")
    _ensure_column(conn, "rules", "app", "TEXT NOT NULL DEFAULT ''")
    now = now_ms()
    rows = conn.execute(
        "SELECT id, thread_key, title, raw, post_time, ingested_at FROM pool "
        "WHERE thread_id IS NULL OR thread_id=''"
    ).fetchall()
    for r in rows:
        pkg = ""
        try:
            raw = json.loads(r["raw"] or "{}")
            pkg = str(raw.get("package_name") or "")
        except (ValueError, TypeError):
            pass
        app = app_from_package(pkg)
        tid = thread_id_for(app, r["thread_key"])
        conn.execute("UPDATE pool SET app=?, thread_id=? WHERE id=?", (app, tid, r["id"]))
    rows = conn.execute(
        "SELECT id, thread_key, title, thread_id FROM tasks WHERE thread_id IS NULL OR thread_id=''"
    ).fetchall()
    for r in rows:
        tid = r["thread_id"]
        if not tid:
            prow = conn.execute(
                "SELECT thread_id FROM pool WHERE task_id=? AND thread_id<>'' LIMIT 1", (r["id"],)
            ).fetchone()
            tid = prow["thread_id"] if prow else thread_id_for("wechat", r["thread_key"])
        conn.execute("UPDATE tasks SET thread_id=? WHERE id=?", (tid, r["id"]))
    # 为已有 pool/task 建 threads 行
    for r in conn.execute(
        "SELECT thread_id, app, thread_key, title, MAX(post_time) AS last_ts FROM pool "
        "WHERE thread_id<>'' GROUP BY thread_id"
    ).fetchall():
        tid = r["thread_id"]
        conn.execute(
            "INSERT OR IGNORE INTO threads(thread_id, app, thread_key, title, status, last_activity_at, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'idle', ?, ?, ?)",
            (tid, r["app"] or "wechat", r["thread_key"], r["title"] or "", r["last_ts"] or 0, now, now),
        )
    for r in conn.execute(
        "SELECT thread_id, title FROM tasks WHERE thread_id<>'' GROUP BY thread_id"
    ).fetchall():
        app = (r["thread_id"].split(":", 1)[0] or "wechat")
        tkey = r["thread_id"].split(":", 1)[1] if ":" in r["thread_id"] else r["thread_id"]
        conn.execute(
            "INSERT OR IGNORE INTO threads(thread_id, app, thread_key, title, status, last_activity_at, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'idle', ?, ?, ?)",
            (r["thread_id"], app, tkey, r["title"] or "", now, now, now),
        )
    # 回填入站消息（幂等：fp 前缀 in:）
    conn.execute(
        "INSERT OR IGNORE INTO messages(thread_id, direction, sender, text, ts, fp, source, created_at) "
        "SELECT thread_id, 'in', title, COALESCE(NULLIF(text,''), big_text), post_time, 'in:' || fp, "
        "'pool_backfill', ingested_at FROM pool "
        "WHERE thread_id<>'' AND state IN ('pooled','assigned','done','needs_user','skipped','filtered_out') "
        "AND COALESCE(NULLIF(text,''), big_text) <> ''"
    )
    conn.commit()


def upsert_thread(conn: sqlite3.Connection, thread_id: str, app: str, thread_key: str,
                  title: str = "", status: str | None = None, ts: int | None = None) -> dict:
    now = now_ms()
    ts = now if ts is None else int(ts)
    row = conn.execute("SELECT * FROM threads WHERE thread_id=?", (thread_id,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO threads(thread_id, app, thread_key, title, status, last_activity_at, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (thread_id, app, thread_key, title or "", status or "idle", ts, now, now),
        )
    else:
        new_title = title or row["title"] or ""
        new_status = status if status is not None else row["status"]
        conn.execute(
            "UPDATE threads SET app=?, thread_key=?, title=?, status=?, "
            "last_activity_at=MAX(last_activity_at, ?), updated_at=? WHERE thread_id=?",
            (app, thread_key, new_title, new_status, ts, now, thread_id),
        )
    conn.commit()
    return row_to_dict(conn.execute("SELECT * FROM threads WHERE thread_id=?", (thread_id,)).fetchone())


def add_message(conn: sqlite3.Connection, thread_id: str, direction: str, sender: str,
                text: str, ts: int, fp: str, source: str = "", task_id: int | None = None) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO messages(thread_id, direction, sender, text, ts, fp, source, task_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (thread_id, direction, sender or "", text or "", int(ts), fp, source, task_id, now_ms()),
    )
    if cur.rowcount:
        conn.execute("UPDATE threads SET last_activity_at=MAX(last_activity_at, ?), updated_at=? "
                     "WHERE thread_id=?", (int(ts), now_ms(), thread_id))
    conn.commit()
    return bool(cur.rowcount)


def thread_context(conn: sqlite3.Connection, thread_id: str, limit: int = 12) -> dict:
    row = conn.execute("SELECT * FROM threads WHERE thread_id=?", (thread_id,)).fetchone()
    th = row_to_dict(row) or {"thread_id": thread_id, "summary": "", "title": "", "app": ""}
    msgs = conn.execute(
        "SELECT direction, sender, text, ts FROM messages WHERE thread_id=? "
        "ORDER BY ts DESC, id DESC LIMIT ?", (thread_id, int(limit))
    ).fetchall()
    return {
        "thread": th,
        "summary": th.get("summary") or "",
        "messages": [row_to_dict(m) for m in reversed(msgs)],
    }


def set_thread_summary(conn: sqlite3.Connection, thread_id: str, summary: str) -> None:
    max_chars = get_setting_int(conn, "thread_summary_max_chars", 600)
    text = (summary or "").strip()
    if max_chars > 0 and len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    conn.execute("UPDATE threads SET summary=?, summary_updated_at=?, updated_at=? WHERE thread_id=?",
                 (text, now_ms(), now_ms(), thread_id))
    conn.commit()


def add_thread_memory(conn: sqlite3.Connection, thread_id: str, note: str,
                      source: str = "", task_id: int | None = None) -> bool:
    note = (note or "").strip()
    if not note:
        return False
    exists = conn.execute("SELECT 1 FROM thread_memory WHERE thread_id=? AND note=? LIMIT 1",
                          (thread_id, note)).fetchone()
    if exists:
        return False
    conn.execute("INSERT INTO thread_memory(thread_id, note, source, task_id, created_at) "
                 "VALUES (?, ?, ?, ?, ?)", (thread_id, note, source, task_id, now_ms()))
    conn.commit()
    return True


def list_threads(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM thread_brief ORDER BY last_activity_at DESC, thread_id ASC LIMIT ?",
        (int(limit),)
    ).fetchall()
    return [row_to_dict(r) for r in rows]


def get_thread_detail(conn: sqlite3.Connection, thread_id: str, message_limit: int = 30) -> dict | None:
    row = conn.execute("SELECT * FROM threads WHERE thread_id=?", (thread_id,)).fetchone()
    if row is None:
        return None
    t = row_to_dict(row)
    t["memory"] = [row_to_dict(r) for r in conn.execute(
        "SELECT id, note, source, task_id, created_at FROM thread_memory WHERE thread_id=? ORDER BY id",
        (thread_id,)).fetchall()]
    ctx = thread_context(conn, thread_id, limit=message_limit)
    t["messages"] = ctx["messages"]
    return t


def get_setting(conn: sqlite3.Connection, key: str, default: str | None = None) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is not None:
        return str(row["value"])
    if key in DEFAULT_SETTINGS:
        return DEFAULT_SETTINGS[key]
    return "" if default is None else default


def get_setting_int(conn: sqlite3.Connection, key: str, default: int = 0) -> int:
    try:
        return int(float(get_setting(conn, key)))
    except (TypeError, ValueError):
        return default


def get_setting_float(conn: sqlite3.Connection, key: str, default: float = 0.0) -> float:
    try:
        return float(get_setting(conn, key))
    except (TypeError, ValueError):
        return default


def get_setting_bool(conn: sqlite3.Connection, key: str, default: bool = False) -> bool:
    v = get_setting(conn, key).strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off", ""):
        return False
    return default


def set_setting(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()
    if key == "ingest_packages":
        _sync_channels_from_setting(conn)


def all_settings(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT key, value FROM settings ORDER BY key").fetchall()
    out = {r["key"]: r["value"] for r in rows}
    for k, v in DEFAULT_SETTINGS.items():
        out.setdefault(k, v)
    return out


def add_event(conn: sqlite3.Connection, kind: str, ref_id: int | None = None,
              detail: dict | str | None = None) -> None:
    if isinstance(detail, (dict, list)):
        detail = json.dumps(detail, ensure_ascii=False)
    conn.execute("INSERT INTO events(ts, kind, ref_id, detail) VALUES (?, ?, ?, ?)",
                 (now_ms(), kind, ref_id, detail))
    conn.commit()


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


# ---------------------------- rules ----------------------------

def list_rules(conn: sqlite3.Connection, enabled_only: bool = False, app: str = "") -> list[dict]:
    sql = "SELECT * FROM rules"
    where = []
    args: list = []
    if enabled_only:
        where.append("enabled=1")
    if app:
        try:
            _, app_key, _ = resolve_channel_ref(app)
        except ValueError:
            app_key = app.strip().lower()
        where.append("(app='' OR app=?)")
        args.append(app_key)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id"
    return [row_to_dict(r) for r in conn.execute(sql, args).fetchall()]


def add_rule(conn: sqlite3.Connection, kind: str, target: str = "",
             weight: float | None = None, note: str = "", app: str = "") -> dict:
    kind = kind.strip().lower()
    if kind not in RULE_KINDS:
        raise ValueError(f"未知规则类型: {kind}（可选: {', '.join(RULE_KINDS)}）")
    if kind in ("include_contact", "exclude_contact", "include_keyword", "exclude_keyword",
                "require_keyword"):
        if not target.strip():
            raise ValueError(f"{kind} 需要 target（联系人/群名或关键词片段）")
    if kind == "quiet_hours":
        if not target.strip():
            raise ValueError("quiet_hours 需要 target 形如 23:00-08:00")
    app_key = ""
    if (app or "").strip():
        try:
            _, app_key, _ = resolve_channel_ref(app)
        except ValueError:
            app_key = app.strip().lower()
    cur = conn.execute(
        "INSERT INTO rules(kind, target, weight, enabled, note, app, created_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
        (kind, target.strip(), weight, note, app_key, now_iso()),
    )
    conn.commit()
    add_event(conn, "rule_added", cur.lastrowid, {"kind": kind, "target": target,
                                                  "weight": weight, "app": app_key})
    return row_to_dict(conn.execute("SELECT * FROM rules WHERE id=?", (cur.lastrowid,)).fetchone())


def remove_rule(conn: sqlite3.Connection, rule_id: int) -> bool:
    cur = conn.execute("DELETE FROM rules WHERE id=?", (int(rule_id),))
    conn.commit()
    if cur.rowcount:
        add_event(conn, "rule_removed", int(rule_id))
        return True
    return False


# ---------------------------- driver lease ----------------------------

def get_driver_lease(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute("SELECT * FROM driver_lease WHERE id=1").fetchone()
    if row is None:
        return None
    d = row_to_dict(row)
    d["expired"] = int(d.get("expires_at") or 0) <= now_ms()
    return d


def acquire_driver_lease(conn: sqlite3.Connection, owner: str, task_id: int | None = None,
                         ttl_s: int | None = None) -> dict:
    """抢手机控制租约（单行幂等）；有人持有且未过期时返回 ok=False。"""
    now = now_ms()
    ttl = int(ttl_s or get_setting_int(conn, "driver_lease_ttl_s", 600))
    row = conn.execute("SELECT * FROM driver_lease WHERE id=1").fetchone()
    if row is not None and int(row["expires_at"]) > now and row["owner"] != owner:
        return {"ok": False, "owner": row["owner"], "task_id": row["task_id"],
                "expires_at": row["expires_at"]}
    conn.execute(
        "INSERT INTO driver_lease(id, owner, task_id, acquired_at, expires_at) VALUES (1, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET owner=excluded.owner, task_id=excluded.task_id, "
        "acquired_at=excluded.acquired_at, expires_at=excluded.expires_at",
        (owner, task_id, now, now + ttl * 1000),
    )
    conn.commit()
    return {"ok": True, "owner": owner, "task_id": task_id, "expires_at": now + ttl * 1000}


def release_driver_lease(conn: sqlite3.Connection, owner: str | None = None) -> bool:
    row = conn.execute("SELECT * FROM driver_lease WHERE id=1").fetchone()
    if row is None:
        return False
    if owner is not None and row["owner"] != owner:
        return False
    conn.execute("DELETE FROM driver_lease WHERE id=1")
    conn.commit()
    return True
