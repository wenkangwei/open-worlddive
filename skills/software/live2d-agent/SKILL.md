---
name: live2d-agent
description: Live2D Agent 控制与工程工具：加载并控制官方 Live2D 样例模型、检查/校验/打包 .model3.json 资源、运行本地 Agent Control Demo，以及体验基于用户图片生成的伪 Live2D 角色包。当用户要求体验 Live2D Agent 控制、检查 Live2D 模型文件、分析 moc3/model3 结构或打包 Live2D 资源时使用。
---

# live2d-agent · Live2D Agent 控制与工程 QA

一句话：**用 Agent API 控制真正的 Live2D 模型，用 CLI 检查/打包 Live2D 工程文件，同时保留一个自包含的伪 Live2D 角色包。**

## 它管什么

- 本地运行官方 `Mark` Live2D 模型，提供 `window.avatar` 控制接口。
- 通过 `cli-anything-live2d` CLI 检查 `.model3.json`、motion、expression、physics、贴图和打包结果。
- 提供 `packs/pseudo-live2d-character/`：基于用户提供的 `char.jpg` 生成的伪 Live2D 角色运行时。
- 提供可复用的 self-check 和静态 HTTP 服务脚本。

> 角色美术生成、逐部件分层 PSD、表情包/贴纸与 Blender 纸片人整条 SOP 见 `skills/software/character-studio/`；本技能专注 Live2D 模型控制/QA/打包。

## 边界（必须遵守）

1. **本技能不生成官方 `.moc3`。** `cli-anything-live2d init` 只生成 8 字节占位符，不是可运行 Live2D 模型。
2. **`.moc3` 只做头信息检查。** `moc3` 命令只读 `MOC3` magic 和 version，不解析 ArtMesh/Deformer/参数。
3. **官方 Live2D 编辑需要 Cubism Editor。** 如需 AI 控制 Editor，使用 `CubismExternalEditMCP` / 官方 External API，不要把本技能当作 Editor 替代品。
4. **不要反向工程或重新分发专有 Live2D Core。** `packs/mark-agent-demo` 的 HTML 从 Live2D 官方 CDN 加载 `live2dcubismcore.min.js`；本技能不存该文件。
5. **官方 Mark 样例数据**受 Live2D Sample Data Terms / Free Material License 约束；对外发布前核对当前条款。
6. **运行数据不放技能目录。** 运行日志、缓存、临时模型下载放宿主项目 `.agent/data/skills/software/live2d-agent/`。

## 目录

```text
scripts/live2d_cli.py                  # 便捷 CLI 入口（转发到 cli-anything-live2d）
scripts/cli_anything_live2d/           # 上游 Live2D CLI 源码（Python 3.9 兼容补丁）
scripts/self_check.py                  # 技能自检
scripts/serve_pack.py                  # 静态 HTTP 服务，启动 pack
packs/mark-agent-demo/                 # Mark 官方模型 + 本地 Agent Control 页面
packs/pseudo-live2d-character/         # 基于 char.jpg 的伪 Live2D 角色包
references/live2d-research.md          # Live2D 调研笔记
references/cli-anything-test.md        # 上游 CLI 实测报告
references/agent-demo.md               # Agent Demo 操作说明
references/licenses/                   # 第三方许可证与 Live2D 许可说明
```

## 快速使用

### 1. 启动 Mark Agent Control Demo

```bash
cd skills/software/live2d-agent
python3 scripts/serve_pack.py mark-agent-demo --port 8000
```

打开：

```text
http://127.0.0.1:8000/index.html
```

页面内点击动作按钮，或在控制台/输入框执行：

```js
window.avatar.greet('你好，我是 Agent 控制的 Live2D 角色。')
window.avatar.wave()
window.avatar.nod()
window.avatar.look('left')
window.avatar.think()
window.avatar.happy()
window.avatar.sad()
window.avatar.sleep()
window.avatar.setParam('ParamAngleX', 20)
window.avatar.speak('你好')
window.avatar.reset()
```

输入框还支持：

```text
hello
wave
{"action":"happy","text":"我在这里"}
{"motion":0}
{"params":{"ParamAngleX":15,"ParamMouthOpenY":.7}}
```

