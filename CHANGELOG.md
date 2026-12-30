# Changelog

All notable public changes to Open Worlddive. Dates are in ISO format.

## 2026-12-30 — Public snapshot

- First public snapshot of Open Worlddive, generated from a sanitized private export.
- Workspace concepts from a private deployment are omitted from this public repository; `PROGRESS.md` is retained privately.
- Added `LICENSE` (Apache-2.0), `LICENSE-docs` (CC-BY-4.0), `NOTICE`, and `THIRD_PARTY_NOTICES.md`.
- Standalone landing site (`site/`) with bilingual pages, Cloudflare Pages deployment config, and a KV-backed visit counter (`/api/visits`).
- Knowledge base in the public repo is limited to `knowledge/demo/` samples; personal knowledge and business SOPs are not included.
- `libtsnet.so` is no longer committed; build it from `apps/companion/pocketmcp/tsnet-helper/` on demand.
- Removed third-party copyrighted scene images and internal-only vendor material.
- README (ZH/EN) rewrite: autoplay GIFs of real phone demos above the fold, 3-step Quick Start, default Live2D sample character (Mark) + free local Piper TTS demos, and detailed architecture/governance sections folded into collapsible blocks.

## 2026-12-29

- Companion bridge: TTS fallback timeout for interactive voice when the primary TTS engine is busy.
- Niji Phone: World page WebView snapshot support; pixel world embedded view fixes.
- `video-craft` skill: local rough-cut assistant (`roughcut.py`) — transcription, cut list, ffmpeg rough cut, re-transcription verification.

## 2026-12-27

- Knowledge retrieval: FTS5 knowledge search engine v0.1 with tag vocabulary and golden-question eval.
- Voice: homophone correction and evaluation set v3.
- Network resilience: local proxy relay and runtime environment self-repair.

## 2026-12-26

- Niji Phone Android app: OCR control loop with coordinate mapping and tap-by-text.
- Landing site refresh: interactive-mode and voice-clone demos.
- Skill packages: `roughcut` and multiple reference documents.

## 2026-12-25

- Six business-line registries and expert-agent configuration.
- Knowledge candidate gate and evaluation gate prototypes.

## 2026-12-24 and earlier

- Core runtime: skill registry, SOP DAG engine, `wb` CLI, FastAPI gateway, pixel world engine.
- Self-evolve loop: frozen evals, retained-gain gate, scoreboard, evidence entries.
- Portable skill packages: `platform/*`, `software/*`, `hardware/phone-use` with subskills and behavior evals.
- Niji Phone companion app (Android PocketMCP fork + PC bridge + tsnet local bridge).
- Root layout law (`layout.json`, `scripts/layout.py`) and self-check scripts.
