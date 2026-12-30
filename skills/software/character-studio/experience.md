# experience.md — character-studio

- [2026-12-22] 2026-12-22 用户反馈：以后 Live2D/Q 版角色必须**逐部件生成再组装**，不能先从整图抠件。
  整图拆件时被手臂/头发/衣服挡住的区域没有像素，切件归属/遮挡关系只能猜：Q 版木偶连续修了
  腿断口、袜纹进头发、左鞋描边进右腿、下摆进腿、右袖重影（torso 里烤进整份 arm_r footprint）、
  拆掉重影又露洞（torso/后发遮挡区没补全）等多轮，根因都在生成/切件阶段。
- [2026-12-22] 底层 underlay 的补法顺序（Q 版右袖实战）：先用“nearest 颜色”或“谐波/镜像”会得到
  楔形条纹/补丁色差；最终有效的是“用周边真实发尾内部像素拟合平滑渐变（如 2 次多项式）+ 边界羽化
  + 关闭与手臂交界的小透明缝”，并且必须同步用户实际打开的预览目录（/tmp/finalpack* 曾没同步导致修了看不到），
  预览资源加 manifest no-store + version query 防缓存。
- [2026-12-19/22] 只有整图 fallback 时的硬检查：单关节 ±极限角度渲染、人物前景连通域=1（特效除外）、
  会动部件在底层的 footprint 重复=0、静止→动作不能凭空出现透明破洞；截图人眼验收，不只看代码。
- [2026-12-19] PSD2Live 自动绑定经验：虹膜/眼白/睫毛独立完整层才会启用 eye/fitted；自动绑定保持单层
  front hair，拆 side/back hair 会出横向接缝和矩形撕裂；topwear 颜色填充排除皮肤会吃掉手掌，需显式保留
  手部原像素；face/neck/topwear 对遮挡区必须补全，否则转头/抬头露洞；保守 preset（head/body=0.55、
  前后发物理 OFF、eyeJelly/featureDisplacement OFF）显著减少脖子分两段与长发扯断。
- [2026-12-19] Blender 3D 纸片人已验证原型：无头 Blender 5.3（WSL 调 Windows）把部件平面片挂到
  Empty 节点层级导出 GLB，再 three.js 加载；大角度抬臂露纸片厚度/切边，上臂-前臂/大腿-小腿需拆关节。
- [2026-12-22] 工具现状：本机 Figma MCP `generate_image`（模型 gpt-image-2.5-flare 等，付费 credits，
  成功后需在回复中告知用户）；即梦 CLI `dreamina` 可用（text2image/image2image，异步 submit_id +
  query_result，需登录态与积分）；PSD2Live 3.15.0 此前装在 `/tmp/live2d_mcp_lab` 被临时清理，
  已用 `scripts/setup_psd2live.sh` 重新装到持久目录 `~/.local/share/psd2live-3.15.0/PSD2Live-headless/`
  （wrapper `~/.local/bin/PSD2Live`），实测 `PSD2Live -h`、`targets`、`export --help`、`mcp --help` 正常；
  `PSD2Live export --target gif/web/p2lrt/moc3...` 可展示模型，不再把唯一安装放 /tmp。
- [2026-12-22] 用户纠正：流程第 1 步必须是**先输出/确认角色原型设计图**（整张概念设定图，定发色/服装/
  配饰/比例），之后才能以它为参考逐部件生成；没有原型图不能直接建模。`new_character.py` 已生成
  `prompts/prototype-prompt.md` 与 `character.json.prototype`（status pending_design → approved 硬门禁）。
- [2026-12-22] `skills/software/live2d-agent` 只做模型检查/打包/控制，不生成 `.moc3`；
  `skills/platform/universe-forge` 的 `image_prompts` 只产整人 prompt，已由本 skill 的分件 prompt 流程替代。
