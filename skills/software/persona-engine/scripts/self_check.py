#!/usr/bin/env python3
"""Self check: scenes render correctly and the router passes the eval cases."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from render import load_pack, render_prompt  # noqa: E402
from router import classify  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SKILL_DIR.parents[2]
CASES = SKILL_DIR / "evals" / "cases.jsonl"
APP_ASSETS = REPO_ROOT / "apps" / "companion" / "pocketmcp" / "app" / "src" / "main" / "assets"
RES_DIR = REPO_ROOT / "apps" / "companion" / "pocketmcp" / "app" / "src" / "main" / "res" / "drawable-nodpi"


def validate_cast() -> dict:
    """角色注册表 ↔ 人格包 ↔ 形象模型绑定的一致性 / 许可 / 文件存在性校验。"""
    errors: list[str] = []
    checks = 0
    reg_path = SKILL_DIR / "packs" / "registry.json"
    try:
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "checks": 0, "errors": [f"registry unreadable: {exc}"]}
    chars = reg.get("characters") or []
    if not chars:
        errors.append("registry has no characters")
    seen = set()
    for c in chars:
        cid = str(c.get("id") or "")
        checks += 1
        if not cid or cid in seen:
            errors.append(f"bad or duplicate registry id: {cid!r}")
            continue
        seen.add(cid)
        pack_dir = SKILL_DIR / "packs" / str(c.get("pack") or cid)
        checks += 1
        if not pack_dir.is_dir():
            errors.append(f"{cid}: pack dir missing: {pack_dir.name}")
            continue
        card_path = pack_dir / "character.json"
        card = None
        if card_path.exists():
            try:
                card = json.loads(card_path.read_text(encoding="utf-8"))
            except ValueError as exc:
                errors.append(f"{cid}: character.json invalid: {exc}")
        else:
            errors.append(f"{cid}: character.json missing")
        if card is not None:
            checks += 1
            if card.get("id") != cid:
                errors.append(f"{cid}: character.json id mismatch: {card.get('id')!r}")
            checks += 1
            if card.get("name") != c.get("name"):
                errors.append(f"{cid}: name mismatch between registry and character.json")
            av = card.get("avatar") or {}
            status = str(av.get("status") or "")
            checks += 1
            if not status or status == "model_pending":
                continue  # 未就绪角色允许回退默认角色
            lic = str(av.get("source_license") or "").strip()
            checks += 1
            if not lic or lic.upper() == "TBD":
                errors.append(f"{cid}: avatar.source_license missing/TBD for ready avatar")
            bundled = status.startswith("bundled")
            model_rel = str(av.get("model") or "")
            if bundled:
                checks += 1
                if model_rel:
                    mp = REPO_ROOT / model_rel
                    if not mp.is_file() or mp.stat().st_size < 50_000:
                        errors.append(f"{cid}: avatar model missing/too small: {model_rel}")
                else:
                    errors.append(f"{cid}: avatar.model empty for ready avatar")
            cub = str(av.get("cubism_dir") or "")
            if cub:
                checks += 1
                m3 = REPO_ROOT / cub / f"{cid}.model3.json"
                moc = REPO_ROOT / cub / f"{cid}.moc3"
                if not m3.is_file() or not moc.is_file():
                    errors.append(f"{cid}: cubism package missing under {cub}")
                elif not moc.read_bytes()[:4] == b"MOC3":
                    errors.append(f"{cid}: {cid}.moc3 is not a MOC3 binary")
            fb = str(av.get("fallback_dir") or "")
            if fb:
                checks += 1
                if not (REPO_ROOT / fb / f"{cid}_live2d_default.png").is_file():
                    errors.append(f"{cid}: fallback image missing in {fb}")
            reg_model = str(c.get("avatar_model") or "")
            if bundled:
                checks += 1
                if reg_model and not (APP_ASSETS / "characters" / reg_model).is_file():
                    errors.append(f"{cid}: registry avatar_model missing in app assets: {reg_model}")
            elif reg_model and not (APP_ASSETS / "characters" / reg_model).is_file():
                pass  # public snapshot ships Cubism packages only; p2lrt runtime models are optional
    # 共享播放器资产
    for f in ("player.html", "p2l.js", "p2l_runtime.wasm"):
        checks += 1
        if not (APP_ASSETS / "characters" / f).is_file():
            errors.append(f"shared player asset missing: characters/{f}")
    checks += 1
    if not (RES_DIR / "niji_live2d_default.png").is_file():
        errors.append("niji fallback drawable missing")
    return {"ok": not errors, "checks": checks, "errors": errors}


def main() -> int:
    pack_names = sorted(d.name for d in (SKILL_DIR / "packs").iterdir() if d.is_dir())
    results = {}
    all_ok = True
    router_results = []
    cases = []
    if CASES.exists():
        cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]

    for pack_name in pack_names:
        pack = load_pack(pack_name)
        pack_ok = True
        for scene in pack["profile"]["scenes"]:
            prompt = render_prompt(pack, scene=scene)
            good = (bool(prompt.strip()) and "核心层" in prompt
                    and "内容边界" in prompt and "当前场景" in prompt
                    and pack["profile"]["name"] in prompt)
            no_mem = render_prompt(pack, scene=scene, include_memory=False)
            good = good and "共享记忆" not in no_mem
            results.setdefault(pack_name, {})[scene] = {"passed": good, "chars": len(prompt)}
            pack_ok = pack_ok and good
        for case in cases:
            got = classify(case["text"], pack["profile"])["scene"]
            passed = got == case["scene"]
            pack_ok = pack_ok and passed
            router_results.append({"pack": pack_name, "text": case["text"], "expected": case["scene"],
                                   "got": got, "passed": passed})
        results[pack_name]["_ok"] = pack_ok
        all_ok = all_ok and pack_ok

    cast = validate_cast()
    all_ok = all_ok and cast["ok"]
    print(json.dumps({"passed": all_ok, "packs": pack_names, "scenes": results,
                      "router": {"cases": len(router_results),
                                 "passed": sum(1 for r in router_results if r["passed"]),
                                 "failures": [r for r in router_results if not r["passed"]]},
                      "cast": cast},
                     ensure_ascii=False))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
