# Open Worlddive: Self-Evolving Agent Workbench — Design and Architecture

> Language: [中文](ARCHITECTURE.md) · **English**

Version v0.6 (draft) · 2026-12-06 · Authors: wwk and Claude Code (joint research and write-up)

> v0.6 changes: three data-model sections added — ⑨ Organizational model (town = workspace, company = business domain, department = SOP, station = node, employee = agent, toolbelt = skill + MCP + device; proficiency belongs to the station); ⑩ Core data schemas (full fields for evidence/gene/rubric/quiz/SOP/trace/manifest/scoreboard); ⑪ Business domains and categories (three-axis separation, admission system, controlled vocabulary + distillation). `manifest.json` gains an `mcp` dependency field.

## 1. Goals and one-line positioning

A cross-harness (Claude Code / dsh / openclaw / Codex / …) plug-and-play collection of standard skills + a knowledge base + a data loop, so agents get stronger the more they are used. **The Open Worlddive pixel world is its face** (visual management plane + multi-agent collaboration interface).

**In one sentence: runtime manages "getting stronger", the world manages "seeing and collaborating", and skills (`SKILL.md`) are the universal currency running through everything.**

## 2. Highest design principle: zero platform dependency for skills

**Any skill can be copied to any agent and work standalone; it has no required dependency on this platform framework.**

