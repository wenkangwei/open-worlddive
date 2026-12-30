# Live2D 方案调研笔记

## 结论

手机 AI 陪伴角色优先选择 **Live2D / 2.5D 分层模型**，而不是 Blender 3D 网格模型。

原因：

- 手机性能友好
- 表情和口型丰富
- 运行时成熟
- Agent 可以直接控制参数、动作和表情
- 更适合“陪伴角色”的近距离互动

Blender 更适合做 3D 游戏角色、自由视角、VR/AR 场景。

## Live2D 是什么

Live2D 不是 3D 网格。

它的核心是：

```text
分层 2D 图片
+ ArtMesh 网格
+ Deformer
+ Parameter
+ Physics
+ Motion / Expression
```

最终导出为：

```text
.moc3
.model3.json
.motion3.json
.exp3.json
.physics3.json
.pose3.json
.cdi3.json
texture_*.png
```

运行时通过 `.model3.json` 加载整套资源。

## 官方免费模型

官方样例集合：

```text
https://www.live2d.com/en/learn/sample/
```

常用模型：

| 模型 | 适合 |
|---|---|
| Hiyori | 标准全身模型 |
| Haru | SDK 集成测试 |
| Mark | 简单结构 |
| Mao | 表情和参数丰富 |
| Epsilon | 标准易用 |
| Kei | 口型 / motion-sync |
| Miara | 全身动画 |
| Rice Glassfield | 高级遮罩与插值 |

## 许可要点

官方样例分三类：

1. Live2D Original Characters
2. Collaboration Characters
3. Externally Licensed Characters

要点：

- 官方 Original Characters 可用于学习和测试
- 发布作品通常需要版权声明
- Collaboration Characters 不能商用、修改或再分发
- 外部授权角色要遵守各自角色条款
- SDK 发布前要确认 Publication License

本 Demo 使用 Mao，仅用于技术验证。

## 标准参数

官方推荐参数：

```text
ParamAngleX
ParamAngleY
ParamAngleZ
ParamEyeLOpen
ParamEyeROpen
ParamEyeLSmile
ParamEyeRSmile
ParamEyeBallX
ParamEyeBallY
ParamBrowLY
ParamBrowRY
ParamMouthOpenY
ParamMouthForm
ParamBreath
ParamBodyAngleX
ParamBodyAngleY
ParamBodyAngleZ
ParamArmLA
ParamArmRA
```

Mao 的口型参数是：

```text
ParamA
ParamI
ParamU
ParamE
ParamO
```

## Agent 控制架构

推荐：

```text
AI Agent
  ↓ JSON
Avatar Controller
  ↓ Motion / Expression / Parameter
Live2D Model
```

JSON 示例：

```json
{
  "text": "我在听",
  "motion": "TapBody",
  "expression": "exp_02",
  "params": {
    "ParamAngleX": 10,
    "ParamA": 0.8
  }
}
```

前端 API：

```js
window.avatar.play('TapBody', 0)
window.avatar.expression('exp_02')
window.avatar.setParameter('ParamAngleX', 15)
window.avatar.speak('你好')
window.avatar.reset()
window.avatar.info()
```

## 运行时选择

| 场景 | 方案 |
|---|---|
| Web | Cubism SDK for Web / pixi-live2d-display |
| Unity | Cubism SDK for Unity |
| iOS / Android | Cubism SDK for Native |

本 Demo：

```text
PixiJS 6
+ pixi-live2d-display
+ Cubism Core
+ Live2D CubismWebSamples Mao
```

## 做自己的模型需要什么

要做一个合格 Live2D 模型，需要：

1. 分层 PSD
2. 眼睛、眉毛、嘴、头发、身体、手臂分图层
3. Cubism Editor 建 ArtMesh
4. 设置标准参数
5. 建 Deformer
6. 做表情
7. 做动作
8. 设置物理
9. 导出 `.moc3` 和 `.model3.json`
10. 接入运行时

单张 JPG 不够。

## Cubism Editor FREE 限制

- 纹理：1 张，最大 2048px
- ArtMesh：100
- Motion Parameters：30
- Deformers：50
- 商用限制：General Users / Small-Scale Enterprises

复杂模型通常需要 PRO。

## 参考链接

- Sample Data Collection: https://www.live2d.com/en/learn/sample/
- Sample Terms: https://www.live2d.com/en/learn/sample/model-terms/
- SDK License: https://www.live2d.com/en/sdk/license/
- Cubism FREE vs PRO: https://www.live2d.com/en/cubism/comparison/
- SDK Model Docs: https://docs.live2d.com/en/cubism-sdk-tutorials/model-add-to-sample-project/
- Standard Parameters: https://docs.live2d.com/en/cubism-editor-manual/standard-parameter-list/
- pixi-live2d-display: https://github.com/guansss/pixi-live2d-display
