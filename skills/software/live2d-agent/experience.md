# experience.md — live2d-agent

- [2026-12-17] Verified `cli-anything-live2d` against the official Mark sample: inspect/validate/motions/textures/params/param-list/pack work; `init` writes an 8-byte `MOC3` placeholder; `moc3` only reads the 8-byte header; `snapshot` is an HTML metadata report, not a live preview.
- [2026-12-17] `pixi.js@6.5.10` browser build is at `dist/browser/pixi.min.js`, not `dist/pixi.min.js`.
- [2026-12-17] The local Mark Agent demo loads correctly when served over local HTTP (`python3 -m http.server`), and the browser successfully fetches `Mark.model3.json`, `Mark.moc3`, texture, and motion files.
- [2026-12-17] Cubism Core is proprietary and intentionally not committed; the Mark demo pack loads it from the official CDN.
- [2026-12-17] Fake Live2D cannot replace official Cubism authoring for `.moc3`; the CLI is a QA / packaging tool, not a model generator.
