---
name: feishu-kb
description: 飞书知识库读写工具（wiki/docx API，纯标准库、零平台依赖）：列空间/列节点/按标题搜索/读文档正文/新建文档/追加内容/批量推送 Markdown 笔记（frontmatter 写回 feishu_url 幂等）；附 MCP stdio 桥让手机/飞书/常驻 agent 通过 MCP 工具直接读写飞书知识库。当用户提到「飞书知识库、飞书文档、wiki、把笔记推到飞书、查飞书知识库、写入飞书」时使用。
---

# feishu-kb · 飞书知识库读写

一句话：**任何 agent / 脚本可通过 CLI 或 MCP 工具读写飞书 wiki 文档**。

## 依赖与凭证

- 纯 Python 标准库（无第三方依赖）
- 凭证：`.agent/secrets/feishu.json`（0600，不入 git）：
  `{"app_id": "...", "app_secret": "...", "default_space": "..."}`
  也可用环境变量 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_SPACE_ID` / `FEISHU_SECRETS`
- 飞书应用权限（开放平台一次配好）：`wiki:wiki`、`docx:document`（知识库通道另需 `im:message`）
- 应用需被加为目标知识库协作者（可编辑）

## CLI（`scripts/feishu_kb.py`）

```bash
python3 scripts/feishu_kb.py spaces                      # 列知识库空间
python3 scripts/feishu_kb.py list [--space ID] [--parent TOKEN]
python3 scripts/feishu_kb.py read NODE_TOKEN             # 读正文（raw_content）
python3 scripts/feishu_kb.py search 关键词 [--space ID]   # 按标题搜节点
python3 scripts/feishu_kb.py create --title T --content-file F [--space ID] [--parent TOKEN]
python3 scripts/feishu_kb.py append NODE_TOKEN --content-file F
python3 scripts/feishu_kb.py append-image NODE_TOKEN assets/shot.png
python3 scripts/feishu_kb.py push NOTES/*.md [--force]   # 批量推笔记（幂等，含 image 自动上传）
python3 scripts/feishu_kb.py self-check
```

## MCP 桥（`scripts/feishu_kb_mcp.py`）

stdio JSON-RPC MCP server（server 名建议 `feishukb`），暴露工具：

| 工具 | 说明 |
|---|---|
| `list_spaces()` | 列知识库 |
| `list_nodes(space_id?, parent_node_token?)` | 列子节点 |
| `read_node(node_token)` | 读正文（node_token 或 docx document_id） |
| `search(keyword, space_id?)` | 标题关键词搜索（遍历上限 200 节点） |
| `create_doc(title, content, space_id?, parent_node_token?)` | 新建文档（markdown→docx blocks） |
| `append_doc(node_token, content)` | 文档末尾追加 |
| `append_image(node_token, image_path)` | 本地图片 → 上传素材 → 文档末尾插入图片块 |

- 图片权限：需开放平台开通 `docs:document.media:upload`（或 `drive:drive`）；
  `push` 时笔记 frontmatter 的 `image:` / `images:` 会自动上传并插入文档。
- 修改权限/能力后需在开放平台**创建版本并发布**才生效。

接入点：
- 仓库 `.mcp.json` 的 `feishukb` 条目（`claude -p` 对话 agent 自动加载）
- `apps/companion/backend/agent_core.py` 的 `mcp_servers`（SDK 常驻会话）
- allowedTools 白名单须含 `mcp__feishukb__list_spaces` 等六个名字

## 复用方

- `scripts/kb_feishu_sync.py`（薄封装 → 本 skill 的 `push`，watchdog 每 2 分钟调用）
- `apps/companion/backend/agent_core.py` / `bridge.py`（手机/飞书 agent 通过 MCP 读写）
- `skills/software/media-voice` 等产出可 `create_doc` 入库

坑与选型见 `references/notes.md`。
