# feishu-kb · 选型与坑（2026-12-17 沉淀）

## 用到的开放平台端点（tenant_access_token）

- `POST /auth/v3/tenant_access_token/internal` — app_id/app_secret 换 token（7200s，缓存到 `.agent/data/cache/feishu_token.json`）
- `GET  /wiki/v2/spaces?page_size=50` — 知识库列表（需 `wiki:wiki` 或 `wiki:space:retrieve`）
- `GET  /wiki/v2/spaces/{sid}/nodes?parent_node_token=&page_size=` — 子节点
- `GET  /wiki/v2/spaces/get_node?token=` — 节点解析（node_token → obj_token/obj_type/title/url）
- `GET  /docx/v1/documents/{doc_id}/raw_content?lang=0` — 文档纯文本正文（需 `docx:document`）
- `POST /wiki/v2/spaces/{sid}/nodes` — 新建 wiki 节点（`obj_type: docx`, **`node_type: origin` 必填**）
- `POST /docx/v1/documents/{doc_id}/blocks/{doc_id}/children?document_revision_id=-1`
  body `{"children": [blocks], "index": -1}` — 写/追加 docx 内容

## 坑

1. **建节点必须带 `node_type: origin`**，否则 400 / `99992402 field validation failed`（缺字段时飞书不直说是哪一个，得看完整 msg）
2. **知识库权限**：应用必须先在飞书知识库里被加为「协作者（可编辑）」，
   `spaces` 才会列出知识库（加之前是空数组；API 权限本身开了也不管用——是两个概念）
3. **权限错误码 99991672**：msg 里自带开通链接 `https://open.feishu.cn/app/<id>/auth?q=...`，
   浏览器点开即可申请；改完权限要**创建版本并发布**（自建应用）才生效
4. **http_proxy 劫持**：所有请求显式 `ProxyHandler({})` 直连（open.feishu.cn 国内可直连）
5. **MCP 工具命名**：Claude Code 侧工具名为 `mcp__<server>__<tool>`；
   本 skill 的 server 名定为 `feishukb`（无连字符，避免命名解析问题），工具用短名
   `list_spaces/list_nodes/read_node/search/create_doc/append_doc`
6. **agent 白名单**：手机对话 agent（`claude_code_backend.py` 的 `NIJI_ALLOWED_TOOLS`）与
   常驻 SDK（`agent_core.py` 的 `ALLOWED_TOOLS`）都需显式列出 6 个 `mcp__feishukb__*`，
   否则 headless 模式下会被当成未授权拒绝
7. **raw_content 只对 docx 有意义**：sheet/bitable 等其他 obj_type 会报错；
   搜索为标题遍历（上限 200 节点），不是全文检索
8. **图片上传**（2026-12-17 实测打通，必须按官方三步流程）：
   1. 建**空图片块**：`POST /docx/v1/documents/{doc_id}/blocks/{doc_id}/children`
      body `{"children":[{"block_type":27,"image":{}}],"index":-1}` → 取返回
      `children[0].block_id`
   2. 上传素材：`POST /drive/v1/medias/upload_all` multipart（file_name, parent_type=`docx_image`,
      **parent_node=图片块 block_id（不是 document_id！传错报 1770001 invalid param）**,
      size, file, 可选 extra={"drive_route_token": doc_id}）→ file_token
   3. 绑定：`PATCH /docx/v1/documents/{doc_id}/blocks/{image_block_id}`
      body `{"replace_image":{"token":file_token}}`
   - 不能在建块时直接传 image.token（校验失败）；上传素材需权限
     **`docs:document.media:upload`**（只开 wiki+docx 报 99991672，msg 自带授权链接）
   - 下载/读图：GET `/docx/v1/documents/{doc_id}/blocks` 找 block_type=27 的 image.token
   - 实测：测试文档图片块 27 存在；给两条已有笔记文档 append_image 成功
9. 删除 wiki 节点 API 未调通（DELETE /wiki/v2/spaces/{sid}/nodes/{node} 返回
   131002 param is invalid）——测试文档需在飞书界面手动删
