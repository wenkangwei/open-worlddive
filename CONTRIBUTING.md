# Contributing to open-worlddive

Thanks for your interest in contributing! This project is a local-first, evidence-driven agent workbench. Please read this guide and the repository's red lines before opening an issue or pull request.

> 中文要点见文末 [§9](#9-中文要点)。

## 1. Read first

Before changing anything, read in this order:

1. [`CONSTITUTION.md`](CONSTITUTION.md) — world charter: P0 red lines / P1 methodology / P2 world rules (highest priority; conflicts are resolved P0 > P1 > P2).
2. [`AGENTS.md`](AGENTS.md) — entry point and startup chain for any AI entering the repository.
3. [`DIRECTORY.md`](DIRECTORY.md) — directory law (what goes where). Machine spec: [`layout.json`](layout.json).
4. [`CHANGELOG.md`](CHANGELOG.md) and [`ROADMAP.md`](ROADMAP.md) — progress and roadmap.
5. The relevant `SKILL.md` under `skills/`; for knowledge-base conventions see [`knowledge/README.md`](knowledge/README.md) and [`knowledge/demo/`](knowledge/demo/).

## 2. Development environment

- **Python 3.10+** — repository scripts, `wb` CLI, self-evolve tools, and the knowledge gate are stdlib-first. Avoid adding third-party runtime dependencies unless clearly justified and declared in the skill's `manifest.json`.
- **Optional**:
  - `fastapi` + `uvicorn` — for `gateway` (:8790) and the pixel world (:8787).
  - Claude Code CLI — as the agent harness behind the companion bridge (`apps/companion/backend/bridge.py`).
  - JDK / Android SDK / Gradle — for the Android app in `apps/companion/pocketmcp/`.
  - Node — for some frontend and `mcp-bridge` tooling.
- **libtsnet.so (optional)** — the Tailscale tsnet helper binary is not committed; build it from `apps/companion/pocketmcp/tsnet-helper/` when you need the private-network bridge.
- **Self-contained runtime** — do not import, launch, or read/write external projects at runtime. `vendor/` and external references are read-only; never modify their source.
- Skills stay portable: each skill directory must work when copied elsewhere. Skills must not read `knowledge/` at runtime; runtime rules belong in the skill's own files (`SKILL.md`, `references/`, scripts, `evals/`).

## 3. Directory law

- The directory structure is enforced by `layout.json` and `python3 scripts/layout.py check` (must pass before committing).
- Create new skills/directories with the scaffold command, not by hand:

```bash
python3 scripts/layout.py check
python3 scripts/layout.py scaffold --domain platform --name my-skill --desc "What this skill does"
# Business domains use two levels:
# python3 scripts/layout.py scaffold --domain business/<domain> --name my-sop --desc "..." --kind sop
python3 scripts/layout.py check
```

- A skill directory may contain only: `SKILL.md`, `manifest.json`, `scripts/`, `evals/`, `evidence/`, `references/`, `packs/`, `experience.md`, `subskills/`. **Never** put runtime data (`data/`, `logs/`, `*.sqlite`, `*.log`, `sessions/`, `runs/`) inside a skill directory — runtime data belongs in `.agent/data/skills/<same path>/`.
- `knowledge/` is Markdown-canonical curated knowledge. Runtime data, logs, and sessions must never be written into `knowledge/`. The public repo ships `knowledge/README.md` and `knowledge/demo/`; other subdirectories are registered in `layout.json` for your own use.
- `.agent/` runtime data is gitignored by default (only `.agent/README.md`, `registry.json`, `config.json` are tracked). Never `git add -f` runtime data or secrets.
- Optional local hook setup (documented in `DIRECTORY.md`): `git config core.hooksPath .githooks`.

## 4. Run the self-checks

The following commands were verified on 2026-12-23 using Python 3.10+ in an isolated worktree. Run them from the repository root before committing:

```bash
# 60-second self-check (no device or credentials needed)
python3 scripts/layout.py check
./scripts/wb skill list
./scripts/wb skill validate
./scripts/wb sop validate
python3 skills/platform/self-evolve/scripts/self_check.py
python3 scripts/knowledge_gate.py selftest
python3 skills/hardware/phone-use/scripts/phone_kb.py selftest
```

Expected: `layout: 0 errors, ...`; skill and SOP validation report 0 errors; `self-evolve self-check: PASS`; both selftests print `PASS`.

Extended checks (run those relevant to your change):

```bash
# A frozen eval suite (no --record => scoreboard untouched)
./scripts/wb eval run --skill platform/self-evolve --suite test --runner evals/runner.py

# Companion state machine, bridge heartbeat/timeout/cancel, lifecycle, and self-repair
python3 apps/companion/sim/test_bubble_state.py
python3 apps/companion/backend/bridge_selftest.py
python3 scripts/artifact_lifecycle.py selftest
python3 scripts/system_repair_selftest.py

# Read-only self-evolve preview
python3 skills/platform/self-evolve/scripts/collect.py --workspace . --dry-run
python3 skills/platform/self-evolve/scripts/distill.py --workspace .
```

Expected: self-evolve eval 6/6; companion state machine 9 tests OK; `bridge_selftest` prints `ALL PASS`; both selftests print `PASS`.

Useful CLI help: `./scripts/wb --help`, `./scripts/wb eval run --help`, `./scripts/wb loop tick --help`, `python3 scripts/layout.py --help`, `python3 scripts/knowledge_gate.py --help`, `python3 scripts/artifact_lifecycle.py --help`, `python3 scripts/agent_data.py --help`.

## 5. Making changes

### Skills and evals

- Keep a skill **self-contained and platform-independent**: zero imports from `runtime/`, zero reads from `knowledge/` at runtime, copy-the-directory portability.
- Update `SKILL.md`, `manifest.json`, and `experience.md` together when behavior changes; put templates/cases in `references/`; scripts in `scripts/`.
- **Never edit frozen `evals/`** (`test.jsonl`, `train.jsonl`, runners, `behavior.jsonl`, `.freeze.json`). Freezing is the measurement contract; tampering is detected and refused by `evaluate`. If a suite truly must be rebuilt, use the explicit `--refreeze` path with a traceable reason and maintainer approval.
- Experience changes must pass the retained-gain gate: `collect → distill → evaluate (baseline vs candidate) → merge`. Do not hand-edit `experience.md` with unverified claims; if a skill has no working eval gate, collect only and do not merge.
- The approval worker defaults to `ask`; automated paths must not push, must not overwrite existing subskills, and must respect cooldown, file locks, daily caps, clean git tree, and risk grading.
- `self-evolve` writes only `skills/`; `knowledge_gate.py` writes only `knowledge/`. Keep the two lines separate.

### Code and scripts

- Prefer existing code and mature libraries; if you write something new, explain why reuse was not possible.
- Keep scripts runnable with Python standard library unless a dependency is declared. Do not add heavy frameworks that violate the runtime's minimal design.
- Behavior changes should be recorded in `CHANGELOG.md` and covered by a self-test where practical.
- Do not modify `vendor/` or external read-only references.
- Do not restart, reconfigure, or depend on running local services in tests; self-checks must work without devices or credentials.

### Documentation

- Keep Chinese and English docs in sync where both exist (`README.md` ↔ `README.en.md`, `docs/VISION.md` ↔ `docs/VISION.en.md`, `docs/ARCHITECTURE.md` ↔ `docs/ARCHITECTURE.en.md`). Preserve the language-switch links at the top.
- Keep the architecture figure references (`docs/architecture-figure.png` and `docs/architecture-figure.svg`) valid and update [`docs/README.md`](docs/README.md) when adding docs.
- All facts must be verifiable in the repository. Do not invent star counts, user counts, benchmark numbers, or performance claims; if you cite a number, state how it is verified or label it clearly as a snapshot.
- Commands in docs must be tested, or at least verified via `--help` / dry-run. Mark anything not verified.

## 6. Commit conventions

- Use [Conventional Commits](https://www.conventionalcommits.org/) with a concise scope, e.g.:
  - `feat(phone-use): add a new subskill scaffold`
  - `fix(bridge): handle timeout cleanup`
  - `test(self-evolve): cover negative retained gain`
  - `docs(readme): clarify the open-source scope`
  - `chore(layout): register new root docs`
- Keep commits small and atomic (rollback-friendly); each commit should keep `python3 scripts/layout.py check` passing.
- In the commit body, explain what changed, why, and how it was verified. Add a `Co-Authored-By:` trailer when applicable.
- Never commit secrets, tokens, personal data, runtime data, or real device/IP identifiers. Use placeholders or environment variables in examples.

## 7. Pull request workflow

1. Fork the repository or create a topic branch from `main` (do not work directly on `main`).
2. Run the self-checks in §4 and add/update tests or selftests for your change.
3. Open a pull request with:
   - a short description of what changed and why;
   - the verification commands you ran and their results;
   - notes on any behavior change, migration, or documentation impact;
   - confirmation that no secrets, personal data, or internal operational details are included.
4. A maintainer reviews and merges. The project does not auto-merge and does not auto-push from its evolution loop.
5. Do not force-push shared branches; keep discussions respectful and evidence-based.

### 7.1 Branch & merge convention (local collaboration)

- **Naming**: `feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`. `main` only receives merged work; do not pile feature commits onto it directly.
- **Start**: `git switch main && git pull --ff-only` → `git switch -c <type>/<topic>`.
- **Before merge**: `git fetch origin && git rebase origin/main`; resolve conflicts, run the relevant self-checks. Never force-push shared branches.
- **Merge**: after review, merge with **fast-forward / rebase** (local `git merge --ff-only <branch>` or GitHub PR "Rebase and merge") to keep history linear; avoid unnecessary merge commits.
- **Cleanup**: delete the branch right after merge: `git branch -d <branch>`, `git push origin --delete <branch>`, `git fetch --prune`. Keep only `main` and, when needed, `backup/*` long-lived.
- **PR**: external contributions and changes that need discussion go through a PR describing what changed, why, and the verification commands + results.

## 8. Red lines (AIGC, privacy, compliance)

Summarized from [`CONSTITUTION.md`](CONSTITUTION.md); the full text is authoritative.

- **Real and verifiable**: never fabricate data, growth, experiences, or results; claims must trace to traces, evidence entries, scoreboard, or other verifiable sources.
- **Transparent**: AIGC labeling is non-negotiable; do not impersonate a real person or another IP; do not fabricate "human-like" narratives.
- **Privacy boundary**: do not publish personal privacy, work toolchains, internal operational details, real IPs/tailnet hostnames, device serials, local absolute paths, account IDs, contact names, or credentials. Redact before sharing logs/screenshots.
- **Compliance-oriented operations**: no adversarial detection, no evasion of platform risk controls, no bought engagement/followers, no mutual-like groups, no comment-section swarms. Personal WeChat accounts are not a reliable business channel.
- **External projects are read-only**: reuse without modifying source; runtime must remain fully self-contained.
- **Respect third-party licenses**: do not add copyrighted assets without a compatible license and notice. See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`LICENSE`](LICENSE).

## 9. 中文要点

- **动手前先读** `CONSTITUTION.md` → `AGENTS.md` → `DIRECTORY.md` → `CHANGELOG.md` → 相关 `SKILL.md`；知识库规范见 `knowledge/README.md`。
- **目录法**：提交前跑 `python3 scripts/layout.py check`；新技能/目录用 `python3 scripts/layout.py scaffold`；skill 目录不放运行数据，运行数据进 `.agent/data/skills/<同路径>/`；`knowledge/` 只放 canonical 知识。
- **自检命令**：见 §4；至少跑通 60 秒自检。不要修改已冻结的 `evals/`（确需重建走显式 `--refreeze` 并留痕）。
- **提交规范**：Conventional Commits，小步提交；提交信息说明改动、原因与验证结果；行为变更记录到 `CHANGELOG.md`。
- **红线**：真实可回查（不编造数据/成长/经历）；AIGC 标注不打折；不泄露个人隐私、内部运营细节、密钥、真实 IP/设备序列号/本机路径/账号与联系人；不做对抗检测、不刷量、不买粉、不互赞群、不做评论区 swarm；外部项目只读复用，运行时自包含；尊重第三方许可与版权。
- **PR 与分支**：从最新 `main` 拉 `feat|fix|docs|chore/<topic>` 分支，小步提交；合入前 `rebase origin/main` 并跑自检；审核后以 fast-forward / rebase 方式合入（`git merge --ff-only` 或 PR「Rebase and merge」），保持线性历史；合入后立即删本地与远程分支并 `fetch --prune`，长期只保留 `main` 与必要的 `backup/*`。不自动合并、不 force-push 共享分支；PR 附验证命令与结果并确认不含敏感信息。代码以 Apache-2.0 发布、文档以 CC-BY-4.0 发布，第三方组件见 `THIRD_PARTY_NOTICES.md`。
