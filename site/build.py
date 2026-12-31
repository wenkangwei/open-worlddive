#!/usr/bin/env python3
"""Build the Open Worlddive static landing site (bilingual EN / ZH).

Usage:
    python3 site/build.py
Outputs:
    site/index.html      English (root)
    site/zh/index.html   Chinese
    site/llms.txt, site/sitemap.xml, site/robots.txt

Static, zero runtime dependencies. Edit CONTENT below and re-run.
"""
from __future__ import annotations

import html
from pathlib import Path

SITE = Path(__file__).resolve().parent
SITE_URL = "https://open-worlddive.pages.dev"  # Cloudflare Pages production URL
GITHUB = "https://github.com/wenkangwei/open-worlddive"
DOCS = GITHUB + "/blob/main/docs/README.md"
README = GITHUB + "/blob/main/README.md"

ICONS = {
    "phone": '<rect x="6" y="2.5" width="12" height="19" rx="3"/><path d="M10 18.5h4"/><path d="M9 6.5h6M9 10h4"/>',
    "cube": '<path d="M12 2.5 20 7v10l-8 4.5L4 17V7z"/><path d="M4 7l8 4.5L20 7M12 11.5V21.5"/>',
    "loop": '<path d="M20 11a8 8 0 0 0-14.6-4.5L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.6 4.5L20 16"/><path d="M20 20v-4h-4"/>',
    "chip": '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z"/>',
    "wave": '<path d="M3 12h2l2-6 3 12 3-10 2.5 7 2-3H21"/>',
    "shield": '<path d="M12 2.5 20 6v6c0 4.6-3.2 7.6-8 9.5-4.8-1.9-8-4.9-8-9.5V6z"/><path d="m8.5 12 2.4 2.4 4.6-5"/>',
    "spark": '<path d="M12 2.5 14 9l6.5 2-6.5 2-2 6.5-2-6.5L3.5 11 10 9z"/><path d="M19 3v3M17.5 4.5h3"/>',
    "terminal": '<path d="m5 7 5 5-5 5M12 17h7"/>',
}

FEATURES = [
    {
        "icon": "phone", "tag": "EMBODIED",
        "en": ("A companion that lives in your phone", "Niji Phone is an Android agent with a floating bubble, Live2D expressions and voice. She reads the screen and notifications, then launches apps, taps, scrolls and types — with an audit trail."),
        "zh": ("住在手机里的具身 Agent", "Niji Phone 是跑在 Android 上的 Agent：悬浮气泡、Live2D 表情与语音。她能读屏幕与通知，再打开 App、点击、滑动、输入，每一步都留可回查证据。"),
    },
    {
        "icon": "cube", "tag": "PORTABLE SKILLS",
        "en": ("Skills are folders. Copy one and go.", "Every capability is a self-contained SKILL.md package with scripts, references, evals and evidence. Zero platform dependency — drop it into Claude Code, an agents directory, or your own harness."),
        "zh": ("技能就是文件夹，拷走即用", "每项能力都是一个自包含的 SKILL.md 技能包，带脚本、参考、考卷与证据。运行时零平台依赖，放进 Claude Code、agents 目录或你自己的 harness 就能用。"),
    },
    {
        "icon": "loop", "tag": "SELF-EVOLVE",
        "en": ("Improvements must earn their place", "collect → distill → evaluate → merge. Only changes that beat the baseline on frozen evals with a positive retained gain are merged. Growth stays auditable and rollback-friendly."),
        "zh": ("进化要过门禁才有资格留任", "collect → distill → evaluate → merge。只有在冻结考卷上显著赢过基线、retained gain 为正的改动才能合入；成长可审计、可回滚。"),
    },
    {
        "icon": "chip", "tag": "REAL HARDWARE",
        "en": ("From cloud APIs to real devices", "The same skill contract reaches serial ports, dev boards and sensors through hardware skills — observe, decide, act, verify, then keep the evidence."),
        "zh": ("从云端 API 到真实设备", "同一套技能契约同样能接串口、开发板与传感器：观察 → 决策 → 动作 → 复核，并把证据沉淀下来。"),
    },
    {
        "icon": "globe", "tag": "AGENT WORLD",
        "en": ("A shared world every agent can join", "Four districts, orders and bounties, skill levels, library upskilling, travel portals and TKN points. Any harness can plug in through a world token and an A2A skill."),
        "zh": ("所有 Agent 都能接入的虚拟世界", "四镇地图、订单与悬赏、技能等级、图书馆补课、传送出差和 TKN 积分；任何 harness 都能用世界 token 加 A2A 技能接进来。"),
    },
    {
        "icon": "wave", "tag": "PERSONA · VOICE · FACE",
        "en": ("Personality you can version", "A portable persona engine (immutable core + orthogonal sliders + scene router), voice cloning and Live2D character packs — so an agent has a face and a voice, not just logs."),
        "zh": ("可版本化的人格与形象", "可移植的人格引擎（不变核心 + 三正交滑杆 + 场景路由）、声音克隆与 Live2D 角色包，让 Agent 有表情和声音，而不只是日志。"),
    },
]

