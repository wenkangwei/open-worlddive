# Mark Agent Demo

本地加载官方 `Mark` Live2D 样例模型，并通过 `window.avatar` 暴露 Agent 控制接口。

## 启动

在技能目录执行：

```bash
python3 scripts/serve_pack.py mark-agent-demo --port 8000
```

打开：

```text
http://127.0.0.1:8000/index.html
```

## Agent API

```js
window.avatar.greet('你好，我是 Agent 控制的 Live2D 角色。')
window.avatar.wave()
window.avatar.nod()
window.avatar.look('left')
window.avatar.look('right')
window.avatar.listen()
window.avatar.think()
window.avatar.happy()
window.avatar.sad()
window.avatar.sleep()
window.avatar.speak('你好')
window.avatar.setParam('ParamAngleX', 20)
window.avatar.setParams({ParamMouthOpenY: 0.8})
window.avatar.playMotion(0)
window.avatar.manualIdle()
window.avatar.reset()
window.avatar.state()
```

## 运行机制

- 使用真实的 `Mark.moc3`、`Mark.model3.json`、贴图和 6 个 `Idle` motion。
- 模型和 `PixiJS` / `pixi-live2d-display` 运行时都在本 pack 内。
- `live2dcubismcore.min.js` 是 Live2D 专有软件，本仓库不分发；页面从 Live2D 官方 CDN 加载。
- 网页必须通过 HTTP 服务打开；不要直接用 `file://` 打开。

## 许可

- Mark 模型来自 Live2D `CubismWebSamples`，受 Live2D Sample Data Terms / Free Material License 约束。
- 发布或商用前请核对：
  - https://www.live2d.com/en/learn/sample/model-terms/
  - https://www.live2d.com/eula/live2d-free-material-license-agreement_en.html
  - https://www.live2d.com/en/sdk/license/

官方样例版权声明：

> This content uses sample data owned and copyrighted by Live2D Inc. The sample data are utilized in accordance with terms and conditions set by Live2D Inc. This content itself is created at the author's sole discretion.
