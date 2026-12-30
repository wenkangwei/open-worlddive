# Third-Party Notices

Open Worlddive is licensed under Apache-2.0 (code) and CC-BY-4.0 (docs). The following
third-party components are included or referenced and remain under their own licenses.

| Component | Location | License | Notes |
|---|---|---|---|
| PocketMCP (fork) | `apps/companion/pocketmcp/` | MIT — Copyright (c) 2026 Axonix Tools | Upstream LICENSE retained at `apps/companion/pocketmcp/LICENSE`; modified for Niji Phone |
| Stanford Generative Agents | `vendor/generative_agents/` | Apache-2.0 | Upstream LICENSE retained; reference/demo assets only |
| PSD2Live `p2l_runtime.wasm` / `p2l.js` | `apps/companion/pocketmcp/app/src/main/assets/characters/` and `niji_live2d/` | MIT | PSD2Live `runtime/` and `p2l_runtime.wasm` are the MIT clean-room host layer (no Live2D Cubism SDK included); see https://github.com/tsunehimatoi/psd2live and its `THIRD_PARTY_NOTICES.md`. Bundled runtime crates: miniz_oxide (MIT/Zlib/Apache-2.0), adler2 (0BSD/MIT/Apache-2.0), ruzstd (MIT), twox-hash (MIT) |
| Tailscale `libtsnet.so` (optional) | not distributed — build from `apps/companion/pocketmcp/tsnet-helper/` | BSD-3-Clause (tailscale.com/tsnet) | The compiled binary (~22 MB) is intentionally not committed; see `tsnet-helper/README.md` to build or obtain it |
| Inter font | `apps/companion/pocketmcp/app/src/main/res/font/inter_*.ttf` | SIL Open Font License 1.1 | License text at `apps/companion/pocketmcp/app/src/main/res/font/OFL.txt` |
| Live2D ecosystem and open runtimes | `skills/software/live2d-agent/` | Mixed (see `references/licenses/` and `THIRD_PARTY_NOTICES.md`) | CLI-Anything, PixiJS, pixi-live2d-display, Live2D Cubism Web Samples license texts included |
| AIHOT, EvoScientist, penguin-harness, awesome-rsi | referenced in docs only | per upstream | No code vendored; design references only |
