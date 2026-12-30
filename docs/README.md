# Documentation Hub

> 文档导航总索引 / Documentation index. 中文主版见 [`../README.md`](../README.md)，English README: [`../README.en.md`](../README.en.md).

## Core project docs

| Document | 中文 | English | What it covers |
|---|---|---|---|
| Project overview | [`README.md`](../README.md) | [`README.en.md`](../README.en.md) | What the project is, core features, quick start, repository map, current modules, open-source scope, contributing, license |
| Licenses | [`../LICENSE`](../LICENSE) · [`../LICENSE-docs`](../LICENSE-docs) · [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) | same | Apache-2.0 (code), CC-BY-4.0 (docs), third-party notices |
| Vision | [`VISION.md`](VISION.md) | [`VISION.en.md`](VISION.en.md) | One-page vision and roadmap direction |
| Architecture | [`ARCHITECTURE.md`](ARCHITECTURE.md) | [`ARCHITECTURE.en.md`](ARCHITECTURE.en.md) | Full design: principles, data governance, schemas, evolution loop, org model, roadmap, references |
| Architecture figure | [`architecture-figure.svg`](architecture-figure.svg) · [`PNG`](architecture-figure.png) | same | Layered architecture, data governance, and self-evolve loop |

## Repository governance and guides

| Document | What it covers |
|---|---|
| [`../CONSTITUTION.md`](../CONSTITUTION.md) | World charter: P0 red lines / P1 methodology / P2 world rules (highest priority) |
| [`../AGENTS.md`](../AGENTS.md) | Entry point and startup chain for any AI agent entering the repository |
| [`../DIRECTORY.md`](../DIRECTORY.md) | Directory law, skill layout, data/knowledge rules |
| [`../CHANGELOG.md`](../CHANGELOG.md) · [`../ROADMAP.md`](../ROADMAP.md) | Changelog and roadmap |
| [`../CONTRIBUTING.md`](../CONTRIBUTING.md) | Development environment, self-checks, commit conventions, PR flow, red lines |
| [`../SECURITY.md`](../SECURITY.md) | Vulnerability and secret reporting via GitHub Security Advisory, scope, security model |

## Module and data docs

| Document | What it covers |
|---|---|
| [`../skills/README.md`](../skills/README.md) | Skills domain index and skill directory rules |
| [`../knowledge/README.md`](../knowledge/README.md) · [`../knowledge/demo/`](../knowledge/demo/) | Knowledge-base conventions and sample entries |
| [`../apps/companion/README.md`](../apps/companion/README.md) | Companion app (Niji Phone): Android app, PC bridge, specs, connection protocol |
| [`../apps/companion/backend/README.md`](../apps/companion/backend/README.md) | Bridge API, SSE, heartbeat/timeout recovery, tool authorization |
| [`../apps/companion/pocketmcp/README.md`](../apps/companion/pocketmcp/README.md) | Android project (upstream PocketMCP, MIT fork) |
| [`../.agent/README.md`](../.agent/README.md) | Runtime data contract, privacy rules, and workspace layout |
| [`../scripts/systemd/README.md`](../scripts/systemd/README.md) | Optional user-level timers and resident repair daemon (disabled by default) |
| [`DEPLOY.md`](DEPLOY.md) | Deployment & startup guide: service overview, `wb service` CLI, fresh-machine steps, env vars, troubleshooting |

## Reading paths

- **New contributor**: `README.md` → `CONSTITUTION.md` → `DIRECTORY.md` → `CONTRIBUTING.md` → relevant `SKILL.md`.
- **Architecture / evaluation reviewer**: `docs/ARCHITECTURE.md` → `docs/VISION.md` → `skills/platform/self-evolve/SKILL.md` → `skills/platform/self-evolve/evals/`.
- **License reviewer**: `LICENSE` → `LICENSE-docs` → `THIRD_PARTY_NOTICES.md`.