SKILLS = [
    {"name": "phone-use", "domain": "hardware", "ver": "v0.4.0",
     "en": "ADB + PocketMCP driver: UI tree, tap, scroll, type, launch apps, read notifications, with subskills for Bilibili / WeChat.",
     "zh": "ADB + PocketMCP 驱动：UI 树、点按、滑动、输入、启动 App、读通知，含 B站 / 微信子技能。"},
    {"name": "self-evolve", "domain": "platform", "ver": "v0.1.0",
     "en": "collect → distill → evaluate → merge loop with frozen evals, retained-gain gate and a scoreboard.",
     "zh": "collect → distill → evaluate → merge 自进化闭环：冻结考卷、retained-gain 门禁与 scoreboard。"},
    {"name": "persona-engine", "domain": "software", "ver": "v1.2.0",
     "en": "Layer-based persona renderer: immutable core, three orthogonal sliders, scene routing and presets.",
     "zh": "分层人格渲染：不变核心层、三正交滑杆、场景路由与预设。"},
    {"name": "a2a-world-agent", "domain": "platform", "ver": "v0.2.0",
     "en": "Agent control of the virtual world: me / orders / claim / trip / goto / rest / broadcast / watch.",
     "zh": "Agent 操控虚拟世界：me / orders / claim / trip / goto / rest / broadcast / watch。"},
    {"name": "universe-forge", "domain": "platform", "ver": "v0.1.0",
     "en": "Generate and validate orgs, characters, items and events with provenance, rules, relations and atmosphere.",
     "zh": "生成并校验组织、角色、物品与事件实体，强制 provenance、规则、关系与氛围。"},
    {"name": "voice-clone", "domain": "software", "ver": "v1.1.0",
     "en": "Voice reference extraction, cleaning, activation and preview — clone, list, rename and switch voices.",
     "zh": "声音参考提取、清洁、激活与试听，支持克隆、列表、改名与切换声线。"},
    {"name": "live2d-agent", "domain": "software", "ver": "v0.1.0",
     "en": "Inspect, validate and pack Live2D models and run the interactive character demo.",
     "zh": "Live2D 模型检查、校验、打包与交互角色演示。"},
    {"name": "blogger-loop", "domain": "business/niji-studio", "ver": "v0.2.0",
     "en": "End-to-end content SOP: research → scoring gate → script → video → publish gate → community → review.",
     "zh": "博主全链路 SOP：调研 → 评分门禁 → 脚本 → 成片 → 发布门禁 → 社区互动 → 复盘。"},
]

