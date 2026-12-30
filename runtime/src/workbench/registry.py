"""技能注册表：扫描、manifest 校验、adapters 同步、check 探测。

零平台依赖原则的执行者之一：只读写标准技能包格式（SKILL.md + 可选 manifest.json），
不 import 世界代码。CLI 用法见 main()。

用法（仓库根目录）：
    PYTHONPATH=runtime/src python3 -m workbench.registry list [--source DIR]
    PYTHONPATH=runtime/src python3 -m workbench.registry validate [--source DIR] [--skill ID]
    PYTHONPATH=runtime/src python3 -m workbench.registry sync --adapter claude-code \
        [--target DIR] [--force]
    PYTHONPATH=runtime/src python3 -m workbench.registry check --skill ID
"""
from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SKILLS = ROOT / "skills"
ADAPTER_TARGETS = {
    "claude-code": Path.home() / ".claude" / "skills",
    "agents-dir": Path.home() / ".agents" / "skills",
}
MANIFEST_REQUIRED = ("name", "version")


def find_skill_dirs(skills_root: Path) -> list[Path]:
    """返回 skills_root 下所有含 SKILL.md 的目录（最深 4 层：business/<domain>/<skill>），排序稳定。"""
    if not skills_root.is_dir():
        return []
    found: list[Path] = []
    for p in sorted(skills_root.rglob("SKILL.md")):
        if len(p.relative_to(skills_root).parts) <= 4:
            found.append(p.parent)
    return found


def load_manifest(skill_dir: Path) -> tuple[dict | None, list[str]]:
    """读取并校验 manifest.json；返回 (manifest 或 None, 错误列表)。缺失只告警不报错。"""
    mf = skill_dir / "manifest.json"
    if not mf.exists():
        return None, [f"[warn] {skill_dir.name}: 无 manifest.json（格式允许，但 check/依赖声明不可用）"]
    errors: list[str] = []
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return None, [f"[error] {skill_dir.name}: manifest.json 解析失败：{e}"]
    for key in MANIFEST_REQUIRED:
        if key not in data:
            errors.append(f"[error] {skill_dir.name}: manifest 缺必填字段 {key}")
    check = data.get("check")
    if check is not None and not isinstance(check, dict) or (
        isinstance(check, dict) and "cmd" not in check
    ):
        errors.append(f"[error] {skill_dir.name}: manifest.check 须为含 cmd 的对象")
    return data, errors


def skill_id(skill_dir: Path, skills_root: Path) -> str:
    """技能 ID = 相对 skills 根的路径（分组目录保留），如 software/video-editing。"""
    return skill_dir.relative_to(skills_root).as_posix()


def cmd_list(args: argparse.Namespace) -> int:
    root = Path(args.source).expanduser() if args.source else DEFAULT_SKILLS
    dirs = find_skill_dirs(root)
    if not dirs:
        print(f"（{root} 下未发现技能）")
        return 0
    print(f"{'ID':44} {'版本':10} manifest check")
    for d in dirs:
        mf, _ = load_manifest(d)
        name = (mf or {}).get("name", d.name)
        ver = str((mf or {}).get("version", "-"))
        has_check = "✓" if (mf or {}).get("check") else "-"
        print(f"{skill_id(d, root):44} {ver:10} {has_check:7} {name}")
    print(f"\n共 {len(dirs)} 个技能（来源：{root}）")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    root = Path(args.source).expanduser() if args.source else DEFAULT_SKILLS
    dirs = find_skill_dirs(root)
    if args.skill:
        dirs = [d for d in dirs if skill_id(d, root) == args.skill]
    hard_errors = 0
    for d in dirs:
        _, errors = load_manifest(d)
        for e in errors:
            print(e)
            if e.startswith("[error]"):
                hard_errors += 1
    print(f"\n校验完成：{len(dirs)} 个技能，{hard_errors} 个错误"
          + ("，其余为告警" if hard_errors != len(dirs) and dirs else ""))
    return 1 if hard_errors else 0


def cmd_sync(args: argparse.Namespace) -> int:
    root = Path(args.source).expanduser() if args.source else DEFAULT_SKILLS
    target = Path(args.target).expanduser() if args.target else ADAPTER_TARGETS[args.adapter]
    target.mkdir(parents=True, exist_ok=True)
    synced = skipped = 0
    for d in find_skill_dirs(root):
        dest = target / d.name
        if dest.exists() and not args.force:
            print(f"[skip] {d.name} 已存在于 {target}（覆盖需 --force）")
            skipped += 1
            continue
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(d, dest)
        print(f"[sync] {skill_id(d, root)} -> {dest}")
        synced += 1
    print(f"\n同步完成：{synced} 个写入，{skipped} 个跳过（目标：{target}）")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.source).expanduser() if args.source else DEFAULT_SKILLS
    dirs = find_skill_dirs(root)
    match = [d for d in dirs if skill_id(d, root) == args.skill or d.name == args.skill]
    if not match:
        print(f"[error] 未找到技能 {args.skill}")
        return 1
    mf, errors = load_manifest(match[0])
    for e in errors:
        print(e)
    if mf is None or not mf.get("check"):
        print("[error] 该技能未声明 check 入口，无法探测")
        return 1
    timeout = float(mf["check"].get("timeout", 10))
    cmd = shlex.split(mf["check"]["cmd"])
    try:
        r = subprocess.run(cmd, cwd=match[0], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"[error] check 超时（>{timeout}s）")
        return 1
    print(f"exit={r.returncode}\n--- stdout ---\n{r.stdout.strip()}\n--- stderr ---\n{r.stderr.strip()}")
    return r.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="workbench.registry", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "validate"):
        p = sub.add_parser(name)
        p.add_argument("--source", help="技能根目录（默认仓库 skills/），用于扫描任意 harness 技能库")
        if name == "validate":
            p.add_argument("--skill", help="只校验指定 ID")
    p = sub.add_parser("sync")
    p.add_argument("--adapter", choices=sorted(ADAPTER_TARGETS), required=True)
    p.add_argument("--target", help="覆盖目标根目录（测试用）")
    p.add_argument("--force", action="store_true", help="覆盖已存在目标")
    p.add_argument("--source", help="技能根目录覆盖")
    p = sub.add_parser("check")
    p.add_argument("--skill", required=True)
    p.add_argument("--source", help="技能根目录覆盖")
    args = ap.parse_args(argv)
    return {"list": cmd_list, "validate": cmd_validate,
            "sync": cmd_sync, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