- [2026-12-28] 澪 v2（即梦逐部件）接入 App 后被饲主打回：生成风格与霓霓/既有原创角色不一致，交互模式体验割裂；已回滚到原创 v1 模型（beta.64）。教训：新角色模型接入前先与阵容基准（niji）做同框风格对照验收，再替换 App 资产。
- [2026-12-28] 零 v2（即梦全身单图 → 拆层 → PSD2Live 全身 Live2D）实战：
  1) 白底全身立绘用“边界洪水填白”取主连通域前景 + 边界环按距白距离做软 alpha，水印是独立小连通域可直接丢弃；不要把背景白噪当发丝。
  2) 拆层要点：`eyewhite/irides/eyelash` 必须用独立几何眼裂 + 完整虹膜椭圆（可见虹膜按蓝色连通域，虹膜下/上的隐藏部分补全）；`face` 只保留肤色+脸线（在 face_hull 内的鼻/下颌线），其它区域用高斯平滑肤色补底，禁止把 `yy>430` 的原始像素整块保留，否则发梢/领口的深色碎片会被烤进脸层、转头时在肩前露出。
  3) 领口/头发交叠区：发片要包含垂在外套领上的浅灰发梢，但排除领口/拉链的深色小连通块（按连通块平均亮度过滤）；发下衣料底层用高斯平滑衣料色模型（不要 TELEA inpaint，会在领边 extrapolate 出黑尖）。
  4) OpenCV 形态学核必须用奇数尺寸！`cv2.getStructuringElement(MORPH_ELLIPSE,(2,2))` 做 close 会因 anchor 偏移把头发轮廓边界吃掉 1px，导致 PSD2Live 输出一圈虚线/缺口。
  5) 全身模型的 App 静态兜底 `face/bubble` 不能沿用半身模型的“上 58%”裁切（会把全身缩成小人），要针对全身角色按头肩比例单独裁（`make_cast_fallbacks.py` 的 `FACE_BOX`）。
  6) `PSD2Live export <psd> --target web` 会按默认参数重建（rig 的 `--head-strength/--body-strength` 不带到 web 导出），QA 必须直接测 p2lrt；PSD2Live 能识别 `leg-l/leg-r`（legwear L/R）、`bottomwear`、`topwear`、`neck`、`face`、眼层、`mouth`、`front hair`、`headwear`。
- [2026-12-28] 澪全身版（即梦逐部件 + 补生成下半身）实战：
  1) dreamina CLI 账密非 VIP 会报 `3019 not vip error`（login 页 JSON），网页版即梦仍可用 → 用 pc-use 操作 Windows Edge：输入栏左侧「+」上传参考图 → 填 prompt → Enter；生成完右键图片/下载按钮，Edge 把完成文件留成 `.crdownload` 但内容即完整 PNG（按大小/Magic 校验后可改名使用）。
  2) 即梦生成下半身部件时给「上半身参考图 + 只画下半身部件 + 纯绿 #00ff00 + 不要头/手」效果稳定；裙摆/腿/鞋会带走整张 9:16 画布，需要按接缝处宽度比（上装底宽/下半身顶宽）等比缩放对齐，不能直接贴底。
  3) 全身拼装：上装底部非皮肤区域做 ~160px alpha 渐隐，盖在放大对齐的裙摆上，同色系针织纹理可无明显接缝融合；手部皮肤区域保持不透明；双腿拆 `leg-l/leg-r`、裙摆 `bottomwear`（PSD2Live 都能识别）。
  4) 逐部件 raw 的前发/头发层会带绿幕抠图残留的「身体轮廓黑线弧」（黑线两侧是绿/透明）；用「topwear 轮廓膨胀区 ∩ 暗色 ∩ 距彩色发丝 >10px ∩ 细线(暗区距离≤5px)」清掉，比单纯按暗色删安全，不会挖坏深色发区。
  5) 整个 1440×5400 大画布先拼好再 0.5 下采样到 720×2700 出 PSD，p2lrt 仅 4.2MB；`make_cast_fallbacks.py` 对全身角色用 `FACE_BOX` 单独裁头肩，否则 face/bubble 兜底会把全身缩成小人。
