# Blender 3D 纸片人路线（可选）

2026-12-19 已跑通原型：Q 版拆件 → Blender 无头导入平面片 + 节点骨架 → GLB → three.js 查看器。
它比 Live2D 更容易控制头/手臂/手/腿的大动作，但大角度旋转会露出纸片厚度和切边，适合
Q 版桌宠/原型验证，不适合作为写实级 3D 最终资产。

## 输入：parts.json

把逐部件生成的 RGBA 图放到 `exports/paper/parts/`，写 `parts.json`（脚本读它建场景）：

```json
{
  "canvas": [1024, 1024],
  "pivots": {
    "root": [512, 1018], "torso": [512, 745], "head": [520, 495],
    "arm_l": [385, 505], "arm_r": [625, 525],
    "hand_l": [292, 485], "hand_r": [742, 752],
    "leg_l": [440, 760], "leg_r": [565, 765]
  },
  "nodes": [
    ["Root", null, "root"], ["Body", "Root", "torso"], ["Head", "Body", "head"],
    ["Arm_L", "Body", "arm_l"], ["Hand_L", "Arm_L", "hand_l"],
    ["Arm_R", "Body", "arm_r"], ["Hand_R", "Arm_R", "hand_r"],
    ["Leg_L", "Body", "leg_l"], ["Leg_R", "Body", "leg_r"]
  ],
  "planes": [
    ["Leg_L_Mesh", "leg_l", "leg_l", 0.030, "Leg_L"],
    ["Leg_R_Mesh", "leg_r", "leg_r", 0.030, "Leg_R"],
    ["Torso_Mesh", "torso", "torso", 0.000, "Body"],
    ["HeadFace", "face_default", "head", -0.004, "Head"],
    ["HeadHair", "hair_front", "head", -0.008, "Head"],
    ["Arm_L_Mesh", "arm_l", "arm_l", -0.012, "Arm_L"],
    ["Arm_R_Mesh", "arm_r", "arm_r", -0.012, "Arm_R"],
    ["Hand_L_Mesh", "hand_l", "hand_l", -0.016, "Hand_L"],
    ["Hand_R_Mesh", "hand_r", "hand_r", -0.016, "Hand_R"]
  ],
  "parts": {
    "hair_front": { "file": "parts/hair_front.png", "x0": 599, "y0": 478, "x1": 746, "y1": 715 }
  }
}
```

- `nodes`：`[名字, 父节点或 null, 锚点 key]`，锚点来自 `pivots`（画布像素坐标）。
- `planes`：`[物体名, 部件 id, 旋转锚点 key, Y 深度, 父节点]`。Y 越小越靠前（Blender 里朝镜头）。
- `parts[].x0/y0/x1/y1` 是部件在画布里的像素 bbox；`file` 相对 `parts.json` 所在目录。

## 运行（Blender headless）

```bash
# Linux
blender --background --python scripts/blender_paper_puppet.py -- \
  --meta <slug-dir>/exports/paper/parts.json \
  --out <slug-dir>/exports/paper/character.glb \
  --blend <slug-dir>/exports/paper/character.blend

# WSL 调 Windows Blender（本机 /mnt/c/Program Files/Blender Foundation/Blender 5.3/blender.exe）
"/mnt/c/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background \
  --python "$(wslpath -w scripts/blender_paper_puppet.py)" -- \
  --meta "$(wslpath -w exports/paper/parts.json)" --out "$(wslpath -w exports/paper/character.glb)"
```

导出 GLB 后用 three.js 或手机 WebView 离线页面加载；仓库旧原型查看器在
`.agent/data/media/models/blender_3d_lab/niji_3d_viewer.html`（不入 git 的大文件路径参考）。

## 验收与限制

- 检查：GLB 存在且大小合理（约 0.5–3MB）；节点层级/部件数正确；three.js 截图检查静止、转头、
  挥手、抬腿；
- 已知问题：整片手臂/腿大角度旋转露纸片厚度/切边；头发/衣服切图边缘易有深色碎片；
  需要更强动作时拆上臂/前臂、大腿/小腿并在肘/膝加节点；真实 3D 需 Blender 建模或图生 3D 资产；
- 材质：MMD 转 glTF 时 MMD 贴图 `mmd_base_tex` 需重建 Principled BSDF，`肌.png` 这类贴图 alpha
  不是遮罩，alphaMode 要用 OPAQUE；`照れ/表情/_AL` 才用 BLEND；
- 外部参考模型/素材不进仓库，发布前核查版权许可。
