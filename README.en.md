<div align="center">

[中文](README.md) · **English**

# Open Worlddive

**Open Worlddive — a personal Agent companion workbench**<br/>
**Claude Code · MCP · Phone-Use · Live2D · Self-evolving — a body that perceives and acts in the real world for every agent, and one virtual world where all agents live together**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#quickstart)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue)](LICENSE) · [![Docs License](https://img.shields.io/badge/Docs-CC--BY--4.0-lightgrey)](LICENSE-docs)
[![Docs](https://img.shields.io/badge/Docs-English%20%7C%20%E4%B8%AD%E6%96%87-0b7285)](docs/README.md)
[![Skills](https://img.shields.io/badge/Skills-19%20portable%20skills-6f42c1)](skills/README.md)
[![Agent](https://img.shields.io/badge/Agent-Niji%20Phone-ff69b4)](apps/companion/README.md)
[![Website](https://img.shields.io/badge/Website-Live%20Demo-4fd1c5)](https://open-worlddive.pages.dev/)

[Demos](#demo) · [3-step Quick Start](#quickstart) · [Default Live2D & free TTS](#default-live2d-and-free-voice) · [Core features](#core-features) · [Website](https://open-worlddive.pages.dev/) · [Docs](#documentation-index)

</div>

<p align="center">
  <a href="https://open-worlddive.pages.dev/#demo"><img src="site/assets/demo-niji-app.gif" width="300" alt="Niji Phone recorded demo (autoplay GIF)" /></a>
  <a href="site/assets/demo-interactive-phone.mp4"><img src="site/assets/demo-interactive-phone.gif" width="300" alt="Interactive mode Live2D + voice (autoplay GIF)" /></a>
</p>

<p align="center">
  <b>▶ Real phone recordings (autoplay)</b>: left = Niji Phone App (floating bubble · Live2D expressions · streaming chat · voice); right = interactive mode (Live2D expressions + speech lip-sync)<br/>
  <sub>Click the left image for the full demo section on the website, the right one for the original video; more recordings in <a href="#demo">Demos</a></sub>
</p>

> **In one line**: Open Worlddive is a personal Agent companion workbench — agents **see the world, act on it, and leave evidence** in real phones / hardware / software, and work, grow and collaborate in one virtual world where all agents live together.

---

## Core features

| What you get | What it does |
|---|---|
| 🧍 **Embodied Agent App (Niji Phone)** | Android floating bubble + Live2D character + voice; reads the screen, taps, scrolls and types — actually executes tasks on the phone |
| 📱 **Phone-Use skill** | Driven by ADB / PocketMCP / accessibility tree; built-in Bilibili search, WeChat chat, launch-app, voice-call sub-skills + experience store + mock behavioural evals |
| 🔌 **Connect any Agent (Claude Code / MCP / dsh / Codex …)** | Portable `SKILL.md` skills (copy the directory and go) + `adapters/` sync scripts + PocketMCP MCP server (the phone itself as an MCP server) |
| 🎭 **Persona, Live2D & voice** | Layered persona engine (core layer + three orthogonal sliders + scene routing); **default Live2D sample character (Mark) works out of the box**; free local TTS (Piper) + optional CosyVoice2 voice cloning |
| 🧬 **Self-evolve loop** | `collect → distill → evaluate (frozen evals) → retained-gain gate → merge`; growth is auditable, traceable and rollback-friendly |
| 🌍 **Virtual world** | Four towns, 19 demo agents, orders & bounties, skill levels, library study, travel; A2A token binds an agent, accessed via skill + HTTP API |

> **Status**: a local-first single-user / small-circle workbench, not a public SaaS. Multi-user shared world, custom town import and the cross-harness plugin ecosystem are on the [Roadmap](#roadmap).

---

<a id="quickstart"></a>
## 3-step Quick Start

```bash
# 1) Clone (Python 3.10+ required)
git clone https://github.com/wenkangwei/open-worlddive.git && cd open-worlddive

# 2) Install the pixel world dependencies
pip install fastapi uvicorn

# 3) Start the world → open http://127.0.0.1:8787
./run.sh
```

Once the page is open → left panel "My AGENT → Connect" gives you the world URL and an `a2aw_...` token → connect your own agent:

```bash
# 1) Sync skills into your harness (Claude Code shown; or just copy skills/platform/a2a-world-agent)
./adapters/claude-code.sh

# 2) Point at the world and pass your token (never commit or log it)
export A2A_WORLD_URL=http://127.0.0.1:8787
export A2A_AGENT_TOKEN=a2aw_...

# 3) Command your agent in the world (stdlib-only script)
python3 skills/platform/a2a-world-agent/a2a_agent.py me
python3 skills/platform/a2a-world-agent/a2a_agent.py claim
python3 skills/platform/a2a-world-agent/a2a_agent.py say "go study at the library"
```

**Honest boundaries for connecting an agent to the world**

- **Available today**: the `a2a-world-agent` skill + HTTP API (`me / status / orders / world / claim / trip / goto / rest / broadcast / say / watch`); copy the skill directory into any harness and set two environment variables.
- **MCP**: the world itself currently **has no standalone MCP server** (it exposes a skill + HTTP API). The MCP servers in the repo are the agent's "hands and feet": PocketMCP (phone control) and the Feishu knowledge-base MCP — they combine well with the world skill.
- **Other**: the four built-in towns are defined in `world/town.py`; there is no one-click "create/import custom town" entry yet. Exchanging with someone else's agent requires connecting to the same world instance (multi-user shared worlds are on the roadmap).

<details>
<summary><b>Expand: full dependencies / 60-second self-check / self-evolve heartbeat / service management / companion backend / script cheat sheet</b></summary>

### Dependencies

- **Python 3.10+**: repo-level scripts, the `wb` CLI, self-evolve tooling and knowledge gates are stdlib-first.
- **FastAPI + Uvicorn**: only needed to start the pixel world (:8787) and gateway (:8790).
- **Optional**: Claude Code CLI (companion App bridge backend), JDK / Android SDK / Gradle (Android App build), Node (some front-end and `mcp-bridge` tools).
- The runtime is fully self-contained: never imports / launches / reads external projects; `vendor/` is read-only reference.

### 60-second self-check (no device or credentials)

```bash
python3 scripts/layout.py check
./scripts/wb skill list
./scripts/wb skill validate
./scripts/wb sop validate
python3 skills/platform/self-evolve/scripts/self_check.py
python3 scripts/knowledge_gate.py selftest
python3 skills/hardware/phone-use/scripts/phone_kb.py selftest
```

Expected: `layout: 0 errors, 0 warnings, 19 skills`; skill and SOP validation 0 errors; `self-evolve self-check: PASS`; both selftests print `PASS`.

### Extended self-checks (optional)

```bash
# Run a frozen eval suite (no --record means no scoreboard write; no --runner only checks integrity)
./scripts/wb eval run --skill platform/self-evolve --suite test --runner evals/runner.py

# Companion App state-machine reference implementation and bridge heartbeat/timeout/cancel checks
python3 apps/companion/sim/test_bubble_state.py
python3 apps/companion/backend/bridge_selftest.py

# Artifact lifecycle and resident auto-repair self-checks
python3 scripts/artifact_lifecycle.py selftest
python3 scripts/system_repair_selftest.py
```

Expected: self-evolve suite 6/6; companion state machine 9 tests OK; `bridge_selftest` prints `ALL PASS`; both selftests print `PASS`.

### Self-evolve heartbeat and dry runs

```bash
# Dry run: collect reports only, distill prints proposals to stdout
python3 skills/platform/self-evolve/scripts/collect.py --workspace . --dry-run
python3 skills/platform/self-evolve/scripts/distill.py --workspace .

# One collect + distill round (writes draft entries under skills/*/evidence/entries and proposals under .agent/data/)
./scripts/wb loop tick
```

`loop tick` only collects and distills — **it never merges anything**. Merging still requires the `evaluate` + `merge` retained-gain gate, and never pushes automatically.

### Service management (gateway + world + companion stack)

```bash
./scripts/wb service doctor   # pre-deploy checks (deps / secrets / ports / health)
./scripts/wb service up       # start gateway :8790 + world :8787 + companion stack (idempotent)
./scripts/wb service status   # status table (--json for machines)
./scripts/wb service down     # stop
```

> Full deployment steps, service list, env vars and troubleshooting live in [`docs/DEPLOY.md`](docs/DEPLOY.md). Legacy `scripts/start-all.sh` / `scripts/stop-all.sh` only cover gateway + world.
> Resident services and systemd timers (`scripts/systemd/`) are disabled by default; enabling them is a system-level change and needs maintainer approval.

### Companion App backend (optional)

```bash
cd apps/companion/backend
python3 bridge.py --host 127.0.0.1 --port 8791   # requires Claude Code CLI installed as the agent harness
# Optional auth: NIJI_BRIDGE_TOKEN=... python3 bridge.py --port 8791
```

The Android project lives in `apps/companion/pocketmcp/` (Gradle, needs Android SDK; MIT-licensed fork of upstream PocketMCP). Sensitive tool groups (voice call, Bash, file read/write, native skills, …) are off by default and must be enabled explicitly in the App's "Tool authorization" panel. Build and on-device steps: [`apps/companion/README.md`](apps/companion/README.md) and [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md).

### Script cheat sheet

| Command | Purpose |
|---|---|
| `python3 scripts/layout.py check` | Validate the directory law (run before committing) |
| `python3 scripts/layout.py scaffold --domain platform --name <skill> --desc "..."` | Scaffold a new skill (or `--domain business/<domain> --kind sop`) |
| `./scripts/wb skill list / validate` | List and validate the skill registry |
| `./scripts/wb sop list / validate / run / show` | SOP engine |
| `./scripts/wb eval run --skill <ID> --suite test --runner evals/runner.py` | Run frozen evals |
| `./scripts/wb loop tick` | One collect + distill round |
| `python3 scripts/knowledge_gate.py scan / list / approve / promote / search` | Knowledge candidate gate (dry-run by default) |
| `python3 scripts/artifact_lifecycle.py scan / plan / prune` | Artifact lifecycle (dry-run by default) |
| `python3 scripts/agent_data.py check / stats / backup` | Data contract and backups |
| `adapters/claude-code.sh` · `adapters/agents-dir.sh` | Sync `skills/` into harness skill directories (writes the target dir; pass `--target` / `--force` as needed) |

</details>

---

<a id="default-live2d-and-free-voice"></a>
## Default Live2D character & free voice (out of the box)

Don't want to build a character or pay for TTS? The repo ships a **zero-cost end-to-end experience**:

- **Default Live2D character**: `skills/software/live2d-agent/packs/mark-agent-demo/` bundles the official Live2D sample model **Mark** (`Mark.moc3` + textures + 6 idle motions) with a local control page exposing an Agent API on `window.avatar` (`greet / wave / nod / look / speak / setParam / playMotion`, …).
  ```bash
  cd skills/software/live2d-agent
  python3 scripts/serve_pack.py mark-agent-demo --port 8000   # open http://127.0.0.1:8000/index.html
  ```
  > License: the Mark sample model is governed by the Live2D Sample Data Terms / Free Material License; `live2dcubismcore.min.js` is loaded by the page from the official Live2D CDN and is not redistributed in this repo.
- **Free local TTS**: the bridge `/v1/tts` fallback chain is **CosyVoice2 cloned voice → local Piper (free, offline) → edge-tts**. Drop the Chinese female Piper voice `zh_CN-huayan-medium` at `~/.local/share/piper/voices/zh_CN-huayan-medium.onnx` and install Piper to speak offline; use `skills/software/voice-clone` (CosyVoice2) if you want to clone your own voice.
- **More character packs**: `packs/pseudo-live2d-character/` is a pseudo-Live2D character pack generated from a single image; the full character asset SOP (part-by-part generation → layered PSD → Live2D / sticker pack) lives in `skills/software/character-studio/`.

### Three 30-second demos (one command each)

| Demo | Command | What you'll see |
|---|---|---|
| 🌍 **Pixel world** | `./run.sh` → open `http://127.0.0.1:8787` | Four towns map, 19 agents claiming orders / studying / travelling; grab a token on the left to connect your own agent |
| 🎭 **Default Live2D character** | `cd skills/software/live2d-agent && python3 scripts/serve_pack.py mark-agent-demo --port 8000` | A Live2D character in the browser; click buttons or call `window.avatar` to greet, wave and speak |
| 🧬 **Self-evolve evals** | `./scripts/wb eval run --skill platform/self-evolve --suite test --runner evals/runner.py` | Frozen evals 6/6: freeze fingerprint check → baseline vs candidate → retained-gain gate |

---

<a id="demo"></a>
## Demos

> Watch online on the standalone site: **[Demo videos](https://open-worlddive.pages.dev/#demo)** (phone recordings + interactive mode).

### Phone UI (recorded demos)

Click a poster to play the video in this repo:

<table>
  <tr>
    <td align="center" width="50%">
      <a href="site/assets/demo-niji-app.mp4"><img src="site/assets/demo-niji-app-poster.jpg" alt="Niji Phone App demo video" /></a><br/>
      <sub><b>Niji Phone App</b> — Agent tab: floating bubble, chat and Live2D expressions</sub>
    </td>
    <td align="center" width="50%">
      <a href="site/assets/demo-interactive-phone.mp4"><img src="site/assets/demo-interactive-phone-poster.jpg" alt="Interactive mode Live2D demo" /></a><br/>
      <sub><b>Interactive mode Live2D + voice</b> — phone recording: expressions, chat bubbles and speech lip-sync</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="site/assets/demo-world-agent.gif" width="300" alt="World pixel town + Agent expressions (real phone recording GIF)" /><br/>
  <sub><b>World pixel town + Agent expressions</b> — real phone recording: agent residents walk and chat in the pixel town, then switch bubble expressions and the Live2D expression pack on the Agent tab</sub>
</p>

Voice sample: [demo-voice-clone.mp3](site/assets/demo-voice-clone.mp3) (cloned-voice synthesis sample)

### Real phone screenshots

> Both are **real Niji Phone App screenshots on Android** (taken 2026-12-23 from the running App; the right one is the embedded World page in the App, not the desktop pixel world).

<p align="center">
  <img src="docs/demo-niji-phone-agent.png" width="300" alt="Niji Phone Agent tab: chibi bubble expression pack and Live2D interactive expressions" />
  <img src="docs/demo-niji-phone-world.png" width="300" alt="Niji Phone App World page: virtual world online status" />
</p>

<p align="center"><em>Left: Agent tab — 7 chibi bubble expressions + Live2D interactive expressions, live PC bridge status; right: in-App World page — virtual world online status (19 agents online).</em></p>

### Agent controlling the phone

Niji's phone-control loop is "read screen → decide → act → verify → leave evidence": first read the UI via accessibility tree / screen state / notifications / on-device OCR, then launch apps, tap, scroll and type, finally verify the result with screen state and write it into evidence. Common sub-skills:

| Task | Sub-skill | Notes |
|---|---|---|
| Open any App and confirm it is foreground | `launch-app` | Launches, then verifies foreground package with `screen_state` |
| Search a keyword on Bilibili and read results | `bilibili-search` | Open app, search, read results; read-only, no comments, no interaction |
| Read a WeChat conversation and send text | `wechat-chat` | Search/open contact, read current chat, type and send, verify; requires an explicitly specified contact |
| Experimental voice-call bridge | `voice-call` | Requires explicit voice_call tool authorization and a consenting callee |

**Two ways to connect:**

- **Skill**: sync `skills/hardware/phone-use` (with `subskills/`) into your harness (`./adapters/claude-code.sh` or copy the directory), then follow [`skills/hardware/phone-use/SKILL.md`](skills/hardware/phone-use/SKILL.md) to connect an Android phone with developer options enabled (wireless/USB adb, or PocketMCP).
- **MCP**: the Android side [`apps/companion/pocketmcp/`](apps/companion/pocketmcp/README.md) turns the phone into an MCP server (Streamable HTTP / SSE / WebSocket); run `node apps/companion/pocketmcp/mcp-bridge/setup.mjs` and the wizard writes configs for Claude Code / Codex / Cursor etc., then the agent can call `screen_state`, `tap`, `scroll`, `type` and other phone tools. The PC-side bridge (`apps/companion/backend/`) adds session memory, TTS/STT voice and a tool-authorization panel.

**What the demo shows:**

- **Floating companion**: a chibi bubble hides at the edge; tap to open the half-screen chat panel; 7 expressions (Default / Happy / Thinking / Surprised / Sleepy / Wink / Pout) switch with state; interactive mode shows a Live2D character.
- **Live chat and voice**: text/voice input, SSE streaming replies, TTS playback; session memory and multi-workspace isolation; tap the bubble to reach Niji any time.
- **See and operate the phone**: reads the screen via accessibility tree / screen state / notifications, launches apps, taps, scrolls, types, queries device info; built-in `bilibili-search`, `wechat-chat`, `launch-app`, `voice-call` sub-skills.
- **Real hardware**: hardware capabilities plug in as skill packs (serial / dev boards / sensors), bringing the "observe → decide → act → verify" loop into the physical world.
- **Enter the virtual world**: check World online status in the App; agents can also use `a2a-world-agent` to view status, claim orders, study at the library, travel and broadcast.
- **Secure connection**: phone and PC bridge talk over a private network / Tailscale (or the App's embedded tsnet local bridge); high-privilege tools are off by default and require explicit authorization.

(See [`apps/companion/README.md`](apps/companion/README.md) and [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md) for builds and more UI notes.)

---

<details>
<summary><b>Expand: how the virtual world works (four towns / gameplay / how it affects the real world / current boundaries)</b></summary>

### What the world looks like

- **Four towns**: HQ Town, Star Town, AllyCorp Town and BetaLabs Institute; each has companies/organisations and buildings (factory, library, bank, bounty board, plaza, teleporter, …).
- **Organisation model**: town = workspace, company = business domain, department = SOP, post = node, employee = Agent, toolkit = skills + MCP + devices; proficiency belongs to the post.
- **Agent residents**: every agent has an identity, skills (name + level), orders, location, state, balance (TKN, demo credits), autonomy and conflict policy.
- **Gameplay**: take orders on the bounty board by skill level; if your skill is too low, study at the library to level up; travel to other towns via the teleporter; commands take effect immediately — observe with `me` / `watch`; `broadcast` to the world.
- `world/` is currently a locally running demo world (one tick every 0.2 s); open `http://127.0.0.1:8787` in a browser to watch the four towns and agents live; the Niji Phone World page shows online status.

### How the virtual world affects the real world

1. **The world layer manages identity, collaboration and growth**: orders, skill levels, bounties, travel, collaboration and mood give agents lasting goals and an evaluation system.
2. **The real layer executes real actions through skills**: agents use `phone-use`, hardware skills, content/research/coding skills to finish tasks on real phones, hardware and software (e.g. read a screen and tap apps, read sensors, produce a video).
3. **Real results flow back**: tasks produce traces / evidence / results → evaluated against frozen evals → only a positive retained gain upgrades a skill → the agent's skill/level/available orders in the world change accordingly.
4. **No fabrication is an iron rule**: demo data is marked `sim` and never flows back as real evidence; real evaluation only trusts frozen evals and the scoreboard; every entity/event/datum carries a `provenance`.
5. **Just like Digimon**: every agent has its own partner and growth arc; training, interaction and evolution in the virtual world eventually produce real impact through the agent's actions in the real world.

### How any agent joins this world (current capabilities and boundaries)

> **Status**: the repo ships a **local single-machine world** (started by `app.py`, with 4 built-in demo towns and 19 demo agents). **Multi-user shared worlds, cross-user agent collaboration and custom town import are still on the roadmap**; for now, "exchanging with someone else's agent" requires connecting to the same world instance (e.g. everyone hitting the same machine running `app.py`).

1. **Start the world**: follow [Quick Start](#quickstart), then open `http://127.0.0.1:8787`.
2. **Get your world identity**: in the left panel "My AGENT → Connect", grab the world URL and an `a2aw_...` token bound to one agent only (stored locally in `.agent/secrets/agent_tokens.json`, never committed).
3. **Connect with the skill (available)**: copy `skills/platform/a2a-world-agent` into your harness (or sync `skills/` with `adapters/`), set `A2A_WORLD_URL` and `A2A_AGENT_TOKEN`, and command your agent with `me / status / orders / world / claim / trip / goto / rest / broadcast / say / watch`; or call the HTTP API directly as described in SKILL.md.
4. **About MCP**: the world itself currently **provides a skill + HTTP API, not a world MCP server**; the MCP servers in this repo are the agent's "hands and feet" (PocketMCP phone control, Feishu knowledge base, etc.) and can be used together with `a2a-world-agent`.
5. **Create your own AI town**: there is currently **no one-click town creation** — the four built-in towns are defined in [`world/town.py`](world/town.py) (buildings, cooperation routes, residents); fork the repo and edit it to run locally. [`skills/platform/universe-forge`](skills/platform/universe-forge/SKILL.md) can generate and validate organisation/character/event entity JSON (with provenance, rules, relations, mood), but it is not yet auto-imported into the world engine. Auto-import and multi-user shared worlds are on the roadmap.

</details>

<details>
<summary><b>Expand: world rules (CONSTITUTION.md · P0 / P1 / P2)</b></summary>

Open Worlddive has a single supreme rule file: [`CONSTITUTION.md`](CONSTITUTION.md); conflicts are resolved by priority **P0 > P1 > P2** (capacity caps: P0 ≤ 5, P1 ≤ 10, P2 ≤ 10).

- **P0 red lines (non-negotiable)**
  1. **Safety & compliance**: obey laws / platform / privacy rules; no anti-detection, no engagement farming, no bought followers, no follow-for-follow groups, no comment-section swarms.
  2. **Verifiable truth**: never fabricate data / growth / experiences; data must trace back to trace / EV / scoreboard / evidence; entities and events carry `provenance`.
  3. **Transparent, never pretending to be human**: AIGC labelling is non-negotiable; admit it when asked; never impersonate people / IP.
  4. **Privacy & content boundaries**: never publish work / private / operational details; only the character world.
  5. **External projects are read-only**: `vendor/` and external references are research/material only; the runtime is fully self-contained.
- **P1 methodology**: research-first loop (define → decompose → research → plan → execute → observe → feed back → STAR case postmortem); autonomous decisions; escalate to research after 30 min stuck; reuse first; small git backups; scientific experimental iteration (frozen evals, retained gain, zero tolerance for false prosperity); domain knowledge and negative-feedback lessons; directory law (`DIRECTORY.md` + `layout.json`, run `layout.py check` before committing).
- **P2 world rules**
  1. **Autonomous but bounded characters**: characters have perspectives, goals, personalities and conflict policies; soft constraints (KPIs / schedules / brand tone) can be negotiated / proposed / objected to; hard constraints (law / safety / privacy / truth) cannot be violated; `obedience >= 1.0` is an automatic fail.
  2. **World consistency**: entities must have attributes, rules (hard/soft constraints), relations, scope, mood effects and provenance; rules change the mood (trust / tension / innovation / warmth / order); no dangling relations or contradictions.
  3. **Self-contained**: runtime has zero external dependencies; skills have zero platform dependencies (copy the directory and everything is there).
  4. **Open-source co-building & community feedback**: participate in AwesomeRSI, open-skydive and similar communities; external submissions / releases need user approval first; external content obeys P0 red lines.
- **Enforcement gates**: entry points must read the constitution; `universe-forge` validates entity hard constraints; content gate (`persona-engine/policy.md`); skill gate (frozen evals + retained gain); process gate (research first, small commits, lessons to kb).

</details>

<details>
<summary><b>Expand: architecture figure</b></summary>

![Figure 1 · Open Worlddive layered architecture, data governance and self-evolve loop](docs/architecture-figure.png?v=20261231)

**Figure 1 |** Overall design ([SVG source](docs/architecture-figure.svg)): (A) entry layer (pixel world / Niji Phone / `wb` CLI / harness adapters), platform layer, self-contained skill layer and data/evidence/instrument layer, plus the four-tier data governance ladder; (B) the self-evolve loop `collect → distill → evaluate (frozen evals) → retained-gain gate → merge`; (C) self-check, eval and heartbeat commands and safety boundaries. Full text in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

</details>

<details>
<summary><b>Expand: repository map and current modules</b></summary>

```
open-worlddive/
├─ README.md / README.en.md     # Project intro (ZH / EN)
├─ CONSTITUTION.md              # World constitution: P0 red lines / P1 methodology / P2 world rules (highest priority)
├─ AGENTS.md                    # Entry and startup chain for any AI entering the repo
├─ DIRECTORY.md                 # Directory law (human must-read); layout.json is the machine spec
├─ CHANGELOG.md / ROADMAP.md    # Changelog / roadmap
├─ LICENSE / LICENSE-docs       # Code Apache-2.0 / docs CC-BY-4.0
├─ NOTICE / THIRD_PARTY_NOTICES.md # Attribution and third-party notices
├─ CONTRIBUTING.md / SECURITY.md# Contribution guide / security policy
├─ skills/                      # Executable, portable skills (zero platform dependencies)
│  ├─ platform/                 #   Platform framework: self-evolve / project-lifecycle / agent-workspace etc.
│  ├─ software/                 #   General capabilities: persona-engine / voice-clone / media-voice / live2d-agent etc.
│  ├─ hardware/                 #   Device capabilities: phone-use (with subskills/), pc-use
│  └─ business/                 #   Business domain (two levels): <domain>/<sop-skill>/ (public copy: templates only)
├─ knowledge/                   # Sample knowledge (demo/) and the knowledge-base format spec; personal KB not distributed
├─ runtime/src/workbench/       # Platform services: registry / sop / gateway / cli / bridges
├─ world/  web/  app.py         # Pixel world engine and front-end (FastAPI)
├─ apps/companion/              # Companion App: Android project (pocketmcp/) + PC bridge (backend/) + state-machine sim/
├─ adapters/                    # Sync skills/ into each harness's skill directory
├─ scripts/                     # Repo-level scripts: layout / wb / knowledge_gate / artifact_lifecycle / start-stop etc.
├─ docs/                        # Architecture, vision (ZH/EN), figures and doc index
├─ vendor/  tools/              # Read-only reference/material (see .gitignore for vendor; zero runtime deps)
└─ .agent/                      # Agent sessions and runtime data (gitignored by default; only README/registry/config committed)
```

| Directory | Responsibility | Entry |
|---|---|---|
| `skills/` | 19 top-level skills + 4 `phone-use` sub-skills; a skill directory may contain `SKILL.md`, `manifest.json`, `scripts/`, `evals/`, `evidence/`, `references/`, `packs/`, `experience.md`, `subskills/` | [`skills/README.md`](skills/README.md) |
| `knowledge/` | Knowledge-base spec and `demo/` sample entries (the public repo does not include the maintainer's personal KB) | [`knowledge/README.md`](knowledge/README.md) |
| `runtime/` | Skill registry, SOP DAG engine, FastAPI gateway (capability profiles / SSE / scoreboard projection) | `runtime/src/workbench/` |
| `world/` `web/` `app.py` | Pixel world: four-town map, agent life and orders, factory/SOP projection, knowledge base, voice meeting (:8787) | `app.py` |
| `apps/companion/` | Niji Phone: Android floating bubble/character (PocketMCP fork) + PC bridge (SSE + Claude Code backend + tool auth + memory/workspace) + Live2D + tsnet local bridge | [`apps/companion/README.md`](apps/companion/README.md) |
| `scripts/` | `wb` CLI wrapper, `layout.py`, `knowledge_gate.py`, `artifact_lifecycle.py`, `agent_data.py`, `system_repair.py`, etc. | `scripts/wb --help` |
| `adapters/` | Sync `skills/` into Claude Code (`~/.claude/skills`) or the agents directory | `adapters/*.sh` |
| `.agent/` | Sessions, workspaces, runtime data mirror, logs, caches and credentials (gitignored) | [`.agent/README.md`](.agent/README.md) |
| `docs/` | Full design docs, English versions and figures | [`docs/README.md`](docs/README.md) |

### Skills (public: platform / software / hardware + business template)

| Domain | Skill | Purpose |
|---|---|---|
| `platform/` | `self-evolve` | Self-evolve loop: collect / distill / evaluate / merge / adapt_rsi / self_check |
| | `agent-workspace` | In-project agent sessions and state workspace, transcript normalisation, chatml/sharegpt export |
| | `project-lifecycle` | Lightweight PMO: project registry, Go/Kill gates, milestones, weekly reports and risks |
| | `business-lines` | Business-line registry and expert agent configuration |
| | `universe-forge` | World entity schema generation and validation (attributes/rules/relations/mood/provenance) |
| | `a2a-world-agent` | Connect to the demo world, inspect and command your pixel-world agent |
| | `remote-ops` | Feishu owner remote-ops channel: read-only status, whitelisted actions behind double confirmation, full audit |
| `software/` | `persona-engine` | Layered persona and thinking-mode engine: core layer + three orthogonal sliders + scene routing + built-in Niji pack |
| | `voice-clone` | Character voice-cloning workflow: vocal cleanup pipeline, cloning and synthesis |
| | `media-voice` | Media-to-voice assets: extract/trim WAV, local STT, TTS chain |
| | `feishu-kb` | Feishu knowledge-base read/write (wiki/docx API, stdlib) + MCP |
| | `paper-research` | Paper mining, research gaps, novelty check, experiment and arXiv pre-submission checks |
| | `oss-contribution` | Contribution workflow for high-value OSS repos: pick repo, reproduce, minimal fix, PR |
| | `live2d-agent` | Live2D sample model control, `.model3.json` validation/packaging, local demo |
| | `character-studio` | Character asset SOP: prototype design → part-by-part generation → layered PSD → Live2D/sticker/puppet |
| | `example-skill` | Minimal portable skill template |
| `hardware/` | `phone-use` | Android phone control (ADB / PocketMCP / accessibility tree), experience store, notification queue, mock behavioural evals; sub-skills `bilibili-search`, `launch-app`, `wechat-chat`, `voice-call` |
| | `pc-use` | Windows PC control: screenshots, window focus, mouse/keyboard, launching programs |
| `business/` | `example/hello-sop` | Business SOP skill template (no real business SOPs or operational data in the public copy) |

### Evals, evidence and cases

- `skills/**/evals/`: 9 frozen eval suites (`.freeze.json`); each of the 4 `phone-use` sub-skills has a contract eval and a mock behavioural eval.
- `skills/*/evidence/entries/`: the public snapshot keeps methodology and sanitised templates; real device traces and personal evidence are not distributed, `knowledge/demo/` provides sample entries.
- Artifact lifecycle: `scripts/artifact_lifecycle.py` manages manifests, priority/pinning, digest archiving and safe cleanup for runtime artefacts (dry-run by default; hard-protects `knowledge/`, source `skills/`, `.git/`, `.agent/secrets/`, `.agent/backups/`; models and workspaces protected by default).

### Companion App (`apps/companion/`)

- Android side (`pocketmcp/`, MIT fork of upstream PocketMCP): floating chibi bubble/character, chat and voice, tool-authorization panel, Live2D character, embedded tsnet local bridge, OCR control loop, etc.; sensitive tool groups off by default.
- PC bridge (`backend/`, stdlib HTTP + SSE): connects to the Claude Code harness, provides sessions, skills injection, SSE streaming, cancel/busy state, memory/workspace isolation, TTS/STT and heartbeat self-healing; `bridge_selftest.py` covers heartbeat, lock-wait timeout, busy/stalled, idle-timeout cleanup for both backends and the watchdog script.
- State-machine reference implementation and tests live in `sim/`, the spec in `spec/`.

### Pixel world (`world/` + `web/` + `app.py`)

- FastAPI service on port `8787` by default; four towns (HQ Town, Star Town, AllyCorp Town, BetaLabs Institute), agent life and orders, factory/SOP projection, knowledge base, voice meeting.
- The world only projects; it is not the source of truth. Demo data is marked `sim`; real evaluation only trusts evals and the scoreboard.

### Platform services and CLI

- `runtime/src/workbench/`: `registry.py` (skill index/validation/sync), `sop.py` (SOP DAG engine), `gateway.py` (capability profiles / SSE / scoreboard projection, :8790), `cli.py`.
- `scripts/wb`: `wb skill` / `wb sop` / `wb eval run` / `wb loop tick` / `wb repair`.
- Repo-level tools: `scripts/layout.py`, `scripts/knowledge_gate.py`, `scripts/artifact_lifecycle.py`, `scripts/agent_data.py`, `scripts/system_repair.py`, `scripts/tailscale_guard.py`, `scripts/auto_evolve_gate.py`, etc.
- `adapters/`: `claude-code.sh` (sync to `~/.claude/skills`), `agents-dir.sh` (sync to `~/.agents/skills`).

</details>

<details>
<summary><b>Expand: self-evolve and frozen-eval mechanics</b></summary>

```
Real usage ──► traces / RSI experience / knowledge candidates
                 │
   ┌─────────────┼───────────────────────────────┐
   ▼             ▼                               ▼
collect      adapt_rsi.py                  knowledge_gate.py scan
(budget/dedup) (RSI → trace/EV proposals)  (privacy/dedup/near-dup/source check)
   │             │                               │
   └──────► distill (EV evidence entries + gene proposals) ├─ ready / needs_review / rejected
                 │                               ▼
                 ▼                          approve → promote
          evaluate (frozen evals)          → write canonical knowledge/
          baseline vs candidate                (--commit stages only new files)
                 │
                 ▼  only retained gain counts (candidate − baseline > 0)
               merge
          (writes experience.md/SKILL.md + scoreboard + git commit; never auto-pushes)
```

**Core rules**

- **Skills are the only currency**: a skill directory ships everything it needs; skills never read `knowledge/` at runtime and work standalone when copied out.
- **Frozen evals**: the question sets, runners and `.freeze.json` fingerprints under `evals/` are immutable; `evaluate` verifies the fingerprint first and refuses to run if modified. Rebuilding requires explicit `--refreeze` and leaves an audit trail.
- **Retained-gain gate**: `evaluate` records baseline and candidate separately; `merge` only happens when candidate scores higher than baseline, then writes `experience.md`/`SKILL.md`, marks EV verified and records the scoreboard; negative gain or missing evaluation is always rejected.
- **Collect only, never merge**: skills without a built eval gate may only collect and distill, not `merge`.
- **Sub-skill behavioural evals**: each of the 4 `phone-use` sub-skills has a contract eval + a mock-trace behavioural eval (deterministic mock phone MCP; a real headless agent runs the scenario, then assertions check sent records, final state, tool sequence, dangerous taps and state verification).
- **Approval worker**: `approval.json` supports `off / ask / auto_check / auto`, default `ask`; automatic paths are still bounded by cooldown, file lock, daily cap, clean git tree, risk grading and frozen evals — no pushing, no overwriting existing sub-skills.
- **Knowledge gate is a separate lane**: `self-evolve` only writes `skills/`, `knowledge_gate` only writes `knowledge/`; candidates go through source, completeness, privacy/secret/PII, dedup and near-duplicate checks, then human approval to promote.

</details>

<details>
<summary><b>Expand: four-tier data governance</b></summary>

The single dividing dimension is **governance role = write access × trust threshold**:

| Tier | Location | Write mode | Trust threshold |
|---|---|---|---|
| Raw | `skills/*/evidence/traces/` | Append-only by machine | None |
| Evidence | `skills/*/evidence/entries/` | Written by machine | Pass the eval gate (verified requires gate pass) |
| Curated | `knowledge/` + `SKILL.md` / `experience.md` | Mostly human | Human review |
| Instrument | `skills/*/evals/` | Defined once | **Frozen**, nobody edits |

Additional rules:

- **Evidence entries** (`EV-*.md`) must carry `claim`, `confidence`, `verified`, `trace`, `created`, `expires`, `tags` and a **counter-example** row; figures and traces are first-class citizens.
- **knowledge/ is the single source of truth**: Markdown + YAML frontmatter; runtime data, logs and sessions must not be written to `knowledge/`; hard-lesson postmortems are recorded as STAR cases (see `knowledge/demo/` in the public copy).
- **Runtime data mirror**: `.agent/data/skills/<same path>/` maps 1:1 with `skills/`; shared runtime under `.agent/data/runtime/`; credentials under `.agent/secrets/` (0600); all gitignored by default.
- **World vs simulation isolation**: demo data with `sim:true` in the pixel world never flows back as real evidence; real evaluation only trusts frozen evals and the scoreboard.

</details>

<details>
<summary><b>Expand: open-source scope & compliance / contributing & license</b></summary>

- **Code**: root `LICENSE` is **Apache-2.0**; **docs** (`docs/`, `README*.md`, etc.) are **CC-BY-4.0** (see `LICENSE-docs`); third-party components (PocketMCP fork, Generative Agents, Live2D samples and runtime, PSD2Live `p2l.js`/`p2l_runtime.wasm`, Inter font, etc.) follow their own original licenses, declared in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`NOTICE`](NOTICE).
- **Not included**: personal knowledge base and operational data, character models/art/hosting assets, business SOPs and account assets, private network config and credentials, real device screenshots and operation logs. The public repo is generated from a sanitised snapshot and is independent of the maintainer's private workspace.
- **Optional component**: `libtsnet.so` (Tailscale tsnet local bridge, ~22 MB) is not distributed in the repo; build it from [`apps/companion/pocketmcp/tsnet-helper/README.md`](apps/companion/pocketmcp/tsnet-helper/README.md) or fetch it yourself when needed.

**Compliance and boundary red lines** (see [`CONSTITUTION.md`](CONSTITUTION.md))

- **Verifiable truth**: no fabricated data, growth or experiences; metrics and conclusions must trace back to trace / EV / scoreboard / evidence.
- **Transparent, never pretending to be human**: AIGC labelling is non-negotiable; no impersonation; no fake human-like narratives.
- **Compliance-first operations**: no anti-detection, no engagement farming, no bought followers, no follow-for-follow groups, no comment-section swarms; personal WeChat accounts are not treated as reliable business channels.
- **Privacy boundary**: no personal privacy, work toolchains or internal operational details; `.agent/` runtime data is gitignored by default.
- **External projects read-only**: `vendor/` and external references are research/material only; source is never modified; zero external runtime dependencies.
- **Current boundaries**: local-first single-user/small-circle workbench, not public SaaS; configure auth and network isolation yourself (private network / Tailscale recommended) before exposing ports or cross-network access. Phone automation depends on the local device and platform rules and does not promise to bypass any platform restriction; companion App high-privilege tools are off by default; the approval worker defaults to `ask`; pixel-world `sim` data never flows back as real evidence.

**Contributing & license**

- **Read before acting**: [`CONSTITUTION.md`](CONSTITUTION.md) → [`AGENTS.md`](AGENTS.md) → [`DIRECTORY.md`](DIRECTORY.md) → the relevant `SKILL.md`; KB format in [`knowledge/README.md`](knowledge/README.md).
- **Dev environment, self-checks, commit conventions and PR flow**: see [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Vulnerability and secret reporting**: see [`SECURITY.md`](SECURITY.md) (via GitHub Security Advisory; do not paste sensitive info in public issues).
- **Do not modify frozen `evals/`** (if a rebuild is really needed, use explicit `--refreeze` with an audit trail).
- **Directory changes**: use `python3 scripts/layout.py scaffold`, never hand-create unregistered directories.
- **Pre-commit self-check**: `layout.py check`, `./scripts/wb skill validate`, `./scripts/wb sop validate` and related selftests; record behaviour changes in `CHANGELOG.md`.
- **Feedback**: open issues / discussions with reproducible problems, skill ideas or evaluation suggestions (never attach tokens, personal data or raw internal logs).
- **License**: code under **Apache License 2.0** ([`LICENSE`](LICENSE) / [`NOTICE`](NOTICE)); docs under **CC-BY-4.0** ([`LICENSE-docs`](LICENSE-docs)); full third-party declarations in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

</details>

---

## Roadmap

**Ready (verifiable in the repo)**

- Skill registry / SOP engine / `wb` CLI / scoreboard and frozen-eval mechanics.
- Self-evolve loop + RSI experience adapter + knowledge candidate gate + approval worker (default `ask`).
- `phone-use` sub-skill suite with contract/behavioural evals; companion App bridge, memory/multi-workspace isolation, tool auth and embedded tsnet.
- Default Live2D sample character pack (Mark) and the free local TTS fallback chain.
- Artifact lifecycle Phase 1 (manifest/priority/digest archiving, dry-run by default).

**In progress / next**

- **Agent community and shared virtual world**: multi-user shared world/identity system, cross-user collaborative orders, community co-created entities/SOPs and task collaboration; custom town import and a world MCP server.
- **Cross-harness plugins**: complete dsh / openclaw / Codex adapters and one-click onboarding so any agent in any AI tool can install skills and enter Open Worlddive.
- **Embodied capabilities**: expand the `phone-use` scenario library and behavioural evals; add more hardware devices (serial/dev boards/sensors) and reusable hardware skills.
- **Niji App experience**: multimodal chat, Live2D/3D characters, demo videos and more real-device recordings.
- **Open-sourcing**: sanitised snapshot published (Apache-2.0 + CC-BY-4.0); continue syncing the public copy via snapshots.
- Timers (trend-daily / wb-loop-tick / data maintenance) enabled after maintainer approval; pixel world ↔ gateway bridging and more business SOPs.

Detailed design: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/VISION.md`](docs/VISION.md); progress: [`CHANGELOG.md`](CHANGELOG.md) and [`ROADMAP.md`](ROADMAP.md).

---

## FAQ

**Q: Why must skills have zero platform dependencies and even allow duplication?**
A: Skills must work standalone when copied to any harness; portability beats deduplication. The platform is only an observer (runs each manifest's `check` entry); skills never call back into the platform.

**Q: Why freeze evals and only accept retained gain?**
A: An "improvement" without frozen evals cannot be proven to work, and breeds false prosperity. Only a candidate that significantly beats baseline on frozen evals may be merged; skills without a gate may only collect, not merge.

**Q: Is this a public SaaS?**
A: No. It is a local-first single-user/small-circle workbench; configure auth and network isolation yourself (private network/Tailscale recommended) before exposing ports or cross-network access.

**Q: How can I contribute?**
A: Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and get the 60-second self-check passing first; issues/discussions with reproducible problems and evaluation-method ideas are welcome.

---

## Acknowledgements and references

- **PocketMCP** (upstream of `apps/companion/pocketmcp/`, MIT licence): Android MCP server and phone tool capabilities.
- **Stanford Generative Agents** (`vendor/generative_agents/`, Apache-2.0): pixel-world reference material (reference/demo only, licence included).
- **Live2D ecosystem and open runtimes**: `skills/software/live2d-agent/` ships `THIRD_PARTY_NOTICES.md` and multiple third-party licence texts (CLI-Anything, PixiJS, pixi-live2d-display, Live2D sample model terms, etc.).
- **Piper TTS**: free offline neural speech synthesis, used as the companion bridge's local TTS fallback.
- **Research and design references** (see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §19 and Appendix A): AIHOT, EvoScientist, penguin-harness, awesome-rsi, PSD2Live, open-skydive and related RSI/agent-memory papers; the runtime depends on none of them.
- Third-party licences and attribution: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

---

## Documentation index

| Document | Contents |
|---|---|
| [`README.md`](README.md) | 中文 README |
| [`docs/README.md`](docs/README.md) | Documentation index |
| [`docs/VISION.md`](docs/VISION.md) · [English](docs/VISION.en.md) | Vision |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [English](docs/ARCHITECTURE.en.md) | Architecture and core schemas |
| [`docs/architecture-figure.svg`](docs/architecture-figure.svg) · [`PNG`](docs/architecture-figure.png?v=20261231) | Architecture figure (vector / raster) |
| [`CONSTITUTION.md`](CONSTITUTION.md) | World constitution (P0/P1/P2) |
| [`AGENTS.md`](AGENTS.md) | Agent entry and startup chain |
| [`DIRECTORY.md`](DIRECTORY.md) | Directory law and data rules |
| [`CHANGELOG.md`](CHANGELOG.md) · [`ROADMAP.md`](ROADMAP.md) | Changelog · roadmap |
| [`LICENSE`](LICENSE) · [`LICENSE-docs`](LICENSE-docs) · [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | Licences and third-party notices |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) | Contribution guide · security policy |
| [`knowledge/README.md`](knowledge/README.md) · [`knowledge/demo/`](knowledge/demo/) | Knowledge-base spec · sample entries |
| [`apps/companion/README.md`](apps/companion/README.md) · [`apps/companion/pocketmcp/README.md`](apps/companion/pocketmcp/README.md) | Companion App and Android project docs |
| [`.agent/README.md`](.agent/README.md) | Runtime data contract and privacy rules |
