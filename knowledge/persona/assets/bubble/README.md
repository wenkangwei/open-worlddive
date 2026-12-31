---
title: Niji 气泡 · 扁平呆萌大头（raster v2）
type: asset
status: active
domain: persona
tags: [persona, assets, avatar, bubble, figma]
updated: 2026-12-13
source: knowledge/persona/assets/bubble/manifest.json
---

# Niji 气泡 · 扁平呆萌大头（raster v2）

风格：Figma 生成的扁平面块、粗描边、点眼/小嘴、腮红、方形电路发卡、奶白长发 + 虹彩发尾。
形态：圆形贴纸徽章，512/128 PNG + WebP；白色底 + 深色圆环，避免抠图脏边。
源概念：`.agent/data/media/concepts/2026-12-13/`（本地，gitignored）；Figma 文件见概念评估文档。

## 状态映射

| 状态 | 用途 |
|---|---|
| default | 待机（w 嘴） |
| happy | 唤醒/开心（扒边缘） |
| sleepy | 久置/困倦（zzz） |
| surprised | 通知/惊讶（汗滴） |
| thinking | 工具调用/思考（浮点） |
| wink | 打招呼/卖萌 |
| pout | 被戳/不满 |

## 文件

- 512：`512/niji-bubble-*.png`
- 128：`128/niji-bubble-*.png`（气泡实尺寸）
- WebP：`webp/niji-bubble-*.webp`
- 拼版：`contact-sheet.png`、`preview-128.png`
- 清单：`manifest.json`

## 评估

F1 待机、F2 开心 + 5 个 Figma 表情；128px 全部可读，脸/手/发卡无明显崩坏。
保留问题：各表情头部轮廓略有差异（surprised/thinking 最明显），后续可统一重绘或接受为表情差分包。
SVG v1 已淘汰，不再作为发布资产。
