# Pseudo Live2D Character Pack

基于用户提供的 `source/char.jpg` 生成的伪 Live2D / 2.5D 角色包。

## 体验

直接双击 `index.html`，或通过本地 HTTP 服务：

```bash
python3 -m http.server 8000 --bind 127.0.0.1
```

打开 `http://127.0.0.1:8000/index.html`。

## 文件

- `index.html`：Canvas 2D 伪 Live2D 运行时。
- `background.png`：背景层。
- `body.png`：身体层。
- `face_skin.png`：面部皮肤层。
- `face_detail.png`：面部细节层。
- `hands.png`：手部层。
- `preview.png`：合成预览。
- `source/char.jpg`：用户提供的原始参考图。
- `README.md`：本说明。

## Agent API

```js
window.avatar.play('wave')
window.avatar.setParam('headX', 20)
window.avatar.setParam('mouthOpen', 0.8)
window.avatar.speak('你好')
window.avatar.reset()
window.avatar.info()
```

## 限制

- 这是伪 Live2D / 2.5D 分层，不是官方 Live2D `.moc3` 模型。
- 图层由单张 JPG 自动拆出，边界是近似的。
- 不是 Cubism Editor 绑定结果，不能导入 VTube Studio。

## 来源说明

`source/char.jpg` 由用户在本次任务中提供，用于生成此角色包；发布到公开仓库前请确认你拥有分享该图片及衍生角色的权利。
