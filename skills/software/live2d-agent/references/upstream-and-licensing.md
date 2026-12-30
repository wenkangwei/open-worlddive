# Upstream and Licensing Notes

## cli-anything-live2d

- Upstream: https://github.com/HKUDS/CLI-Anything/tree/main/live2d/agent-harness
- Vendored version: 0.3.0
- Vendored path: `scripts/cli_anything_live2d/`
- License observed in upstream repository root: Apache License 2.0 (`references/licenses/CLI-Anything-LICENSE.txt`). The upstream `setup.py` metadata also says MIT; both upstream references are preserved for audit.

### Local compatibility patch

The upstream source uses PEP 604 annotations and requires Python >=3.10. To run on the repository environment's Python 3.9, every vendored `.py` module was given:

```python
from __future__ import annotations
```

No CLI functionality was intentionally changed. This was verified by running `inspect`, `validate`, `motions`, `expressions`, `textures`, `physics`, `params`, `param-list`, `lint`, `runtime-check`, `manifest`, `pack`, `snapshot`, `init`, `gen-motion`, `gen-expr`, `edit-motion`, `add-expr`, and `undo` against the official Mark sample model.

## Live2D

- Official sample data terms: https://www.live2d.com/en/learn/sample/model-terms/
- Free Material License: https://www.live2d.com/eula/live2d-free-material-license-agreement_en.html
- SDK Release License: https://www.live2d.com/en/sdk/license/
- Cubism Core is under Live2D Proprietary Software License. It is **not** committed here.
- The Mark sample demo loads Cubism Core from the official CDN and documents its license in `packs/mark-agent-demo/THIRD_PARTY_NOTICES.md`.

## Other runtime libraries

- PixiJS 6.5.10: MIT — `references/licenses/PixiJS-LICENSE.txt`
- pixi-live2d-display 0.4.0: MIT — `references/licenses/pixi-live2d-display-LICENSE.txt`