> Mark Demo 需要联网加载官方 Cubism Core CDN；模型和 PixiJS 运行时在 pack 内本地提供。

### 2. 检查/校验/打包 Live2D 模型

CLI 需要 Python 3.9+ 和 `click`：

```bash
python3 -m pip install click
```

运行：

```bash
python3 scripts/live2d_cli.py --version
python3 scripts/live2d_cli.py --json inspect packs/mark-agent-demo/models/Mark/Mark.model3.json
python3 scripts/live2d_cli.py --json validate packs/mark-agent-demo/models/Mark/Mark.model3.json
python3 scripts/live2d_cli.py --json motions packs/mark-agent-demo/models/Mark/Mark.model3.json
python3 scripts/live2d_cli.py --json textures packs/mark-agent-demo/models/Mark/Mark.model3.json
python3 scripts/live2d_cli.py --json param-list packs/mark-agent-demo/models/Mark/Mark.model3.json
python3 scripts/live2d_cli.py --json runtime-check packs/mark-agent-demo/models/Mark/Mark.model3.json --target web-sdk
python3 scripts/live2d_cli.py pack packs/mark-agent-demo/models/Mark/Mark.model3.json -o /tmp/Mark.zip
```

### 3. 打开伪 Live2D 角色包

```bash
cd skills/software/live2d-agent/packs/pseudo-live2d-character
python3 -m http.server 8000 --bind 127.0.0.1
```

打开 `http://127.0.0.1:8000/index.html`。

如果浏览器支持 `file://` 直接打开本地图片，也可以直接双击 `index.html`。

## CLI-Anything 实测结论

- `inspect` / `validate` / `motions` / `textures` / `params` / `param-list` / `lint` / `runtime-check` / `manifest` / `pack` 对官方 Mark 模型可用。
- `edit-motion`、`add-expr`、`undo` 能修改 JSON 引用并恢复备份。
- `init` 只生成模板；`.moc3` 是 8 字节占位符，`moc3` 命令却只凭文件头判 valid。
- `snapshot` 只生成 HTML 元数据报告，不是实时 Live2D 预览。
- `gen-motion` / `gen-expr` 只生成空骨架。
- 不能生成真正官方 Live2D 模型或 `.moc3`。

详见：`references/cli-anything-test.md`。

## Agent API 说明

`packs/mark-agent-demo/index.html` 暴露：

```js
window.avatar.greet(text?)
window.avatar.wave(text?)
window.avatar.nod(text?)
window.avatar.look('left' | 'right')
window.avatar.listen()
window.avatar.think()
window.avatar.happy()
window.avatar.sad()
window.avatar.sleep()
window.avatar.speak(text)
window.avatar.setParam(parameterId, value)
window.avatar.setParams({ parameterId: value })
window.avatar.playMotion(index)
window.avatar.manualIdle()
window.avatar.reset()
window.avatar.state()
```

实现使用真实 Mark 模型的参数（`ParamAngleX/Y/Z`、`ParamEyeLOpen/ROpen`、`ParamMouthOpenY`、`ParamArmL/R`、`ParamBodyAngleX/Z`、`ParamBreath`、`ParamHairFront/Side/Back`），不是把参数假装成动作。

## 许可与来源

- `cli-anything-live2d`：HKUDS/CLI-Anything，`live2d/agent-harness`，版本 0.3.0。仓库根许可证为 Apache-2.0（其 `setup.py` 元数据写 MIT，保留上游原文与许可证供核对）。
- `PixiJS 6.5.10`：MIT。
- `pixi-live2d-display 0.4.0`：MIT。
- Mark 样例模型：Live2D CubismWebSamples，受 Live2D Free Material License / Sample Data Terms 约束。
- Cubism Core：Live2D 专有软件，不随本技能分发。

第三方许可证原文见 `references/licenses/`。

## 项目案例（宿主仓库，仅阅读索引，非运行依赖）

- 从扁平立绘生成 Niji `.moc3` 并接入手机 WebView 的 PSD 分层/自动绑定踩坑与路线取舍见
  `knowledge/kb/cases/live2d-blender-character.md`（本 skill 负责模型检查/打包/示例控制；
  生成 `.moc3` 的 PSD2Live 管线尚未在本 skill 内沉淀）。
