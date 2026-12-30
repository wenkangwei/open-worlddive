#!/usr/bin/env python3
"""Scaffold a parts-first character project (character-studio SOP).

Creates character.json, prompt templates and folders under --out. Runtime assets live in the
user's project directory (never inside the skill directory).

Usage:
  python3 scripts/new_character.py --out /path/to/char --name "霓霓Niji" --slug niji --template both
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_DNA = {
    "palette": ["#f4f0ff", "#8fb8ff", "#b388ff", "#1f2148", "#ffb347"],
    "features": ["奶白长发", "虹彩渐变发尾", "琥珀眼像素高光", "方形电路发卡", "连帽卫衣", "播放键徽章", "工牌 No.001"],
    "proportions": "Q 版二头身全身 / 正常比例半身（按项目填写）",
    "forbidden": ["文字", "水印", "多余手指", "背景杂物", "写实照片", "3D 渲染"],
}

STYLE_DEFAULT = "赛璐璐二次元立绘，干净深色线稿，统一正面光，色彩干净"

EXPRESSIONS = [
    ("default", "默认"), ("smile", "微笑"), ("happy", "开心"), ("wink", "眨眼"),
    ("shy", "害羞"), ("thinking", "思考"), ("surprised", "惊讶"), ("sleepy", "困困"),
    ("pout", "鼓脸"), ("sad", "委屈"),
]

LIVE2D_PARTS = [
    ("back_hair", "back hair", "后发", "整片后发从头顶到左右发尾，被身体/手臂遮挡处继续画满，发色渐变连续", "被躯干和手臂挡住的中段继续画成完整后发片"),
    ("body", "topwear", "躯干/上衣", "完整连帽卫衣躯干，帽子/领口/拉链/口袋/下摆/徽章工牌完整，外轮廓封闭；袖窿只留肩线不画袖子", "左右袖窿与领口下方按布料色补满，袖子位置留重叠余量"),
    ("leg_l", "leg-l", "左腿", "单条左腿从大腿根到鞋子完整，袜子/鞋带/鞋底完整", "裤摆与发丝遮挡处继续补全，不要被发丝切断"),
    ("leg_r", "leg-r", "右腿", "单条右腿从大腿根到鞋子完整，袜子/鞋带/鞋底完整", "裤摆与发丝遮挡处继续补全，不要被发丝切断"),
    ("arm_l", "arm-l", "左臂袖子", "单只左臂袖子从肩头到袖口完整，袖口内衬继续画出，不连手掌", "肩头呈圆形向躯干方向多延伸 30px 作为重叠"),
    ("hand_l", "hand-l", "左手", "单只左手手掌五指清晰，自然张开/微握", "手腕向上延伸 20px 进入袖口，遮挡部分补全"),
    ("arm_r", "arm-r", "右臂袖子", "单只右臂袖子从肩头到袖口完整，袖口内衬继续画出，不连手掌", "肩头呈圆形向躯干方向多延伸 30px 作为重叠"),
    ("hand_r", "hand-r", "右手", "单只右手手掌五指清晰，自然张开/微握", "手腕向上延伸 20px 进入袖口，遮挡部分补全"),
    ("neck", "neck", "脖子", "完整脖子皮肤，下巴下方到锁骨", "向上被头挡、向下被衣领挡的位置继续画满 10px 以上"),
    ("face", "face", "脸部底片", "完整脸部皮肤底片，含双耳、腮红、鼻影、下颚轮廓线；眼嘴位置留纯肤色不要画眼嘴", "刘海覆盖的额头向上画满，轮廓向下与脖子重叠 10px"),
    ("eyewhite_l", "eyewhite-l", "左眼白", "左眼完整眼白，包括虹膜下方隐藏眼白", "整片完整眼白，不要只画露出的月牙"),
    ("irides_l", "irides-l", "左眼虹膜", "左眼完整椭圆虹膜+瞳孔+像素高光", "完整椭圆虹膜，边缘干净"),
    ("eyelash_l", "eyelash-l", "左眼睫毛", "左眼睫毛与上下眼线完整片", "完整睫毛线条，不带皮肤"),
    ("eyewhite_r", "eyewhite-r", "右眼白", "右眼完整眼白，包括虹膜下方隐藏眼白", "整片完整眼白，不要只画露出的月牙"),
    ("irides_r", "irides-r", "右眼虹膜", "右眼完整椭圆虹膜+瞳孔+像素高光", "完整椭圆虹膜，边缘干净"),
    ("eyelash_r", "eyelash-r", "右眼睫毛", "右眼睫毛与上下眼线完整片", "完整睫毛线条，不带皮肤"),
    ("mouth", "mouth", "嘴巴", "脸部下半中央的嘴巴部件，默认微笑/闭合中性的嘴型，只画嘴与唇线", "不带周围皮肤；张嘴差分另生成"),
    ("front_hair", "front hair", "前发", "刘海与两侧垂落发束，发根在头顶汇合，前发发梢自然垂到脸颊/肩前", "发根向头顶后发方向多延伸，遮挡处继续画满"),
    ("headwear", "headwear", "头饰发卡", "方形电路纹发卡，蓝紫发光线条，单体透明底", "下方头发用发色垫底或留空让前发覆盖"),
]

Q_PARTS = [
    ("hair", "", "后发", "Q 版全身后发，完整发尾渐变，被身体/手臂挡住的中段继续画满", "被躯干和手臂覆盖处画成连续后发片"),
    ("hair_front", "", "前发束", "Q 版前发束（刘海与垂在右袖前的发束）", "发根在头顶与后发重叠，末端自然"),
    ("torso", "", "躯干/卫衣", "Q 版连帽卫衣躯干，含帽子/抽绳/口袋/下摆/徽章工牌，外轮廓从肩到衣摆封闭", "被右袖/左臂遮住的身体侧边也要完整补全，不要烤进整个袖子"),
    ("arm_l", "", "左臂", "Q 版左臂袖子，从肩到袖口完整", "肩头向躯干多延伸，袖口与左手重叠"),
    ("arm_r", "", "右臂", "Q 版右臂袖子，从肩到袖口完整", "肩头向躯干多延伸，袖口与右手重叠"),
    ("hand_l", "", "左手", "Q 版左手手掌五指清晰", "手腕向上延伸进入袖口"),
    ("hand_r", "", "右手", "Q 版右手手掌五指清晰", "手腕向上延伸进入袖口"),
    ("leg_l", "", "左腿", "Q 版左腿从裤摆/短裤到鞋子完整，袜子花纹完整", "裤摆与发丝遮挡处补全"),
    ("leg_r", "", "右腿", "Q 版右腿从裤摆/短裤到鞋子完整，袜子花纹完整", "裤摆与发丝遮挡处补全"),
    ("face_default", "", "脸部表情底片", "Q 版正面完整脸部，腮红/眼睛/嘴巴/眉毛完整，表情默认微笑", "刘海覆盖的额头画满，头发挡住的脸侧补全"),
]


def build_parts(template: str) -> list[dict]:
    out: list[dict] = []
    if template in ("live2d", "both"):
        for pid, layer, label, desc, occ in LIVE2D_PARTS:
            out.append({
                "id": pid, "layer": layer or pid, "label": label, "file": f"parts/{pid}.png",
                "x": 0, "y": 0, "w": 0, "h": 0, "pivot": [0, 0], "required": True,
                "occlusion_complete": True, "desc": desc, "occlusion_rule": occ,
            })
    if template in ("q", "both"):
        for pid, layer, label, desc, occ in Q_PARTS:
            if any(p["id"] == pid for p in out):
                continue
            out.append({
                "id": pid, "layer": layer or pid, "label": label, "file": f"parts/{pid}.png",
                "x": 0, "y": 0, "w": 0, "h": 0, "pivot": [0, 0], "required": True,
                "occlusion_complete": True, "desc": desc, "occlusion_rule": occ,
            })
    return out


def prototype_prompt(dna: dict, style: str, name: str) -> str:
    return (
        f"角色原型设计图（character concept design sheet）：{name}，{style}。\n"
        f"固定 DNA：{', '.join(dna.get('features', []))}；主色 {', '.join(dna.get('palette', []))}。\n"
        "画面内容：一张完整全身角色设定图，正面站姿为主视角，清晰展示发型/发色渐变、眼睛与高光、"
        "服装结构、配饰位置、头身比例与鞋子；可附小尺寸背面或 3/4 侧面色块参考。\n"
        "要求：同一角色、干净纯色浅灰背景、无场景无文字无水印、线稿与上色风格统一；"
        "这是后续逐部件生成的唯一设计基准，先把角色长什么样定下来。\n"
        f"负面：{', '.join(dict.fromkeys(list(dna.get('forbidden', [])) + ['写实照片', '3D渲染', '过度光影', '杂色背景', '多视图拼接混乱']))}"
    )


def prompt_for(dna: dict, style: str, name: str, p: dict) -> str:
    return (
        f"角色设定：{name}，{style}。固定 DNA：{', '.join(dna.get('features', []))}；"
        f"主色 {', '.join(dna.get('palette', [])[:5])}。\n"
        f"本次只画【{p['label']}】：{p['desc']}。\n"
        f"要求：独立完整部件，位于画面中央，占画面 60%–80%；{p['occlusion_rule']}；"
        "与角色基准图保持完全一致的头身比、视角、线稿粗细、上色方式与光向。\n"
        "纯色 #00ff00 背景（无渐变、无阴影、无地面、无光晕），主体边缘清晰、留 24px 以上边距；"
        "不要文字、水印、边框、其他部件或身体局部。\n"
        f"负面：{', '.join(dict.fromkeys(list(dna.get('forbidden', [])) + ['写实照片', '3D渲染', '过度光影', '杂色背景', '半透明背景']))}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Scaffold a parts-first character project")
    ap.add_argument("--out", required=True, help="character project directory")
    ap.add_argument("--name", required=True, help="character display name")
    ap.add_argument("--slug", default="", help="file-safe slug (default derived from --name)")
    ap.add_argument("--template", choices=["live2d", "q", "both"], default="both")
    ap.add_argument("--style", default=STYLE_DEFAULT)
    ap.add_argument("--canvas", default="", help="WxH, default: live2d 1024x1536, q/both 1024x1024")
    ap.add_argument("--force", action="store_true", help="overwrite existing character.json")
    args = ap.parse_args()

    slug = args.slug.strip() or re.sub(r"[^a-z0-9]+", "-", args.name.lower()).strip("-") or "character"
    out = Path(args.out).expanduser().resolve()
    if (out / "character.json").exists() and not args.force:
        print(f"error: {out}/character.json exists (use --force to overwrite)", file=sys.stderr)
        return 2
    if args.canvas:
        m = re.fullmatch(r"(\d+)[xX](\d+)", args.canvas)
        if not m:
            print("error: --canvas must be WxH", file=sys.stderr)
            return 2
        cw, ch = int(m.group(1)), int(m.group(2))
    else:
        cw, ch = (1024, 1536) if args.template == "live2d" else (1024, 1024)

    for sub in ["parts", "expressions", "prompts", "prompts/raw", "exports", "qa"]:
        (out / sub).mkdir(parents=True, exist_ok=True)
    log_path = out / "prompts" / "log.jsonl"
    if not log_path.exists():
        log_path.write_text("", encoding="utf-8")

    parts = build_parts(args.template)
    expressions = [
        {"id": eid, "label": label, "file": f"expressions/{eid}.png"}
        for eid, label in EXPRESSIONS
    ]
    manifest = {
        "version": 1,
        "slug": slug,
        "name": args.name,
        "style": args.style,
        "template": args.template,
        "canvas": {"w": cw, "h": ch},
        "dna": DEFAULT_DNA,
        "prototype": {
            "status": "pending_design",
            "reference_image": "prompts/reference-design.png",
            "design_sheet_prompt": "prompts/prototype-prompt.md",
            "approved_by": "",
            "approved_at": "",
            "notes": "Generate and confirm the whole-character prototype design FIRST; parts generation must wait for status=approved.",
        },
        "tools": {
            "image_provider": "figma|dreamina",
            "model": "",
            "reference_image": "prompts/reference-design.png",
        },
        "parts": parts,
        "expressions": expressions,
        "qa": {
            "require_transparent_corners": True,
            "min_part_margin_px": 16,
            "live2d_expression_ids": ["smile", "sad", "angry", "surprised", "shy", "sleepy", "gloom"],
            "emoji_sizes": [512, 128],
        },
        "notes": "Fill parts[].x/y (canvas coords) after generation, then run check_parts.py --composite.",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    (out / "character.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # per-part prompt sheet
    lines = [f"# 部件生成 prompt 清单 · {args.name}", "", f"slug: `{slug}` · 模板: `{args.template}` · 画布: {cw}×{ch}", ""]
    lines.append("> 每个部件独立生成（单件一张图，纯色背景，完整遮挡补全）；生成后用 chroma_key.py 抠底，")
    lines.append("> 记录到 `prompts/log.jsonl`，最后跑 `check_parts.py --composite --sheet` 对照拼装。")
    lines.append("")
    for p in parts:
        lines.append(f"## {p['id']} · {p['label']}")
        lines.append("")
        lines.append("```text")
        lines.append(prompt_for(DEFAULT_DNA, args.style, args.name, p))
        lines.append("```")
        lines.append("")
    (out / "prompts" / "parts-prompts.md").write_text("\n".join(lines), encoding="utf-8")

    proto = [
        f"# 第 1 步：角色原型设计图 prompt · {args.name}", "",
        "> 先出完整角色原型设计图并让用户/饲主确认（配色、发型、服装、配饰、头身比例），",
        "> 保存为 `prompts/reference-design.png`，把 `character.json.prototype.status` 改成 `approved` 后，",
        "> 才能用 `parts-prompts.md` 逐部件生成。原型图只做参考基准，不要拿它直接整图抠件。", "",
        "```text", prototype_prompt(DEFAULT_DNA, args.style, args.name), "```", "",
        "可选：生成 1–3 张候选（Figma generate_image / dreamina text2image），选出后记录到 `prompts/log.jsonl`：",
        '`{"stage":"prototype","tool":"...","model":"...","prompt":"...","file":"prompts/raw/prototype-1.png","verdict":"keep"}`',
        "",
    ]
    (out / "prompts" / "prototype-prompt.md").write_text("\n".join(proto), encoding="utf-8")

    print(f"created character project: {out}")
    print(f"  character.json: {len(parts)} parts, {len(expressions)} expressions, canvas {cw}x{ch}")
    print(f"  prompts/prototype-prompt.md: STEP 1 prototype design prompt (confirm with user first)")
    print(f"  prompts/parts-prompts.md: per-part prompts ready (use AFTER prototype approval)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
