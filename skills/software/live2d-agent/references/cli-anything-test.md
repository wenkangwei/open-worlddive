# cli-anything-live2d 实测报告

## 测试方式

- 包不在 PyPI，直接从 GitHub 源码运行。
- 使用隔离的 Python 3.12 环境。
- 测试模型：官方 `CubismWebSamples` 的 `Mark` 模型。
- 本地测试目录：`/tmp/live2d-sample/Mark`
- CLI 源码目录：`/tmp/live2d-cli/live2d/agent-harness`

## 实际有效的能力

| 能力 | 结果 | 说明 |
|---|---|---|
| `inspect` | 通过 | 读取模型版本、moc3、纹理数、动作数等 |
| `validate` | 通过 | 官方 Mark 模型检查 11 个引用，无错误 |
| `motions` | 通过 | 列出 Idle 6 个动作 |
| `expressions` | 通过 | 正确返回空数组 |
| `textures` | 通过 | 读取 PNG 2048×2048，455KB |
| `params` | 通过 | 读取 EyeBlink / LipSync 分组 |
| `param-list` | 通过 | 从动作和表情中提取 19 个参数 |
| `physics` | 部分 | 能读取 physics JSON，但 Mark 的 setting_count 为 0 |
| `moc3` | 非常有限 | 只读 MOC3 magic 和 version，不解析模型内部 |
| `lint` | 可用 | 命名、资源、动作等元数据检查 |
| `runtime-check` | 可用 | 检查引用、文件大小、moc3 大小等，不做真实渲染 |
| `stats` | 可用 | 目录统计 |
| `manifest` | 可用 | 生成文件清单和 SHA256 |
| `pack` | 可用 | 成功打包官方 Mark 模型及 12 个资源 |
| `edit-motion` | 可用 | 可改fade time；实测改 0.3/0.2 成功 |
| `add-expr` | 可用 | 成功向 model3.json 添加 TestExp |
| `undo` | 可用 | 从自动备份恢复 |
| `snapshot` | 仅报告 | 生成的是 HTML 元数据报告，不是 Live2D 实时预览 |

## 关键限制

### 1. `init` 不是官方模型生成器

实测生成：

- `demo.model3.json`
- `demo.physics3.json`
- `motions/idle_01.motion3.json`
- 8 字节的 `demo.moc3`

`demo.moc3` 内容：

```text
4d4f433303000000
```

即 `MOC3\x03\x00\x00\x00`，只是一个占位符。

### 2. `moc3` 命令把 8 字节占位文件判为 valid

因为实现只看：

```text
magic = MOC3
version = 3
```

它不验证真正的网格、ArtMesh、Deformer、参数和 keyform 数据。

### 3. `runtime-check` 才能发现占位 moc3

对 `init` 模板运行 `runtime-check --target web-sdk`，报出：

```text
Moc3 file too small (8 bytes)
Texture [0] missing: textures/texture_00.png
```

### 4. 生成的模板 model3.json 还有规范问题

`Groups` 里的 `Ids` 被写成逗号字符串，而不是数组：

```json
{
  "Target": "Parameter",
  "Name": "EyeBlink",
  "Ids": "ParamEyeLOpen,ParamEyeROpen"
}
```

规范通常是数组。

### 5. `gen-motion` / `gen-expr` 只生成空骨架

motion 曲线为空：

```json
"Curves": []
```

expression 参数为空：

```json
"Parameters": []
```

### 6. `snapshot` 不是实时预览

生成的 HTML 只包含元数据、贴图缩略图和动作表格；没有加载 Cubism Runtime。

## 结论

`cli-anything-live2d` 适合：

- 官方模型检查
- 资源校验
- 参数/动作信息提取
- JSON 级编辑
- 备份/撤销
- 批量管理
- 打包、清单、lint、runtime-check

不适合：

- 生成 `.moc3`
- 创建 ArtMesh / Deformer
- 从 PSD/JPG 生成 Live2D 模型
- 进行真正的 Live2D 实时预览
- 替代 Cubism Editor

## 与 CubismExternalEditMCP 的组合建议

```text
CubismExternalEditMCP
  → 控制已打开的 Cubism Editor（参数/Part/Deformer/ArtMesh 属性）
  → 负责绑定编辑

cli-anything-live2d
  → 离线检查导出结果
  → lint / validate / diff / manifest / pack / runtime-check

Cubism Editor
  → 最终导出真正的 .moc3
```

单张 JPG 仍然不能直接官方建模；需要分层 PSD 和 Cubism 绑定流程。
