"""self-evolve 脚本共用工具。

只依赖标准库，不 import 平台代码（技能零平台依赖铁律：拷走本目录即可用）。
由同目录 collect/distill/evaluate/merge 通过 `import common` 使用
（各脚本头部已把本目录注入 sys.path）。

约定：
- 工作台根（workspace）= 含 skills/ 的目录；--workspace 参数 > WB_WORKSPACE 环境变量 > 从 cwd 向上找。
- 技能 ID = 相对 skills/ 根的路径（如 software/self-evolve），与 runtime registry 口径一致。
- frontmatter 只实现本仓用到的子集（键: 值、行内 [] 列表、引号串、数字、布尔）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

# ---------- 工作台与技能发现 ----------


def find_workspace(explicit: str | None = None) -> Path:
    """定位工作台根目录。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("WB_WORKSPACE")
    if env:
        return Path(env).expanduser().resolve()
    p = Path.cwd().resolve()
    for cand in (p, *p.parents):
        if (cand / "skills").is_dir():
            return cand
    return p


def find_skill_dirs(skills_root: Path) -> list[Path]:
    """skills_root 下所有含 SKILL.md 的目录，排序稳定。

    最深 5 层：business/<domain>/<skill> 以及套件内的
    hardware/<skill>/subskills/<name>（subskill 也可独立接入 self-evolve 考卷）。
    """
    if not skills_root.is_dir():
        return []
    found: list[Path] = []
    for p in sorted(skills_root.rglob("SKILL.md")):
        if len(p.relative_to(skills_root).parts) <= 5:
            found.append(p.parent)
    return found


def skill_id(skill_dir: Path, skills_root: Path) -> str:
    """技能 ID = 相对 skills 根的路径（分组保留），如 software/self-evolve。"""
    return skill_dir.relative_to(skills_root).as_posix()


def load_manifest(skill_dir: Path) -> dict | None:
    """读 manifest.json；缺失/损坏返回 None（宽容：不阻断采集侧）。"""
    mf = skill_dir / "manifest.json"
    if not mf.exists():
        return None
    try:
        return json.loads(mf.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def resolve_skills(workspace: Path, name: str | None = None) -> list[Path]:
    """列出技能目录；name 匹配技能 ID 或目录名。"""
    root = workspace / "skills"
    dirs = find_skill_dirs(root)
    if name:
        dirs = [d for d in dirs if d.name == name or skill_id(d, root) == name]
    return dirs


def pick_skill(workspace: Path, name: str) -> tuple[Path | None, str]:
    """唯一解析一个技能；返回 (目录, 错误消息)。"""
    dirs = resolve_skills(workspace, name)
    if not dirs:
        return None, f"未找到技能 {name}（workspace={workspace}）"
    if len(dirs) > 1:
        ids = ", ".join(skill_id(d, workspace / "skills") for d in dirs)
        return None, f"「{name}」匹配多个技能，请用完整 ID：{ids}"
    return dirs[0], ""


# ---------- 时间 ----------


def now_local() -> datetime:
    return datetime.now().astimezone()


def now_iso() -> str:
    return now_local().isoformat(timespec="seconds")


def parse_ts(s: str | None) -> datetime | None:
    """解析 ISO 时间串（容忍结尾 Z）。"""
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------- frontmatter（子集） ----------


def parse_scalar(s: str):
    s = s.strip()
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [parse_scalar(x) for x in inner.split(",")]
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    if s == "true":
        return True
    if s == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def fmt_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(fmt_scalar(x) for x in v) + "]"
    if v is None:
        return '""'
    s = str(v)
    if not s or re.search(r"[:#\",\[\]]|\n|^\s|\s$", s):
        return json.dumps(s, ensure_ascii=False)
    return s


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 --- 包裹的 frontmatter；返回 (meta, body)。无 frontmatter 返回 ({}, 原文)。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: dict = {}
    end = None
    for i, ln in enumerate(lines[1:], 1):
        if ln.strip() == "---":
            end = i
            break
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", ln)
        if m:
            meta[m.group(1)] = parse_scalar(m.group(2))
    if end is None:
        return {}, text
    body = "\n".join(lines[end + 1:]).lstrip("\n")
    return meta, body


# ---------- 证据条目 ----------


def entries_dir(skill_dir: Path) -> Path:
    return skill_dir / "evidence" / "entries"


def load_entries(skill_dir: Path) -> list[dict]:
    """读取 evidence/entries/EV-*.md，返回 [{path, meta, body}]。"""
    ed = entries_dir(skill_dir)
    if not ed.is_dir():
        return []
    out = []
    for f in sorted(ed.glob("EV-*.md")):
        try:
            meta, body = parse_frontmatter(f.read_text(encoding="utf-8"))
        except OSError:
            continue
        out.append({"path": f, "meta": meta, "body": body})
    return out


def data_dir(workspace: Path) -> Path:
    env = os.environ.get("WB_DATA_DIR")
    if env:
        path = Path(env)
        return path if path.is_absolute() else workspace / path
    try:
        cfg = json.loads((workspace / ".agent" / "config.json").read_text(encoding="utf-8"))
        value = cfg.get("data_dir")
        if value:
            path = Path(value)
            return path if path.is_absolute() else workspace / path
    except (OSError, json.JSONDecodeError):
        pass
    # 旧工作台（迁移前 / 冻结考卷夹具）用 workspace/data；存在且无新目录时沿用
    modern = workspace / ".agent" / "data"
    if modern.exists():
        return modern
    legacy = workspace / "data"
    if legacy.is_dir():
        return legacy
    return modern


# ---------- scoreboard（.agent/data/runtime/scoreboard.sqlite，ARCHITECTURE §10.6） ----------

DDL = """
CREATE TABLE IF NOT EXISTS skill_version(
  skill TEXT NOT NULL,
  version TEXT NOT NULL,
  "commit" TEXT,
  test_score REAL,
  cost REAL,
  eval_run TEXT,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_run(
  id TEXT PRIMARY KEY,
  skill TEXT NOT NULL,
  started TEXT NOT NULL,
  passed INTEGER NOT NULL,
  tag TEXT NOT NULL DEFAULT 'baseline',
  finished TEXT,
  score REAL,
  cost REAL,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_eval_run_skill ON eval_run(skill, started);
"""


def open_scoreboard(workspace: Path) -> tuple[sqlite3.Connection, Path]:
    """打开（必要时创建）scoreboard；建表幂等。"""
    db = data_dir(workspace) / "runtime" / "scoreboard.sqlite"
    # 旧布局兼容（迁移前工作台 / 冻结考卷夹具）：workspace/data/scoreboard.sqlite
    legacy = workspace / "data" / "scoreboard.sqlite"
    if not db.exists() and legacy.exists():
        db = legacy
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(DDL)
    conn.commit()
    return conn, db