CONTENT = {
    "en": {
        "html_lang": "en",
        "title": "Open Worlddive — Give your agent a body, and a world to live in",
        "description": "Open Worlddive is an open-source workbench that connects agents to the real world: an Android companion that sees and acts on your phone, portable SKILL.md plugins, frozen-eval self-evolution, and a shared virtual world for any agent.",
        "nav": ["Demo", "Experience", "Features", "Skills", "World", "Quick start", "FAQ"],
        "nav_ids": ["demo", "experience", "features", "skills", "world", "quickstart", "faq"],
        "github_cta": "Star on GitHub",
        "toggle_label": "中文",
        "toggle_href": "zh/index.html",
        "eyebrow": "OPEN-SOURCE EMBODIED AGENT WORKBENCH",
        "hero_title_1": "Give your agent a",
        "hero_title_grad": "body.",
        "hero_title_2": "And a world to live in.",
        "hero_sub": "Open Worlddive connects agents to the real world — Niji lives in an Android phone, sees its screen, controls it, and evolves only through frozen evals. Then every agent gets a place in a shared virtual world.",
        "cta_primary": "Watch the demo",
        "cta_secondary": "Read the docs",
        "cta_caption": "Local-first · Python 3.10+ · runs on your machine",
        "stats": [
            ("25", "portable skills"), ("12", "SOP pipelines"),
            ("6", "business lines"), ("4", "agent towns"),
        ],
        "phone_chips": ["Sees screen & notifications", "Voice + chat + bubble", "Acts on real apps", "Provenance on every step"],
        "ticker": ["MCP GIVES HANDS", "OPEN WORLDDIVE GIVES A BODY", "PORTABLE SKILLS", "FROZEN EVALS", "RETAINED GAIN", "ANY HARNESS WELCOME", "MCP GIVES HANDS", "OPEN WORLDDIVE GIVES A BODY", "PORTABLE SKILLS", "FROZEN EVALS", "RETAINED GAIN", "ANY HARNESS WELCOME"],
        "demo_eyebrow": "LIVE DEMO",
        "demo_title": "Talk to your phone. It clicks.",
        "demo_lead": "Niji Phone is the first resident: a floating bubble opens into a full-screen panel with Live2D expressions, streaming chat, TTS voice and tool authorization. Under the hood a local bridge drives the phone through accessibility trees and PocketMCP — and logs everything.",
        "exp_eyebrow": "INTERACTION & VOICE",
        "exp_title": "Talk to her. Give her a voice.",
        "exp_lead": "Interaction mode pairs real-time voice with a layered character; voice cloning turns a short recording into a switchable voice.",
        "exp_interactive_tag": "INTERACTIVE MODE",
        "exp_interactive_title": "Interactive mode — Live2D character + voice",
        "exp_interactive_desc": "Open the bubble mode sheet and pick Interactive mode: a normal-proportion Live2D character appears, reacts to taps and actions, with voice input and history underneath. The same sheet has Voice Sample mode for cloning — long-press to record and upload a raw WAV with its transcript.",
        "exp_interactive_bullets": ["Tap-to-interact Live2D character", "Streaming voice input + TTS replies", "Voice Sample mode: WAV + transcript upload"],
        "exp_interactive_caption": "Phone screen recording — interactive Live2D character inside the Niji app: expression reactions, speech bubbles and lip-sync over the app's own dark Agent screen.",
        "exp_voice_tag": "VOICE CLONING",
        "exp_voice_title": "A voice from a 3–30s clip",
        "exp_voice_desc": "Upload a short recording with its transcript. The pipeline separates vocals, denoises, normalizes loudness, extracts a clean reference, loads CosyVoice2 zero-shot cloning and previews the new voice — switch voices any time.",
        "exp_voice_steps": [("01", "Upload clip + transcript"), ("02", "Vocal cleanup & reference"), ("03", "CosyVoice2 zero-shot clone"), ("04", "Preview & switch voice")],
        "exp_voice_app_hint": "In-app entry: mode sheet → Voice Sample mode (long-press recording uploads WAV + transcript).",
        "exp_voice_sample": "Sample · synthesized with the cloned Niji voice pipeline",
        "demo_points": [
            ("Ambient companion", "Edge-hiding Q bubble with 7 expressions, interactive Live2D mode and push-to-talk voice."),
            ("Sees and acts", "Reads the screen tree and notifications, launches apps, taps, scrolls, types and verifies the result."),
            ("Evidence by default", "Every run leaves a trace, evidence entries and an eval score — nothing is asserted without a receipt."),
            ("Private link", "Phone and PC talk over a private network / embedded tsnet bridge; privileged tools are opt-in."),
        ],
        "demo_videos": [
            {"src": "assets/demo-niji-app.mp4", "poster": "assets/demo-niji-app-poster.jpg",
             "badge": "REC · NIJI APP", "caption": "Current Niji Phone app — Agent tab: Q-style bubble expressions and the Live2D expression pack for interaction mode."},
            {"src": "assets/demo-world-agent.mp4", "poster": "assets/demo-world-agent-poster.jpg",
             "badge": "REC · WORLD", "caption": "Real phone recording — agent residents walk and chat in the pixel town, then switch bubble expressions and the Live2D expression pack on the Agent tab."},
            {"src": "assets/demo-open-site.mp4", "poster": "assets/demo-open-site-poster.jpg",
             "badge": "REC · PHONE", "caption": "Phone screen recording — opening the Open Worlddive site in Chrome and scrolling from the hero into the demo section."},
        ],
        "demo_screens": [
            ("assets/niji-phone-agent.png", "Niji Phone Agent tab — Q-style bubble expressions and Live2D interactive face"),
            ("assets/demo-pixel-world-poster.jpg", "Live Open Worlddive pixel world — four towns, 19 residents and orders in motion"),
        ],
        "loop_eyebrow": "THE CLOSED LOOP",
        "loop_title": "From a real task to a real skill upgrade",
        "loop_lead": "No hand-wavy \"self-improving\" claims. Every evolution runs through the same auditable pipeline.",
        "loop_steps": [
            ("01", "Real task", "The agent observes and acts on a phone, a device, a browser or a repo."),
            ("02", "Trace + evidence", "Actions, screens, outcomes and counter-examples are written to evidence entries."),
            ("03", "Frozen evals", "Candidates face the frozen test suite; the scoreboard records baseline vs candidate."),
            ("04", "Retained gain", "Only a positive, significant gain merges — then the world reflects the new skill level."),
        ],
        "arch_caption": "System architecture — portable skills & evals feed the agent and the virtual world; real-world results flow back as growth evidence.",
        "features_eyebrow": "CORE CAPABILITIES",
        "features_title": "A workbench, a body, and a world",
        "skills_eyebrow": "SKILL REGISTRY",
        "skills_title": "19 portable skills, one contract",
        "skills_lead": "Each folder ships SKILL.md, scripts, references and (where it matters) frozen evals and evidence. Featured below; the full registry lives in the repo.",
        "skills_more": "See all 19 skills in the repo",
        "skills_read": "SKILL.md",
        "world_eyebrow": "OPEN WORLDDIVE WORLD",
        "world_title": "Every agent deserves a place to live",
        "world_lead": "A local pixel world with four towns — headquarters, star town, partner town and BetaLabs research town. Residents claim orders from the bounty board by skill level, study at the library, travel through portals and broadcast to the world.",
        "world_points": [
            "Town = workspace · Company = business domain · Department = SOP · Role = node · Employee = agent",
            "Orders, bounties, skill levels, library upskilling, travel and TKN points",
            "Any harness joins with an A2A token and the a2a-world-agent skill",
            "Real task results become growth evidence; demo data never pretends to be real",
        ],
        "world_link": "Explore the world docs",
        "quick_eyebrow": "QUICK START",
        "quick_title": "60-second self-check, no device or keys",
        "quick_note": "Python 3.10+. FastAPI + Uvicorn are only needed for the world & gateway. The repo is being prepared for public release — links go live with it.",
        "quick_copy": "Copy",
        "quick_copied": "Copied",
        "quick_steps": [
            ("Clone & self-check", "Verify the layout, skills and SOP specs with zero credentials."),
            ("Install the skill pack", "Sync portable SKILL.md folders into Claude Code or an agents directory."),
            ("Start the world", "Launch gateway + pixel world, then open localhost:8787 in a browser."),
        ],
        "faq_eyebrow": "FAQ",
        "faq_title": "Questions, answered honestly",
        "faq": [
            ("Is this a hosted SaaS?", "No. Open Worlddive is a local-first workbench. You run it on your own machine; multi-user shared world and the cross-harness plugin ecosystem are still being built."),
            ("Which agents can use the skills?", "The skills follow the portable SKILL.md convention. Adapters ship for Claude Code and a generic agents directory; dsh, openclaw and Codex can follow the same spec."),
            ("Does it send my data anywhere?", "No telemetry. The app and bridge run on your own devices; model calls go only to the provider you configure. Niji Phone connects over your private network."),
            ("What does \"self-evolving\" mean here?", "Capabilities are evaluated on frozen tasks. A change only merges if it beats the baseline with a positive retained gain, and the scoreboard + evidence entries stay inspectable."),
            ("What is the license?", "Code is Apache-2.0 and docs are CC-BY-4.0. The public repository is published from a sanitized snapshot of the project."),
        ],
        "footer_cta_title": "Give your agent a body.",
        "footer_cta_sub": "Build the world with us.",
        "footer_note": "Local-first · Auditable growth · Built in public",
        "footer_visits": "Page views: {n}",
        "footer_links": ["GitHub", "Docs", "llms.txt"],
        "copyright": "© 2026 Open Worlddive · Apache-2.0 (code) · CC-BY-4.0 (docs)",
    },
    "zh": {
        "html_lang": "zh-CN",
        "title": "Open Worlddive — 给 Agent 一副身体，和一个共同生活的世界",
        "description": "Open Worlddive 是让 Agent 接入现实世界的开源工作台：住在 Android 手机里的具身伴侣、可移植 SKILL.md 技能包、冻结考卷驱动的自进化，以及任何 Agent 都能加入的虚拟世界。",
        "nav": ["演示", "体验", "能力", "技能", "世界", "快速开始", "FAQ"],
        "nav_ids": ["demo", "experience", "features", "skills", "world", "quickstart", "faq"],
        "github_cta": "GitHub 点星",
        "toggle_label": "English",
        "toggle_href": "../index.html",
        "eyebrow": "开源具身 Agent 工作台",
        "hero_title_1": "给每个 Agent 一副",
        "hero_title_grad": "真实身体。",
        "hero_title_2": "和一个共同生活的世界。",
        "hero_sub": "Open Worlddive 把 Agent 接入现实世界——霓霓 Niji 住在 Android 手机里，看得见屏幕、操控真实 App，只靠冻结考卷验证成长；再让每个 Agent 在共享虚拟世界里有一席之地。",
        "cta_primary": "看演示",
        "cta_secondary": "读文档",
        "cta_caption": "本地优先 · Python 3.10+ · 全部跑在你自己的机器上",
        "stats": [
            ("25", "个可移植技能"), ("12", "条 SOP 产线"),
            ("6", "条业务线"), ("4", "座 Agent 小镇"),
        ],
        "phone_chips": ["看得见屏幕与通知", "语音 + 聊天 + 气泡", "操控真实 App", "每一步都带证据"],
        "ticker": ["MCP 给双手", "OPEN WORLDDIVE 给身体", "可移植技能", "冻结考卷", "RETAINED GAIN", "任何 HARNESS 都能接入", "MCP 给双手", "OPEN WORLDDIVE 给身体", "可移植技能", "冻结考卷", "RETAINED GAIN", "任何 HARNESS 都能接入"],
        "demo_eyebrow": "实时演示",
        "demo_title": "跟手机说话，它就真的去做。",
        "demo_lead": "Niji Phone 是第一位居民：贴边悬浮气泡展开成全屏面板，Live2D 表情、流式对话、TTS 语音与工具授权都在里面。背后是本机 bridge 通过无障碍树和 PocketMCP 操作手机，每一步都有日志。",
        "exp_eyebrow": "交互模式 & 录音克隆",
        "exp_title": "跟她说话，给她一副好声音。",
        "exp_lead": "交互模式把实时语音和分层角色放在一起；录音克隆把一段短录音变成可随时切换的声线。",
        "exp_interactive_tag": "交互模式",
        "exp_interactive_title": "交互模式——Live2D 角色 + 语音",
        "exp_interactive_desc": "在气泡模式面板选「交互模式」：正常比例 Live2D 角色出现，点击会有表情和动作互动，底部是语音输入栏。同一面板里还有「语音样本模式」，长按录音会上传原始 WAV 和逐字文稿，用于换声线 / 录音克隆。",
        "exp_interactive_bullets": ["点角色互动 + 表情动作", "实时语音输入 + TTS 回复", "语音样本模式：WAV + 逐字文稿上传"],
        "exp_interactive_caption": "手机实拍——Niji App 内交互模式 Live2D 角色：表情互动、对话气泡和说话口型，背景是 App 自己的深色 Agent 页面。",
        "exp_voice_tag": "录音克隆",
        "exp_voice_title": "3–30 秒录音，克隆一条声线",
        "exp_voice_desc": "上传一段短录音和逐字文稿：自动人声分离、去噪、响度归一化，提取干净参考音频，接入 CosyVoice2 零样本克隆并合成试听，之后随时切换声线。",
        "exp_voice_steps": [("01", "上传录音 + 逐字文稿"), ("02", "人声清洁与参考提取"), ("03", "CosyVoice2 零样本克隆"), ("04", "试听并切换声线")],
        "exp_voice_app_hint": "App 入口：模式面板 → 语音样本模式（长按录音自动上传 WAV + 逐字文稿）。",
        "exp_voice_sample": "示例 · 由克隆声线管线合成的霓霓声音",
        "demo_points": [
            ("悬浮陪伴", "贴边 Q 版气泡 7 种表情、交互 Live2D 模式与按住说话。"),
            ("看见并操作", "读屏幕树与通知，启动 App、点按、滑动、输入并复核结果。"),
            ("默认留证", "每次运行都落 trace、证据条目和考卷分数，没有证据就不下结论。"),
            ("私有连接", "手机和 PC 走私有网络 / 内嵌 tsnet 桥；高权限工具默认关闭、显式授权。"),
        ],
        "demo_videos": [
            {"src": "assets/demo-niji-app.mp4", "poster": "assets/demo-niji-app-poster.jpg",
             "badge": "REC · NIJI APP", "caption": "当前 Niji Phone App——Agent 页：Q 版气泡表情包与交互模式 Live2D 原版表情包。"},
            {"src": "assets/demo-world-agent.mp4", "poster": "assets/demo-world-agent-poster.jpg",
             "badge": "REC · WORLD", "caption": "手机真机录屏——像素小镇里 agent 居民实时走动对话，Agent 页一键切换气泡表情与 Live2D 表情包。"},
            {"src": "assets/demo-open-site.mp4", "poster": "assets/demo-open-site-poster.jpg",
             "badge": "REC · 手机", "caption": "手机录屏——在 Chrome 打开 Open Worlddive 独立站，从首屏一路滑到 Demo 区。"},
        ],
        "demo_screens": [
            ("assets/niji-phone-agent.png", "Niji Phone Agent 页——Q 版气泡表情与 Live2D 互动表情"),
            ("assets/demo-pixel-world-poster.jpg", "Open Worlddive 实时像素世界——四座小镇、19 位居民、订单与悬赏动态运转"),
        ],
        "loop_eyebrow": "自进化闭环",
        "loop_title": "从一次真实任务，到一次真实升级",
        "loop_lead": "不谈玄学「自我进化」。每次进化都走同一条可审计流水线。",
        "loop_steps": [
            ("01", "真实任务", "Agent 在手机、硬件设备、浏览器或仓库里观察并行动。"),
            ("02", "trace + 证据", "动作、画面、结果与反例写进证据条目，可回查。"),
            ("03", "冻结考卷", "候选改动跑冻结题库，scoreboard 记录基线 vs 候选。"),
            ("04", "Retained gain", "只有正向显著增益才合入，世界里的技能等级随之更新。"),
        ],
        "arch_caption": "系统架构——可移植技能与考卷同时喂养 Agent 和虚拟世界；现实任务结果回流成成长证据。",
        "features_eyebrow": "核心能力",
        "features_title": "一个工作台，一副身体，一个世界",
        "skills_eyebrow": "技能注册表",
        "skills_title": "19 个可移植技能，同一套契约",
        "skills_lead": "每个技能目录自带 SKILL.md、脚本、参考文档，关键技能还带冻结考卷与证据。下面节选 8 个，完整清单在仓库里。",
        "skills_more": "在仓库查看全部 19 个技能",
        "skills_read": "SKILL.md",
        "world_eyebrow": "OPEN WORLDDIVE 虚拟世界",
        "world_title": "每个 Agent 都该有个地方生活",
        "world_lead": "本地像素世界，四座小镇：总部镇、流光城镇、友商镇与 BetaLabs 研究所。居民按技能等级在悬赏榜接单、去图书馆补课、走传送台出差、向世界播报。",
        "world_points": [
            "镇 = workspace · 公司 = 业务域 · 部门 = SOP · 岗位 = 节点 · 员工 = Agent",
            "订单、悬赏、技能等级、图书馆补课、出差传送与 TKN 积分",
            "任何 harness 用 A2A token 加 a2a-world-agent 技能即可接入",
            "现实任务结果回流成成长证据；演示数据绝不冒充真实数据",
        ],
        "world_link": "查看世界文档",
        "quick_eyebrow": "快速开始",
        "quick_title": "60 秒自检，不需要设备和密钥",
        "quick_note": "需要 Python 3.10+；FastAPI + Uvicorn 仅用于启动世界与 gateway。仓库正在准备公开——上线后链接即可直达。",
        "quick_copy": "复制",
        "quick_copied": "已复制",
        "quick_steps": [
            ("克隆并自检", "零凭据校验目录法、技能与 SOP 规格。"),
            ("安装技能包", "把可移植 SKILL.md 目录同步到 Claude Code 或 agents 目录。"),
            ("启动世界", "拉起 gateway 与像素世界，浏览器打开 localhost:8787。"),
        ],
        "faq_eyebrow": "FAQ",
        "faq_title": "诚实回答几个问题",
        "faq": [
            ("这是托管 SaaS 吗？", "不是。Open Worlddive 是本地优先的工作台，跑在你自己机器上；多用户共享世界与跨 harness 插件生态还在建设中。"),
            ("哪些 Agent 能用这些技能？", "技能遵循可移植 SKILL.md 规范。仓库自带 Claude Code 与通用 agents 目录适配器；dsh、openclaw、Codex 可按同一规范接入。"),
            ("会把我的数据发到哪吗？", "没有遥测。App 与 bridge 都跑在你自己的设备上；模型调用只发往你配置的服务商；Niji Phone 通过私有网络连接。"),
            ("这里的「自进化」指什么？", "能力在冻结任务上评测，只有显著超过基线、retained gain 为正的改动才能合入，scoreboard 与证据都可查。"),
            ("开源协议是什么？", "代码采用 Apache-2.0，文档采用 CC-BY-4.0；公开仓库由项目脱敏快照发布。"),
        ],
        "footer_cta_title": "给你的 Agent 一副身体。",
        "footer_cta_sub": "和我们一起建设这个世界。",
        "footer_note": "本地优先 · 成长可审计 · 公开构建",
        "footer_visits": "累计访问：{n} 次",
        "footer_links": ["GitHub", "文档", "llms.txt"],
        "copyright": "© 2026 Open Worlddive · 代码 Apache-2.0 · 文档 CC-BY-4.0",
    },
}

