---
name: universe-forge
description: Open Worlddive 世界实体生成与校验（可移植、stdlib）：按统一 schema 生成公司/组织、AI 角色，并校验属性/规则/关系/氛围/出处是否符合 CONSTITUTION.md（P0 红线、P1 方法论、P2 世界规则）。当需要创建世界/小镇/公司/组织、生成 AI 角色、设计业务线/SOP/skill 组合、或做世界一致性检查时使用。
---

# universe-forge · 世界实体生成与校验

一句话：**世界不是一段设定，而是「实体 + 规则 + 关系 + 氛围 + 出处」的可校验结构；
生成器只产出符合宪章的实体，校验器拒绝越界。**

## 它与宪章的关系

- 顶层必读：仓库根 `CONSTITUTION.md`（P0/P1/P2）。
- 每个实体必须有 `provenance`、`invariants`、`relations`；公司必须有硬/软约束；
  角色必须有 `autonomy` 与 `conflict_policy`（不能只有「完全服从」）。
- 生成器不产生真实公司/真实个人数据；默认 `provenance.source="fictional"`。

## 用法（Python 标准库，拷走即用）

```bash
# 看 schema 摘要
python3 scripts/forge.py schema

# 生成一个虚构公司（可指定名称/行业/规模）
python3 scripts/forge.py org --name "广府小食光（虚构）" --industry "餐饮/食品电商" --size "80人"

# 生成一个 AI 角色（绑定公司 JSON）
python3 scripts/forge.py character --name "霓霓Niji" --role "内容运营见习生" --org-json org.json

# 物品 / 事件 / 氛围
python3 scripts/forge.py item --name "霓霓的小本本" --category knowledge --org-json org.json
python3 scripts/forge.py event --name "周会：日更还是质量" --org-json org.json
python3 scripts/forge.py atmosphere --org org.json --event event.json

# 3 幕脚本（工作线 / 广东调研线）
python3 scripts/forge.py story --org org.json --character char.json --event event.json \
  --line work --topic "周会：日更还是质量"
python3 scripts/forge.py story --org org.json --character char.json \
  --line guangdong --topic "广州早茶为什么是一盅两件？" --sources sources.json

# 生成一套 demo（公司+角色，含交叉校验），写到目录
python3 scripts/forge.py demo --out data/forge/demo

# 校验已有实体文件
python3 scripts/forge.py validate org.json character.json
```

## 实体结构（v1）

```
org:       identity / attributes / hard_constraints / soft_constraints / business_lines
           business_line: value / customers / kpis / sops
           sop:          trigger / nodes[] (skill + role + acceptance) / fail_policy / evidence
           resources / rules / atmosphere / relations / invariants / story_hooks / provenance
character: identity / perspective / values / personality / goals / abilities / knowledge
           permissions (allowed/forbidden/needs_approval) / relations / autonomy
           constraints (hard/soft) / conflict_policy / state / memory_seeds / voice
           appearance / invariants / story_hooks / provenance
```

## 关键约束（写进校验器）

1. 公司必须有 `hard_constraints` 与 `soft_constraints`；业务线必须挂 SOP；SOP 节点必须引用 skill。
2. 角色必须有 `autonomy`（obedience/initiative/voice/risk_tolerance）与 `conflict_policy`；
   `obedience >= 1.0` 直接判错——角色不允许「完全服从」。
3. 所有实体必须有 `provenance`（source/evidence）与非空 `invariants`；虚构内容必须标 `fictional`。
4. 关系不得悬空（同 bundle 内校验 target；外部关系标 `external: true`）。
5. 生成内容不得包含真实公司/个人隐私；默认示例均为虚构。

## 资产层（布局 / 图片提示词）

```bash
# 角色卡（可嵌入现有立绘）
python3 scripts/forge.py assets --entity char.json --out assets/character \
  --portrait /path/to/avatar.png

# 公司组织图 + 像素布局图 + 图片提示词
python3 scripts/forge.py assets --entity org.json --out assets/org --style pixel
```

输出：

| 文件 | 内容 |
|---|---|
| `card.svg` | 角色卡：立绘/属性/权限/自主性/冲突策略，可编辑 |
| `chart.svg` | 公司组织图：业务线 → SOP → skill/角色 |
| `map.svg` | 公司像素布局：每条业务线一个区域，带 KPI/SOP |
| `prompts.json` | 交给 Figma/本地图像模型的提示词包（角色/公司场景） |

- **不把外部图像服务写死**：本 skill 只产出可编辑 SVG 和提示词；真正出图由宿主
  （Figma MCP、本地 ComfyUI、API）执行。
- SVG 文本依赖宿主中文字体（Noto Sans CJK / 微软雅黑 / 苹方）；WSL 里用 ImageMagick
  预览可能缺字，浏览器/Windows 正常。

## 验收

- `scripts/self_check.py`：生成公司+角色 → 校验通过；角色 `obedience < 1`；宪章存在；
  studio 模板有效；card/chart/map SVG 可生成。
- `demo` 输出 JSON + Markdown 摘要，便于人工审阅与后续接 story/motion-showreel。
