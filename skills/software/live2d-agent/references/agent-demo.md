# Live2D Agent Control Demo

## 访问

本地 HTTP 服务：

```bash
cd /Users/<user>/.codex/visualizations/2026/12/15/01a27882-275d-7ef1-8527-c599a828280f/char3d/live2d
python3 -m http.server 8000 --bind 127.0.0.1
```

打开：

```text
http://127.0.0.1:8000/agent-demo.html
```

## 使用的模型

```
models/Mark/Mark.model3.json
```

来自 Live2D CubismWebSamples 的 Mark 样例模型。

## 本地运行时

- `vendor/live2dcubismcore.min.js`
- `vendor/pixi.min.js`
- `vendor/pixi-live2d-display.cubism4.min.js`

不依赖 CDN。

## Agent API

```js
window.avatar.greet('你好')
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
window.avatar.setParams({ParamMouthOpenY:.8})
window.avatar.playMotion(0)
window.avatar.manualIdle()
window.avatar.reset()
window.avatar.state()
```

## 实现方式

- 模型动作：使用 Mark 自带的 6 个 Idle motion
- Agent 动作：暂停 motion，直接写入参数
- 语音：浏览器 SpeechSynthesis
- 口型：按时间周期修改 `ParamMouthOpenY`
- 所有本地依赖都放在本目录下

## 注意

官方 Mark 样例模型受 Live2D Sample Data Terms 约束。这里只做学习和技术验证。