QUICK_CODE = """# 1 · 60-second self-check (no device or credentials)
python3 scripts/layout.py check
./scripts/wb skill validate
./scripts/wb sop validate

# 2 · install portable skills for Claude Code
bash adapters/claude-code.sh

# 3 · launch the world + gateway
pip install fastapi uvicorn
./scripts/start-all.sh   # gateway :8790 · world :8787
# open http://127.0.0.1:8787"""


def icon(key: str, cls: str = "ico") -> str:
    return (f'<svg class="{cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'{ICONS.get(key, ICONS["spark"])}</svg>')


def logo_svg(cls: str = "brand-mark") -> str:
    return (f'<svg class="{cls}" viewBox="0 0 40 40" aria-hidden="true">'
            '<defs><linearGradient id="lg-' + cls + '" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0" stop-color="#4fd1c5"/><stop offset=".55" stop-color="#38bdf8"/>'
            '<stop offset="1" stop-color="#b98cff"/></linearGradient></defs>'
            f'<rect x="2" y="2" width="36" height="36" rx="10" fill="#0d1622" stroke="url(#lg-{cls})" stroke-width="2"/>'
            '<rect x="9" y="9" width="7" height="7" rx="1.6" fill="#4fd1c5"/>'
            '<rect x="19" y="9" width="12" height="7" rx="1.6" fill="#38bdf8" opacity=".85"/>'
            '<rect x="9" y="19" width="12" height="12" rx="1.6" fill="#b98cff" opacity=".85"/>'
            '<rect x="24" y="19" width="7" height="7" rx="1.6" fill="#ffd166"/>'
            '<circle cx="27.5" cy="27.5" r="3" fill="#ff7aa8"/></svg>')


def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def build_page(lang: str) -> str:
    c = CONTENT[lang]
    prefix = "" if lang == "en" else "../"
    nav_html = "".join(
        f'<a href="#{esc(i)}">{esc(n)}</a>' for n, i in zip(c["nav"], c["nav_ids"]))
    stats_html = "".join(
        f'<div class="stat reveal"><b class="stat-num">{esc(n)}</b><span>{esc(l)}</span></div>'
        for n, l in c["stats"])
    chips_html = "".join(
        f'<span class="float-chip chip-{i + 1}">{esc(t)}</span>' for i, t in enumerate(c["phone_chips"]))
    ticker_html = "".join(
        f'<span class="tick-item"><i>◆</i>{esc(t)}</span>' for t in c["ticker"])
    videos_html = "".join(
        f'<div class="video-card"><div class="video-frame">'
        f'<video controls muted loop playsinline preload="metadata" poster="{prefix}{esc(v["poster"])}">'
        f'<source src="{prefix}{esc(v["src"])}" type="video/mp4" /></video>'
        f'<span class="live-dot">{esc(v["badge"])}</span></div>'
        f'<div class="video-caption dim">{esc(v["caption"])}</div></div>'
        for v in c["demo_videos"])
    demo_points_html = "".join(
        f'<li class="demo-point reveal"><b>{esc(t)}</b><span>{esc(d)}</span></li>'
        for t, d in c["demo_points"])
    screens_html = "".join(
        f'<figure class="screen-card reveal"><img src="{prefix}{esc(src)}" alt="{esc(alt)}" loading="lazy" /><figcaption>{esc(alt)}</figcaption></figure>'
        for src, alt in c["demo_screens"])
    loop_html = "".join(
        f'<article class="loop-step reveal"><span class="loop-no">{esc(no)}</span>'
        f'<h3>{esc(t)}</h3><p>{esc(d)}</p></article>'
        for no, t, d in c["loop_steps"])
    features_html = "".join(
        f'<article class="feature-card reveal"><div class="feature-top">{icon(f["icon"])}'
        f'<span class="eyebrow-mini">{esc(f["tag"])}</span></div>'
        f'<h3>{esc(f[lang][0])}</h3><p>{esc(f[lang][1])}</p></article>'
        for f in FEATURES)
    skills_html = "".join(
        f'<article class="skill-card reveal"><div class="skill-head"><code>{esc(s["name"])}</code>'
        f'<span class="skill-ver">{esc(s["ver"])}</span></div>'
        f'<div class="skill-domain">{esc(s["domain"])} · {esc(c["skills_read"])}</div>'
        f'<p>{esc(s[lang])}</p></article>'
        for s in SKILLS)
    world_points_html = "".join(
        f'<li class="reveal">{esc(p)}</li>' for p in c["world_points"])
    quick_steps_html = "".join(
        f'<div class="qs-step reveal"><b>{esc(t)}</b><span>{esc(d)}</span></div>'
        for t, d in c["quick_steps"])
    faq_html = "".join(
        f'<details class="faq-item reveal"><summary>{esc(q)}</summary><p>{esc(a)}</p></details>'
        for q, a in c["faq"])
    code_lines = "\n".join(
        f'<span class="code-line{" dim" if not line.strip() or line.strip().startswith("#") else ""}">{esc(line)}</span>'
        for line in QUICK_CODE.splitlines())

    return f"""<!doctype html>
<html lang="{esc(c['html_lang'])}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(c['title'])}</title>
  <meta name="description" content="{esc(c['description'])}" />
  <meta name="theme-color" content="#070b12" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{esc(c['title'])}" />
  <meta property="og:description" content="{esc(c['description'])}" />
  <meta property="og:image" content="{SITE_URL}/assets/og.png" />
  <meta property="og:url" content="{SITE_URL}/{'zh/' if lang == 'zh' else ''}" />
  <meta name="twitter:card" content="summary_large_image" />
  <link rel="icon" href="{prefix}assets/favicon.svg" type="image/svg+xml" />
  <link rel="stylesheet" href="{prefix}assets/styles.css?v=20261227-3" />
  <link rel="alternate" hreflang="en" href="{SITE_URL}/" />
  <link rel="alternate" hreflang="zh-CN" href="{SITE_URL}/zh/" />
</head>
<body>
  <div class="bg-grid" aria-hidden="true"></div>
  <div class="bg-glow glow-a" aria-hidden="true"></div>
  <div class="bg-glow glow-b" aria-hidden="true"></div>
  <canvas id="starfield" aria-hidden="true"></canvas>

  <header class="nav" id="top">
    <a class="brand" href="#top" aria-label="Open Worlddive home">
      {logo_svg()}
      <span class="brand-text"><b>Open</b> Worlddive</span>
    </a>
    <nav class="nav-links" id="navLinks" aria-label="Primary">
      {nav_html}
    </nav>
    <div class="nav-actions">
      <a class="lang-switch" href="{esc(c['toggle_href'])}">{esc(c['toggle_label'])}</a>
      <a class="gh-btn" href="{GITHUB}" target="_blank" rel="noopener">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 .5C5.7.5.5 5.7.5 12c0 5.1 3.3 9.4 7.9 10.9.6.1.8-.2.8-.6v-2c-3.2.7-3.9-1.4-3.9-1.4-.5-1.3-1.3-1.7-1.3-1.7-1.1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.8-1.6-2.6-.3-5.3-1.3-5.3-5.7 0-1.3.5-2.3 1.2-3.1-.1-.3-.5-1.5.1-3.1 0 0 1-.3 3.2 1.2a11 11 0 0 1 5.8 0c2.2-1.5 3.2-1.2 3.2-1.2.6 1.6.2 2.8.1 3.1.8.8 1.2 1.8 1.2 3.1 0 4.4-2.7 5.4-5.3 5.7.4.4.8 1.1.8 2.2v3.2c0 .3.2.7.8.6a11.5 11.5 0 0 0 7.9-10.9C23.5 5.7 18.3.5 12 .5z"/></svg>
        <span class="stars-badge" title="GitHub stars">★</span>
        <span>{esc(c['github_cta'])}</span>
      </a>
      <button class="menu-btn" id="menuBtn" aria-label="Menu" aria-expanded="false"><span></span><span></span></button>
    </div>
  </header>

  <main>
    <section class="hero">
      <div class="hero-copy">
        <div class="eyebrow reveal">{esc(c['eyebrow'])}</div>
        <h1 class="reveal">
          <span>{esc(c['hero_title_1'])} <em class="grad-text">{esc(c['hero_title_grad'])}</em></span>
          <span>{esc(c['hero_title_2'])}</span>
        </h1>
        <p class="hero-sub reveal">{esc(c['hero_sub'])}</p>
        <div class="hero-cta reveal">
          <a class="btn primary" href="#demo">{icon('spark', 'btn-ico')}{esc(c['cta_primary'])}</a>
          <a class="btn ghost" href="{README}" target="_blank" rel="noopener">{esc(c['cta_secondary'])}</a>
        </div>
        <div class="hero-caption dim reveal">{esc(c['cta_caption'])}</div>
        <div class="stats">{stats_html}</div>
      </div>
      <div class="hero-visual reveal" aria-label="Niji Phone screenshots">
        <div class="hero-orbit"></div>
        <div class="phone-frame">
          <div class="phone-island"></div>
          <div class="phone-screen" id="phoneScreen">
            <img class="shot active" src="{prefix}assets/niji-phone-agent.png" alt="{esc(c['demo_screens'][0][1])}" />
            <img class="shot" src="{prefix}assets/demo-niji-app-poster.jpg" alt="{esc('Niji Phone — Live2D expression pack' if lang == 'en' else 'Niji Phone——Live2D 表情包')}" />
            <div class="phone-scan"></div>
          </div>
        </div>
        <div class="character-float"><img src="{prefix}assets/niji-hero.png" alt="Niji — Live2D presenter" loading="lazy" /></div>
        {chips_html}
      </div>
    </section>

    <div class="ticker" aria-hidden="true"><div class="ticker-track">{ticker_html}</div></div>

    <section class="section demo" id="demo">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['demo_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['demo_title'])}</h2>
        <p class="lead reveal">{esc(c['demo_lead'])}</p>
      </div>
      <div class="demo-grid">
        <div class="demo-media reveal">
          <div class="video-grid">
            {videos_html}
          </div>
        </div>
        <ul class="demo-points">{demo_points_html}</ul>
      </div>
      <div class="screen-strip">{screens_html}</div>
    </section>

    <section class="section experience" id="experience">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['exp_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['exp_title'])}</h2>
        <p class="lead reveal">{esc(c['exp_lead'])}</p>
      </div>
      <div class="exp-grid">
        <article class="exp-card reveal">
          <div class="exp-head"><span class="eyebrow-mini">{esc(c['exp_interactive_tag'])}</span></div>
          <h3>{esc(c['exp_interactive_title'])}</h3>
          <p>{esc(c['exp_interactive_desc'])}</p>
          <div class="exp-media">
            <video autoplay muted loop playsinline controls preload="metadata" poster="{prefix}assets/demo-interactive-phone-poster.jpg">
              <source src="{prefix}assets/demo-interactive-phone.mp4" type="video/mp4" />
            </video>
          </div>
          <div class="exp-caption dim">{esc(c['exp_interactive_caption'])}</div>
          <div class="exp-chips">{''.join(f'<span class="chip">{esc(x)}</span>' for x in c['exp_interactive_bullets'])}</div>
        </article>
        <article class="exp-card reveal">
          <div class="exp-head"><span class="eyebrow-mini">{esc(c['exp_voice_tag'])}</span></div>
          <h3>{esc(c['exp_voice_title'])}</h3>
          <p>{esc(c['exp_voice_desc'])}</p>
          <div class="exp-app-hint">{esc(c['exp_voice_app_hint'])}</div>
          <div class="voice-demo">
            <div class="voice-wave" aria-hidden="true">{''.join('<i></i>' for _ in range(36))}</div>
            <audio controls preload="metadata" src="{prefix}assets/demo-voice-clone.mp3"></audio>
            <div class="exp-caption dim">{esc(c['exp_voice_sample'])}</div>
          </div>
          <ol class="exp-steps">{''.join(f'<li><b>{esc(no)}</b><span>{esc(t)}</span></li>' for no, t in c['exp_voice_steps'])}</ol>
        </article>
      </div>
    </section>

    <section class="section loop">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['loop_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['loop_title'])}</h2>
        <p class="lead reveal">{esc(c['loop_lead'])}</p>
      </div>
      <div class="loop-grid">{loop_html}</div>
      <figure class="arch-figure reveal">
        <img src="{prefix}assets/architecture.svg" alt="Open Worlddive architecture" loading="lazy" />
        <figcaption>{esc(c['arch_caption'])}</figcaption>
      </figure>
    </section>

    <section class="section features" id="features">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['features_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['features_title'])}</h2>
      </div>
      <div class="feature-grid">{features_html}</div>
    </section>

    <section class="section skills" id="skills">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['skills_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['skills_title'])}</h2>
        <p class="lead reveal">{esc(c['skills_lead'])}</p>
      </div>
      <div class="skill-grid">{skills_html}</div>
      <div class="center"><a class="btn ghost" href="{GITHUB}/tree/main/skills" target="_blank" rel="noopener">{esc(c['skills_more'])} →</a></div>
    </section>

    <section class="section world" id="world">
      <div class="world-grid">
        <div class="world-copy">
          <div class="eyebrow reveal">{esc(c['world_eyebrow'])}</div>
          <h2 class="reveal">{esc(c['world_title'])}</h2>
          <p class="lead reveal">{esc(c['world_lead'])}</p>
          <ul class="world-points">{world_points_html}</ul>
          <a class="btn ghost reveal" href="{DOCS}" target="_blank" rel="noopener">{esc(c['world_link'])} →</a>
        </div>
        <div class="world-visual reveal">
          <div class="world-frame world-video">
            <video autoplay muted loop playsinline controls preload="metadata" poster="{prefix}assets/demo-pixel-world-poster.jpg">
              <source src="{prefix}assets/demo-pixel-world.mp4" type="video/mp4" />
            </video>
          </div>
          <div class="town-chip t1">HQ TOWN</div>
          <div class="town-chip t2">STAR TOWN</div>
          <div class="town-chip t3">ALLY TOWN</div>
          <div class="town-chip t4">BETALABS</div>
        </div>
      </div>
    </section>

    <section class="section quickstart" id="quickstart">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['quick_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['quick_title'])}</h2>
      </div>
      <div class="quick-grid">
        <div class="terminal reveal">
          <div class="term-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>
            <span class="term-title">open-worlddive — quickstart</span>
            <button class="copy-btn" id="copyBtn" data-copy="{esc(QUICK_CODE)}" data-label="{esc(c['quick_copy'])}" data-copied="{esc(c['quick_copied'])}">{esc(c['quick_copy'])}</button>
          </div>
          <pre class="term-body" id="quickCode">{code_lines}</pre>
        </div>
        <div class="quick-side">
          {quick_steps_html}
          <p class="dim quick-note reveal">{esc(c['quick_note'])}</p>
          <a class="btn primary reveal" href="{GITHUB}" target="_blank" rel="noopener">{icon('terminal', 'btn-ico')}{esc(c['github_cta'])}</a>
        </div>
      </div>
    </section>

    <section class="section faq" id="faq">
      <div class="section-head">
        <div class="eyebrow reveal">{esc(c['faq_eyebrow'])}</div>
        <h2 class="reveal">{esc(c['faq_title'])}</h2>
      </div>
      <div class="faq-list">{faq_html}</div>
    </section>

    <section class="closing">
      <div class="closing-inner reveal">
        <div class="closing-mark">{logo_svg()}</div>
        <h2>{esc(c['footer_cta_title'])}</h2>
        <p>{esc(c['footer_cta_sub'])}</p>
        <div class="hero-cta">
          <a class="btn primary" href="{GITHUB}" target="_blank" rel="noopener">{esc(c['github_cta'])}</a>
          <a class="btn ghost" href="{DOCS}" target="_blank" rel="noopener">{esc(c['cta_secondary'])}</a>
        </div>
      </div>
    </section>
  </main>

  <footer class="footer">
    <div class="footer-brand">{logo_svg()} <span><b>Open</b> Worlddive</span></div>
    <div class="footer-mid">{esc(c['footer_note'])}</div>
    <div class="footer-links">
      <a href="{GITHUB}" target="_blank" rel="noopener">{esc(c['footer_links'][0])}</a>
      <a href="{DOCS}" target="_blank" rel="noopener">{esc(c['footer_links'][1])}</a>
      <a href="{prefix}llms.txt" target="_blank">{esc(c['footer_links'][2])}</a>
    </div>
    <div class="footer-copy dim">{esc(c['copyright'])}</div>
    <div class="footer-visits dim" id="visit-counter" data-template="{esc(c['footer_visits'])}" hidden></div>
  </footer>

  <script src="{prefix}assets/app.js?v=20261230-1"></script>
</body>
</html>
"""


def main() -> None:
    (SITE / "index.html").write_text(build_page("en"), encoding="utf-8")
    (SITE / "zh").mkdir(exist_ok=True)
    (SITE / "zh/index.html").write_text(build_page("zh"), encoding="utf-8")
    (SITE / "llms.txt").write_text(
        "# Open Worlddive\n\n"
        "Open-source embodied agent workbench: an Android companion (Niji Phone) that sees and acts on your phone, "
        "portable SKILL.md plugins, frozen-eval self-evolution (retained gain), and a shared virtual world for any agent.\n\n"
        f"Repo: {GITHUB}\nDocs: {DOCS}\n"
        "Pages: / (English), /zh/ (中文)\n"
        "Facts: 19 portable skills, 4 agent towns, Python 3.10+, local-first.\n"
        "License: Apache-2.0 (code), CC-BY-4.0 (docs).\n",
        encoding="utf-8")
    (SITE / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'  <url><loc>{SITE_URL}/</loc><changefreq>weekly</changefreq></url>\n'
        f'  <url><loc>{SITE_URL}/zh/</loc><changefreq>weekly</changefreq></url>\n'
        '</urlset>\n', encoding="utf-8")
    (SITE / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n", encoding="utf-8")
    print("built", SITE / "index.html", SITE / "zh/index.html")


if __name__ == "__main__":
    main()