- Hardware skills ship their own connection code; evolution memory (experience, badcases, traces, evals) all lives inside the skill directory.
- `self-evolve` only needs git + python3 standard library + a harness that can run scripts.
- What is decoupled is the platform; what is carried is the specification (standard skill-package format). Duplication between skills is allowed: portability > deduplication.
- The platform is only an **observer** of skills (it executes the manifest's `check` entry); skills never call back into the platform.

Three portable units: a single skill directory (skill + all memory + evals) | `self-evolve` (the evolution capability) | `knowledge/` (cross-skill shared knowledge).

## 3. Data governance dimension (the only dividing dimension)

**Layered by governance role = write right × trust gate** (industry analogues: medallion layers, MLOps held-out sets, ISO quality systems, agent memory systems):

| Governance role | Location | Write right | Trust gate | Industry analogue |
|---|---|---|---|---|
| Raw layer | `skills/*/evidence/traces/` | Machine append-only | None | bronze/raw |
| Evidence layer | `skills/*/evidence/entries/` | Machine-written | Eval gate | Mem0/EvoScientist memory |
| Curated layer | `knowledge/{kb,rubrics,sops,taxonomy,domains}` + `SKILL.md` | Human primarily | Human review | gold/curated, wiki, ISO quality standards |
| Instrument layer | `skills/*/evals/` | Defined once | **Frozen** | held-out test, benchmark |

One-sentence governance rule: **humans write the textbook and the standards; machines use the textbook to do the work and write evidence into the error notebook (only allowed to write after passing the evals); the evals are frozen and nobody may change them.**

## 4. Existing assets and where they fit

| Asset | Current state | Role | Integration |
|---|---|---|---|
| **runtime** (`runtime/src/workbench/`) | Skill registry / SOP DAG / gateway / CLI | Runtime core (the body itself) | The body |
| **World layer** (`world/` `web/` `app.py`) | FastAPI+Canvas; four towns, factory = five-station DAG, workshop/library/bank/bounty board, voice | **World layer**: visualization + collaboration interface; projects only, stores no state | Depends only on gateway HTTP API |
| **Niji Phone** (`apps/companion/`) | Android overlay bubble/character + PC bridge + hardware skills | Embodied companion app | `phone-use` and related skills |
| **computer use** (built into the harness) | Ready-made | Do not self-build or wrap | Declared in manifest |
| **remotion** (open source) | React programmatic video engine | Execution engine for media skills | Optional skill-script dependency |
| **AIHOT** (KKKKhazix/AIHOT) | Collect → two independent scorings → clustering → newsletter; SelectBench | **Reference skeleton for the trend-research loop** | Swap sources and standards |
| **EvoScientist** | Linked knowledge graph + autoskills + Evolution Manager | Reference form for the evidence layer (graph-evidence memory); precedent for a loop as a skill | Form reference |

## 5. Device view: device factory

**Old phones / Raspberry Pis are tool factories for connecting to and affecting the real world.** Once an agent installs a hardware skill (which ships its own connection code), it receives tools to observe and act; observation data flows back into the skill's `evidence/` (including figure evidence). The world's "device factory" shows available tools = the platform executes the manifest `check` entry (observer). Checkout registration, return, and TKN settlement; the Raspberry Pi only serves as a tool endpoint (SSH gateway) and does not run the runtime.

## 6. Overall architecture

```
┌───────────────────────────── Product entry layer ─────────────────────────────┐
│  Pixel world (browser/phone · Tailscale)   Harness skills        wb CLI        │
│  See/click/approve/collaborate (face)      Agent does the work   Ops entry     │
└──────────┬─────────────────────────────────┬──────────────────────┬────────────┘
           │ REST+SSE projection/commands     │ SKILL.md             │
┌──────────▼─────────────────────────────────▼──────────────────────▼────────────┐
│            runtime service platform (Python/FastAPI, only three parts)         │
│   registry (skill index/sync/check probe)  SOP engine (DAG scheduling+events)  │
│   gateway (capability profile/SSE event stream — the world's only data outlet)│
└──────┬──────────────────────────────┬─────────────────────────────┬──────────┘
       │ adapters                     │ bridges                     │
┌──────▼──────────┐   ┌───────────────▼──────────────┐   ┌──────────▼───────────┐
│ Claude Code     │   │ TCS (authoritative · RO→RW)  │   │ Skills ship their own│
│ dsh / openclaw  │   │ Feishu (message channel)     │   │ connection code      │
│ Codex           │   │ AIHOT (source-pipeline ref)  │   │  phone (adb)         │
│                 │   │                              │   │  Raspberry Pi (SSH)  │
└─────────────────┘   └──────────────────────────────┘   └──────────────────────┘
Data: skills package self-contained memory (experience/evidence/evals) · knowledge/ cross-skill shared · data/scoreboard
```

## 7. Directory architecture (monorepo)

```
agent-workbench/
├─ ARCHITECTURE.md  VISION.md  README.md
├─ runtime/                        # Only the service platform (Python/FastAPI)
│  └─ src/workbench/
│     ├─ registry.py               #   Skill index + manifest validation + adapters sync + check probe
│     ├─ sop.py                    #   SOP DAG engine (reads knowledge/sops/*.json)
│     ├─ gateway.py                #   FastAPI: capability profile / SOP execution / SSE (world's only outlet)
│     └─ bridges/                  #   tcs.py · feishu.py · aihot.py
├─ skills/                         # All self-contained, zero platform dependency (see §8)
│  ├─ hardware/                    #   phone-use (with adb) · raspberrypi-use (with SSH)
│  ├─ software/                    #   self-evolve · trend-research · team-collab
│  │                               #   · comms-feishu · video-editing
│  └─ business/                    #   content-marketing · film-editing · account-marketing · finance
├─ knowledge/                      # Cross-skill shared knowledge base (curated layer, human-first)
│  ├─ kb/                          #   Textbook: common facts and methods
│  ├─ rubrics/                     #   Shared evaluation standards (knowledge)
│  ├─ sops/                        #   Business SOPs = DAG spec (JSON)
│  ├─ domains.yaml                 #   Business domain registry (§11)
│  └─ taxonomy/vocab.yaml          #   Controlled vocabulary (§11)
├─ adapters/                       #   claude-code/ · agents-dir/ · dsh/ · codex/
├─ apps/
│  └─ world/                       #   Open Worlddive (git submodule)
├─ data/                           #   scoreboard.sqlite · ledger.sqlite · tokens (0600)
└─ docs/
```

## 8. Skill package format (standard `SKILL.md`, backward-compatible extensions)

```
skills/<group>/<name>/
├─ SKILL.md          # Methodology body (evolution product, versioned; includes a "research before acting" discipline section)
├─ experience.md     # List of verified genes ("what it has learned")
├─ references/       # Distilled templates/cases
├─ scripts/          # Executable scripts; hardware skills' connection code lives here
├─ manifest.json     # Dependency declaration (tools/mcp/devices/env) + check entry (optional)
├─ evals/            # Frozen evals: train.jsonl + test.jsonl + judge.py
└─ evidence/         # Raw evolution records
   ├─ entries/       #   Evidence entries (success experience + badcases, with figure evidence/trace/confidence)
   └─ traces/        #   Usage records jsonl (append-only)
```

## 9. Organizational model: a town is a workspace (world ↔ reality mapping)

Two layers: **static org structure + dynamic work**. Stations (positions) are fixed; agents are interchangeable:

| World entity | Data entity | Notes |
|---|---|---|
| Town | workspace | User space: members, permissions, ledger |
| Company | business domain | Owns: SOPs, rubrics, metrics, ledger accounts |
| Department | SOP workflow | One business line (DAG spec) |
| Station/workstation | SOP node (`station`) | Capability requirements: skill + action + toolbelt + acceptance |
| Employee | Agent on duty (`assignment/node_run`) | `agent_identity` = harness + token + capability profile |
| Tools and manuals | Skill package + MCP plugin + software/hardware devices | Manual = `SKILL.md`; tools = scripts/MCP/devices |
| Order/bounty | job / bounty | Bounty = publicly recruited job; skill threshold = job qualification |
| Library | `knowledge/kb+sops` | — |
| Archive | evidence (including figure evidence) | — |
| Research institute | scoreboard + rubrics | Score curves |
| Device factory | Hardware skills + check status | — |

**Proficiency belongs to the station, not the employee**: evolution memory is written into the skill package, so a new agent taking over a station inherits all its experience (a new hire becomes a veteran instantly); employee churn does not lose organizational memory. Skill-level thresholds = station qualifications; covering another town = outsourcing.

**Authority separation**: each world entity either carries a real runtime ID (projection) or is marked `sim:true` (pure demo such as resident wandering or thought bubbles) — sim data never flows back as real ("zero tolerance for fake progress" enforced in the schema).

## 10. Core data schemas

Four deliberate field-design points: **enum-first** (the loop routes by field) · **compact claim separated from body narrative** (machines read frontmatter, humans read body) · **mandatory counterexample field** (anti-sycophancy built into the schema) · **ID prefixes by domain** (`EV/G/T/RUB/SOP`).

### 10.1 Evidence entry `evidence/entries/EV-*.md` (the atom of the loop)

```markdown
---
id: EV-20261206-143012-face-cover
skill: video-editing
domain: content-marketing            # Required enum (business domain)
platform: douyin                      # Optional controlled enum
stage: 制作                           # Optional controlled enum (production)
kind: success | badcase | guardrail-candidate | observation
claim: 封面用人脸+大字，完播率更高       # One-sentence conclusion (gene candidate)
confidence: 0.6
verified: false                       # Set true after passing the test gate
trace: traces/2026-12-06-143012.jsonl # Required provenance
figures: [figs/001-cover-compare.png] # Figure evidence body (first-class citizen)
created: 2026-12-06T14:30:12+08:00
expires: 2027-03-06                   # Basis for the Pruner, default 90 days
tags: [封面]                          # Free topic tags (governed by distillation)
---
Phenomenon → data → conclusion (with applicability boundary) →
Counterexample: no counterexample observed; landscape scenarios untested   # ★ Mandatory; write "not observed" if none
```

### 10.2 gene (entry in `experience.md`)

```markdown
- id: G-003
  if: 任务含"封面"且 platform ∈ [douyin, xhs]
  then: 使用人脸+大字模板（references/cover-face.md）
  because: EV-20261206-143012-face-cover     # Provenance required; a gene without provenance does not exist
  added_in: v2
```

### 10.3 rubric (`knowledge/rubrics/*.md`, evaluation standard = knowledge)

```yaml
id: RUB-video-editing-completion
skill: video-editing
metric: completion_rate
target: "≥ baseline + 5%"           # Merge gate threshold
judge: scripts/judge.py#completion  # Executable judge reference
```

### 10.4 Quiz item (one line in `skills/*/evals/test.jsonl`, instrument layer)

```json
{"id":"T-001","input":{"brief":"45s 抖音竖屏","assets":["a.mp4"]},
 "expect":{"min_completion_rate":0.6,"must_contain":["hook<3s"]},"timeout_s":300}
```

### 10.5 SOP spec (`knowledge/sops/*.json`, including station toolbelts)

```json
{"id":"SOP-content-marketing-weekly","domain":"content-marketing","name":"周更视频产线",
 "schedule":"mon 09:00","budget_tkn":50,
 "nodes":[
   {"id":"n1","station":{"skill":"trend-research","action":"collect_week",
     "toolbelt":{"mcp":["feishu-mcp"],"tools":[],"devices":[]}},
    "acceptance":"产出 ≥20 条候选"},
   {"id":"n2","station":{"skill":"video-editing","action":"edit",
     "toolbelt":{"mcp":[],"tools":["remotion"],"devices":[]}},
    "deps":["n1"],"acceptance":"过 RUB-ctr 判分"}]}
```

### 10.6 Remaining small models

- trace line: `{ts, skill, action, harness, run_id, sop_run?, outcome: done|fail, tokens, summary, artifacts[]}`
- `manifest.json`: `{name, version, requires:{tools, mcp, devices, env}, check:{cmd,timeout}, provides[], domains[]}`
- `scoreboard.sqlite`: `skill_version(skill, version, commit, test_score, cost, eval_run, created)` + `eval_run(id, skill, started, passed)`
- `ledger.sqlite` (TKN ledger, append-only): `{ts, from, to, amount, reason, ref_id}`

## 11. Business domains and categories (three-axis separation, preventing category explosion)

| Axis | What it is | Count | Governance |
|---|---|---|---|
| Capability domain | Natural attribute of a skill (`hardware/software/business` directories) | Fixed at 3 | Directory structure |
| Business domain | Business context (= world building): owns SOPs/rubrics/metrics/ledger | Cap ≤ 9, start with 4 | Admission + retirement system |
| Category | Knowledge retrieval dimension | No tree, build a "facet" | Controlled vocabulary + distillation |

**Four admissions for a business domain**: ≥ 2 concrete SOP plans + 1 rubric + dedicated metrics + a non-overlap statement against existing domains. Retirement: 90 days without an `sop_run` → dormant (building turns gray). Skills and domains are **many-to-many** (`manifest.domains`), not copied.

**Categories = 3 fixed facets + 1 free tag**: `domain` (references `domains.yaml`), `platform` (≤ 20 controlled values), `stage` (5 fixed workflow stages: collection/production/distribution/operations/retrospective), `tags` (free topics). Combined filtering replaces tree lookup.

**Four mechanisms against runaway growth**: ① new domain/facet = explicit config change (human review); ② caps (domains ≤ 9, facets ≤ 20, active tags ≤ 50); ③ distillation (Pruner merges cold tags into an alias table); ④ world visualization (number of domains = number of buildings; category scale = visible city planning).

## 12. Evolution mechanism: two-stage memory + self-evolve loop

### 12.1 Two-stage memory

| | Stage 1: immediate draft | Stage 2: gated evolution |
|---|---|---|
| Trigger | Immediately after every task | Periodically by `self-evolve` (`wb loop tick`) |
| What it does | trace → append draft entry (unverified + confidence) | Review drafts → distill genes → **evals/test verification: with vs without gene; keep only if the score is higher** |
| Where it writes | `evidence/entries/` (append-only) | `experience.md` and `SKILL.md` when needed → commit new version → scoreboard |
| Guardrails | Append-only, confidence, count cap, Pruner | Frozen evals, one change per round, leakage review |

**Remembering = injection**: when a skill triggers, `SKILL.md` + `experience.md` enter context; when large, retrieve top-k by task. **Three badcase steps**: record a failure entry (figure evidence + trace) → guardrail gene → major cases hardened into `SKILL.md`.

### 12.2 self-evolve in four steps (RSI is a skill)

`collect → distill (including figure-evidence candidates) → evaluate (run evals/test against baseline) → merge (commit + record scoreboard only after passing the retained-gain gate)`

Defenses: one hypothesis and one change per round · edit budget cap · leakage review · entries must link trace and figure evidence · evolution set and evaluation set disjoint · Pruner · failures become guardrails · anti-sycophancy (failure and dissent evidence filed with equal weight) · git rollback. Evidence tiers: task < **retained (the only basis for merging)** < improver gain. When a gate does not exist yet: collect only, do not merge.

## 13. First closed-loop business workflow: trend-research

Pipeline (AIHOT six-step skeleton): `collect → dedup/prefilter → two independent scorings → cluster/rank → publish (daily report) → consume → evidence feedback`

Sources: GitHub trending, awesome-* diffs, high-star developers, WeChat official accounts/X, HN/V2EX. Outputs: ① tool-opportunity analysis; ② **compliance-oriented** operations risk-control knowledge base (no adversarial detection). Publishing: daily report pushed to Feishu + RSS/llms.txt. Self-loop: selected-hit rate as an evaluation metric, calibrated SelectBench-style.

## 14. Product forms

1. **Pixel world (main entry)**: town = workspace; factory = real SOP animation; research institute = score curves; archive = evidence figures; device factory = tools; bounty board / approvals / voice meetings.
2. **Harness skills (hands and feet)**: synced via adapters, plug and play.
3. **`wb` CLI**: skill list|sync · sop run · eval run · loop tick.
4. **Device nodes**: phone/Raspberry Pi = device-factory tools.

Target users: phases 1-2 single user; phase 3 small circle (Tailscale); public SaaS out of scope.

## 15. Agent self-awareness discipline (written into the `SKILL.md` template and development rules)

Verbose → output budget system | Surface-level understanding → restate the request, ask on ambiguity first | Acting without research → verify before acting (mandatory "research steps" in `SKILL.md`) | Sycophancy → counterexamples first, state conflicts plainly (supported by the 68% sycophancy experiment) | Hallucination → cite verifiable sources, mark unverified claims, gates are defenses.

## 16. Development and iteration principles

Zero platform dependency for skills (highest) | runtime is the single authority, zero tolerance for fake progress | no write-back while the gate is closed | vertical slice first | one change per round | integrating beats building | define failure before launching | data as code | security tiers (real auth before public exposure; compliance-oriented operations) | every phase has a retirement condition | self-awareness discipline first.

## 17. Implementation roadmap

- **Phase 0**: monorepo init; merge two Open Worlddive checkouts; mount submodule.
- **Phase 1**: registry + adapters (claude-code/agents-dir) + self-evolve; slice the full trend-research chain (GitHub trending + awesome diff first).
- **Phase 2**: gateway + workshop/library/factory/device-factory bridging (single user, single town); `phone-use` in parallel.
- **Phase 3**: multi-town registration, real auth, capability catalog, approvals, real TKN settlement, incremental push; TCS bidirectional; migrate four-company-town demo data as the first real load of `domains.yaml`.
- **Phase 4**: research institute/archive buildings, scoreboard on the wall, RSI algorithms (start with default + ACE).
- **Hardware track** (parallel to Phase 2): `phone-use` → Raspberry Pi SSH.

## 18. Risks and boundaries

Scope explosion | Fake progress (animations not bound to a trace are disabled) | Performance (state sharding + incremental push before multi-user) | Permissions (real auth before public exposure) | Asset copyright (`generative_agents` demo-only) | RSI defenses incomplete → do not launch | Account-ban risk cannot be zeroed (compliance-oriented work only lowers probability; personal WeChat accounts are not a reliable channel).

## 19. References

- AIHOT: github.com/KKKKhazix/AIHOT
- EvoScientist: github.com/EvoScientist/EvoScientist
- penguin-harness: github.com/Prism-Shadow/penguin-harness (RSI reference; official benchmark numbers not reproduced)
- awesome-rsi: github.com/lobehub/awesome-rsi
- Key papers: RRSI(2609.24972) · SkillOpt(2605.23904) · ACE(2510.04618) · AWM(2409.07429) · SKILL-KD(2607.28048) · ModularRSI(2609.14857) · Feedback-Free degradation(2611.25534) · Strategy Genes(2604.15097) · SEABench(2609.35596) · Persistent Sycophancy(2607.10526)

## Appendix A: Reuse repository list (star counts as of 2026-12-06 verified individually via GitHub API)

**In-repo implementations**: world layer (`world/` `web/`) · runtime (`runtime/`) · Niji Phone and `phone-use` skills · optional media engines such as remotion.

**Fork adaptation (the only suggested true fork)**: KKKKhazix/AIHOT 11.9k★ → trend-research engine (prompts already externalized in `industry/prompts/`; swap sources + selection standards).

**Form references (read ideas, do not pull code)**: anthropics/skills 204.9k★ (skill-format exemplar + ready skill seeds) · obra/superpowers 333.6k★ (skill organization and methodology) · Tencent/WeKnora 38.9k★ (retrieval layer, not source of truth) · mem0ai/mem0 70.1k★ (memory extraction/forgetting strategy) · EvoScientist 5.2k★ (figure-evidence memory/autoskills) · penguin-harness 3.4k★ (RSI algorithms) · The-Pocket/PocketFlow 11.4k★ (minimal DAG reference) · promptfoo 28.1k★ (eval form).

**Direct dependencies (pip/npm level)**: remotion-dev/remotion 77.9k★ · browser-use/browser-use 122.9k★ · Genymobile/scrcpy 156.7k★ · larksuite/oapi-sdk-python 577★ · harry0703/MoneyPrinterTurbo 147.8k★ (content-marketing reference/script reuse).

**Phase 3 backup**: google/A2A 26.8k★ (cross-harness collaboration protocol). **To investigate further** (phone GUI intelligence layer): nanoMuse 3.9k★ · pierridotite/mobile-agent-tester 3.8k★ · Core-Mate/OpenGUI 1.8k★.

**Principled exclusions**: heavy frameworks such as Airflow/LangChain/Coze (violate the runtime-only-three-parts principle). **Adoption discipline**: check the license before adopting (prefer Apache/MIT).
