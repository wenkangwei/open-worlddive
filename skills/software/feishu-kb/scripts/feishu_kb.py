#!/usr/bin/env python3
"""feishu-kb: 飞书知识库读写（wiki/docx API），纯标准库。

凭证（机器本地，0600 不入 git）：.agent/secrets/feishu.json
  {"app_id": "...", "app_secret": "...", "default_space": "..."}
可用环境变量覆盖：FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_SPACE_ID / FEISHU_SECRETS

前置（管理员操作一次）：开放平台开通 wiki:wiki + docx:document（+ im:message 供通道），
把应用加为知识库协作者（可编辑）。

CLI：
  spaces                                    列可访问知识库
  list [--space ID] [--parent TOKEN]        列节点
  read NODE_OR_DOC_TOKEN                    读文档正文
  search KEYWORD [--space ID]               按标题搜节点（遍历上限 200）
  create --title T --content-file F [--space] [--parent]   新建文档
  append NODE_TOKEN --content-file F        追加内容
  move NODE_TOKEN --parent PARENT           移动到目标父节点
  ensure-child TITLE [--parent TOKEN]       按标题找/建子节点，输出 node_token
  push FILES... [--space] [--parent] [--force]   笔记→wiki（frontmatter 写回 feishu_url 幂等）
  self-check                                凭证与连通自检
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
SECRETS = Path(os.environ.get("FEISHU_SECRETS", str(REPO / ".agent/secrets/feishu.json")))
TOKEN_CACHE = REPO / ".agent/data/cache/feishu_token.json"
BASE = "https://open.feishu.cn/open-apis"


def opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 直连，防代理劫持


def load_cfg() -> dict:
    cfg: dict = {}
    if SECRETS.exists():
        cfg = json.loads(SECRETS.read_text())
    cfg.setdefault("app_id", os.environ.get("FEISHU_APP_ID", ""))
    cfg.setdefault("app_secret", os.environ.get("FEISHU_APP_SECRET", ""))
    if not cfg.get("default_space") and os.environ.get("FEISHU_SPACE_ID"):
        cfg["default_space"] = os.environ["FEISHU_SPACE_ID"]
    if not cfg.get("app_id") or not cfg.get("app_secret"):
        raise RuntimeError(f"飞书凭证缺失（{SECRETS} 或 FEISHU_APP_ID/FEISHU_APP_SECRET）")
    return cfg


def get_token(cfg: dict) -> str:
    if TOKEN_CACHE.exists():
        try:
            c = json.loads(TOKEN_CACHE.read_text())
            if c.get("expire_at", 0) > time.time() + 60 and c.get("app_id") == cfg["app_id"]:
                return c["token"]
        except ValueError:
            pass
    req = urllib.request.Request(
        f"{BASE}/auth/v3/tenant_access_token/internal",
        data=json.dumps({"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with opener().open(req, timeout=15) as r:
        d = json.load(r)
    if d.get("code") != 0:
        raise RuntimeError(f"token 获取失败: {d}")
    TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_CACHE.write_text(json.dumps({
        "token": d["tenant_access_token"],
        "expire_at": time.time() + d.get("expire", 7200) - 120,
        "app_id": cfg["app_id"],
    }))
    return d["tenant_access_token"]


def api(token: str, method: str, path: str, payload: dict | None = None, timeout: float = 20) -> dict:
    req = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with opener().open(req, timeout=timeout) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} → HTTP {e.code}: {e.read().decode()[:300]}")
    if d.get("code") not in (0, None):
        raise RuntimeError(f"{method} {path} → {d.get('code')}: {d.get('msg')}")
    return d


# ---- 高层 API（供 CLI 与 MCP 共用） ------------------------------------------

def list_spaces() -> list[dict]:
    token = get_token(load_cfg())
    d = api(token, "GET", "/wiki/v2/spaces?page_size=50")
    return [
        {"space_id": s.get("space_id"), "name": s.get("name")}
        for s in ((d.get("data") or {}).get("items") or [])
    ]


def _space_id(space_id: str | None) -> str:
    if space_id:
        return space_id
    cfg = load_cfg()
    sid = cfg.get("default_space")
    if not sid:
        raise RuntimeError("缺 space_id（且 feishu.json 未配 default_space）")
    return sid


def list_nodes(space_id: str | None = None, parent_node_token: str | None = None,
               page_size: int = 50, max_pages: int = 4) -> list[dict]:
    token = get_token(load_cfg())
    sid = _space_id(space_id)
    out: list[dict] = []
    page_token = ""
    for _ in range(max_pages):
        q = f"?page_size={page_size}"
        if parent_node_token:
            q += f"&parent_node_token={parent_node_token}"
        if page_token:
            q += f"&page_token={page_token}"
        d = api(token, "GET", f"/wiki/v2/spaces/{sid}/nodes{q}")
        data = d.get("data") or {}
        for n in data.get("items") or []:
            out.append({
                "node_token": n.get("node_token"),
                "obj_token": n.get("obj_token"),
                "obj_type": n.get("obj_type"),
                "title": n.get("title"),
                "url": n.get("url"),
                "has_child": n.get("has_child"),
                "parent_node_token": n.get("parent_node_token"),
            })
        if not data.get("has_more"):
            break
        page_token = data.get("page_token") or ""
        if not page_token:
            break
    return out


def get_node(token_value: str) -> dict:
    token = get_token(load_cfg())
    d = api(token, "GET", f"/wiki/v2/spaces/get_node?token={token_value}")
    n = (d.get("data") or {}).get("node") or {}
    return {
        "node_token": n.get("node_token"),
        "obj_token": n.get("obj_token"),
        "obj_type": n.get("obj_type"),
        "title": n.get("title"),
        "url": n.get("url"),
        "space_id": n.get("space_id"),
    }


def read_node(token_value: str) -> dict:
    """读 wiki 节点或 docx 文档正文（raw_content 纯文本）。"""
    token = get_token(load_cfg())
    node = {}
    doc_id = token_value
    if not token_value.startswith("DOC"):
        try:
            node = get_node(token_value)
            doc_id = node.get("obj_token") or token_value
        except RuntimeError:
            node = {}
    d = api(token, "GET", f"/docx/v1/documents/{doc_id}/raw_content?lang=0")
    content = (d.get("data") or {}).get("content") or ""
    return {
        "node_token": node.get("node_token") or token_value,
        "title": node.get("title") or "",
        "url": node.get("url") or "",
        "chars": len(content),
        "content": content[:20000],
    }


def search_nodes(keyword: str, space_id: str | None = None, max_nodes: int = 200) -> list[dict]:
    """按标题搜节点（遍历知识库树，上限 max_nodes）。"""
    kw = keyword.lower().strip()
    if not kw:
        return []
    spaces = [{"space_id": _space_id(space_id)}] if space_id else list_spaces()
    hits: list[dict] = []
    visited = 0
    for s in spaces:
        sid = s["space_id"]
        queue: list[str | None] = [None]
        while queue and visited < max_nodes:
            parent = queue.pop(0)
            try:
                kids = list_nodes(sid, parent)
            except RuntimeError:
                continue
            for n in kids:
                visited += 1
                if n.get("has_child"):
                    queue.append(n.get("node_token"))
                if kw in (n.get("title") or "").lower():
                    hits.append({**n, "space_id": sid})
                    if len(hits) >= 20:
                        return hits
                if visited >= max_nodes:
                    break
    return hits


def upload_docx_image(token: str, parent_node: str, image_path: Path,
                      doc_id: str | None = None) -> str:
    """上传图片到 docx 素材空间 → file_token（multipart/form-data，纯标准库）。

    注意：parent_type=docx_image 时 parent_node 必须是**图片块的 block_id**
    （先在文档里建空图片块，再上传绑定；传 document_id 会 1770001 invalid param）。
    """
    import uuid

    data = image_path.read_bytes()
    boundary = "----feishukb" + uuid.uuid4().hex
    parts: list[bytes] = []

    def field(name: str, value: str) -> None:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        )

    field("file_name", image_path.name)
    field("parent_type", "docx_image")
    field("parent_node", parent_node)
    field("size", str(len(data)))
    if doc_id:
        field("extra", json.dumps({"drive_route_token": doc_id}))
    suffix = image_path.suffix.lower()
    mime = "image/jpeg" if suffix in (".jpg", ".jpeg") else "image/png"
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{image_path.name}"\r\n'
        f"Content-Type: {mime}\r\n\r\n".encode() + data + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"{BASE}/drive/v1/medias/upload_all",
        data=b"".join(parts),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with opener().open(req, timeout=60) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"upload image HTTP {e.code}: {e.read().decode()[:300]}")
    if d.get("code") not in (0, None):
        raise RuntimeError(f"upload image → {d.get('code')}: {d.get('msg')}")
    file_token = (d.get("data") or {}).get("file_token")
    if not file_token:
        raise RuntimeError(f"upload image 无 file_token: {json.dumps(d, ensure_ascii=False)[:200]}")
    return file_token


def append_image(token: str, doc_id: str, image_path: Path) -> str:
    """把图片作为 image block 追加到 docx 末尾（官方三步：空块→上传→replace_image）。"""
    # 1) 建空图片块，拿 block_id
    d = api(token, "POST",
            f"/docx/v1/documents/{doc_id}/blocks/{doc_id}/children?document_revision_id=-1",
            {"children": [{"block_type": 27, "image": {}}], "index": -1})
    children = (d.get("data") or {}).get("children") or []
    block_id = children[0].get("block_id") if children else None
    if not block_id:
        raise RuntimeError(f"建空图片块失败: {json.dumps(d, ensure_ascii=False)[:200]}")
    # 2) 上传素材（parent_node = 图片块 block_id）
    file_token = upload_docx_image(token, block_id, image_path, doc_id)
    # 3) 绑定 token 到图片块
    api(token, "PATCH", f"/docx/v1/documents/{doc_id}/blocks/{block_id}",
        {"replace_image": {"token": file_token}})
    return file_token


def md_to_blocks(md: str) -> list[dict]:
    """markdown 逐行 → 飞书 docx blocks（标题/列表/引用/代码/段落/**粗体**）。"""
    def runs(text: str) -> list[dict]:
        parts = re.split(r"(\*\*[^*]+\*\*)", text)
        out = []
        for p in parts:
            if not p:
                continue
            if p.startswith("**") and p.endswith("**"):
                out.append({"text_run": {"content": p[2:-2],
                                         "text_element_style": {"bold": True}}})
            else:
                out.append({"text_run": {"content": p}})
        return out or [{"text_run": {"content": ""}}]

    def blk(block_type: int, key: str, text: str) -> dict:
        return {"block_type": block_type, key: {"elements": runs(text), "style": {}}}

    blocks: list[dict] = []
    in_code = False
    code_lines: list[str] = []
    for line in md.splitlines():
        if line.strip().startswith("```"):
            if in_code:
                blocks.append(blk(14, "code", "\n".join(code_lines)))
                code_lines = []
            in_code = not in_code
            continue
        if in_code:
            code_lines.append(line)
            continue
        s = line.strip()
        if not s or s == "---":
            continue
        if s.startswith("### "):
            blocks.append(blk(5, "heading3", s[4:]))
        elif s.startswith("## "):
            blocks.append(blk(4, "heading2", s[3:]))
        elif s.startswith("# "):
            blocks.append(blk(3, "heading1", s[2:]))
        elif s.startswith("> "):
            blocks.append(blk(15, "quote", s[2:]))
        elif re.match(r"^[-*] ", s):
            blocks.append(blk(12, "bullet", s[2:]))
        elif re.match(r"^\d+\. ", s):
            blocks.append(blk(13, "ordered", re.sub(r"^\d+\. ", "", s)))
        else:
            blocks.append(blk(2, "text", s))
    if code_lines:
        blocks.append(blk(14, "code", "\n".join(code_lines)))
    return blocks


def create_doc(title: str, content_md: str, space_id: str | None = None,
               parent_node_token: str | None = None,
               images: list[str] | None = None) -> dict:
    token = get_token(load_cfg())
    sid = _space_id(space_id)
    payload: dict = {"title": title, "obj_type": "docx", "node_type": "origin"}
    if parent_node_token:
        payload["parent_node_token"] = parent_node_token
    d = api(token, "POST", f"/wiki/v2/spaces/{sid}/nodes", payload)
    node = (d.get("data") or {}).get("node") or {}
    doc_id = node.get("obj_token")
    if not doc_id:
        raise RuntimeError(f"建节点失败: {json.dumps(d, ensure_ascii=False)[:300]}")
    blocks = md_to_blocks(content_md or "")
    if blocks:
        api(token, "POST",
            f"/docx/v1/documents/{doc_id}/blocks/{doc_id}/children?document_revision_id=-1",
            {"children": blocks, "index": -1})
    image_results: list[dict] = []
    for img in images or []:
        p = resolve_image_path(str(img))
        if not p:
            image_results.append({"path": str(img), "ok": False, "error": "file not found"})
            continue
        try:
            ft = append_image(token, doc_id, p)
            image_results.append({"path": str(p), "ok": True, "file_token": ft})
        except Exception as e:
            image_results.append({"path": str(p), "ok": False, "error": str(e)})
    return {
        "node_token": node.get("node_token"),
        "obj_token": doc_id,
        "url": node.get("url") or f"https://feishu.cn/wiki/{node.get('node_token', doc_id)}",
        "title": title,
        "images": image_results,
    }


def move_node(node_token: str, target_parent_token: str | None = None,
              space_id: str | None = None, target_space_id: str | None = None) -> dict:
    """把知识库节点移动到目标父节点下（target_parent_token 省略=顶层）。"""
    token = get_token(load_cfg())
    sid = _space_id(space_id)
    payload: dict = {"target_space_id": target_space_id or sid}
    if target_parent_token:
        payload["target_parent_token"] = target_parent_token
    d = api(token, "POST", f"/wiki/v2/spaces/{sid}/nodes/{node_token}/move", payload)
    return {"ok": True, "node_token": node_token,
            "target_parent_token": target_parent_token or "",
            "space_id": payload["target_space_id"],
            "raw": (d.get("data") or {})}


def find_or_create_child(title: str, space_id: str | None = None,
                         parent_node_token: str | None = None) -> dict:
    """按标题找子节点；不存在则新建一个空文档节点（用于固定分类目录）。"""
    for n in list_nodes(space_id, parent_node_token):
        if (n.get("title") or "").strip() == title.strip():
            return n
    info = create_doc(title, f"## {title}\n", space_id=space_id,
                      parent_node_token=parent_node_token)
    return {"node_token": info["node_token"], "obj_token": info["obj_token"],
            "title": info["title"], "url": info["url"], "created": True}


def resolve_image_path(raw: str) -> Path | None:
    """把 frontmatter/CLI 传入的图片路径解析为存在的绝对路径。"""
    if not raw:
        return None
    p = Path(raw)
    if p.is_absolute():
        return p if p.exists() else None
    candidates = [
        Path.cwd() / raw,
        REPO / raw,
        REPO / "knowledge/inbox" / raw,
        REPO / "knowledge/inbox/organized" / raw,
        REPO / "knowledge/inbox/raw" / raw,
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def append_image_to_node(node_or_doc_token: str, image_path: str) -> dict:
    token = get_token(load_cfg())
    p = resolve_image_path(image_path)
    if not p:
        raise RuntimeError(f"图片不存在: {image_path}")
    doc_id = node_or_doc_token
    node = {}
    if not node_or_doc_token.startswith("DOC"):
        try:
            node = get_node(node_or_doc_token)
            doc_id = node.get("obj_token") or node_or_doc_token
        except RuntimeError:
            pass
    ft = append_image(token, doc_id, p)
    return {"ok": True, "file_token": ft, "url": node.get("url") or ""}


def append_doc(node_or_doc_token: str, content_md: str) -> dict:
    token = get_token(load_cfg())
    doc_id = node_or_doc_token
    node = {}
    if not node_or_doc_token.startswith("DOC"):
        try:
            node = get_node(node_or_doc_token)
            doc_id = node.get("obj_token") or node_or_doc_token
        except RuntimeError:
            pass
    blocks = md_to_blocks(content_md or "")
    if not blocks:
        return {"ok": True, "appended": 0}
    api(token, "POST",
        f"/docx/v1/documents/{doc_id}/blocks/{doc_id}/children?document_revision_id=-1",
        {"children": blocks, "index": -1})
    return {"ok": True, "appended": len(blocks), "url": node.get("url") or ""}


def parse_frontmatter(md: str) -> tuple[dict, str]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", md, re.S)
    if not m:
        return {}, md
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"')
    return meta, m.group(2)


def push_one(token: str, space: str, parent: str | None, md_path: Path, force: bool) -> str:
    md = md_path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(md)
    if meta.get("feishu_url") and not force:
        print(f"skip（已有 feishu_url）: {md_path.name}")
        return meta["feishu_url"]
    title = meta.get("title") or md_path.stem
    images: list[str] = []
    if meta.get("image"):
        images.append(meta["image"])
    if meta.get("images"):
        images.extend(x.strip() for x in meta["images"].strip("[]").split(",") if x.strip())
    info = create_doc(title, body, space_id=space, parent_node_token=parent, images=images)
    for r in info.get("images") or []:
        if not r.get("ok"):
            print(f"warning: image upload failed: {r.get('path')} — {r.get('error')}")
    url = info["url"]
    if "feishu_url:" in md[:600]:
        md = re.sub(r"feishu_url: .*", f"feishu_url: {url}", md, count=1)
    else:
        md = md.replace("---\n", f"---\nfeishu_url: {url}\n", 1)
    md_path.write_text(md, encoding="utf-8")
    print(f"pushed: {title} → {url}")
    return url


# ---- CLI --------------------------------------------------------------------

def cmd_spaces(_args) -> None:
    items = list_spaces()
    if not items:
        print("（空）应用还未被加入任何知识库——去知识库设置里把应用加为协作者")
    for s in items:
        print(f"{s['space_id']}  {s['name']}")


def cmd_list(args) -> None:
    for n in list_nodes(args.space, args.parent):
        mark = "▸" if n.get("has_child") else " "
        print(f"{mark} {n['node_token']}  [{n.get('obj_type')}]  {n.get('title')}")
        if n.get("url"):
            print(f"    {n['url']}")


def cmd_read(args) -> None:
    info = read_node(args.token)
    print(json.dumps(info, ensure_ascii=False, indent=2))


def cmd_search(args) -> None:
    hits = search_nodes(args.keyword, args.space)
    if not hits:
        print("（无匹配）")
    for h in hits:
        print(json.dumps(h, ensure_ascii=False))


def cmd_create(args) -> None:
    content = Path(args.content_file).read_text(encoding="utf-8") if args.content_file else sys.stdin.read()
    print(json.dumps(create_doc(args.title, content, args.space, args.parent), ensure_ascii=False))


def cmd_append(args) -> None:
    content = Path(args.content_file).read_text(encoding="utf-8") if args.content_file else sys.stdin.read()
    print(json.dumps(append_doc(args.token, content), ensure_ascii=False))


def cmd_append_image(args) -> None:
    print(json.dumps(append_image_to_node(args.token, args.image), ensure_ascii=False))


def cmd_move(args) -> None:
    print(json.dumps(move_node(args.token, args.parent, args.space), ensure_ascii=False))


def cmd_ensure_child(args) -> None:
    info = find_or_create_child(args.title, args.space, args.parent)
    print(info["node_token"])


def cmd_push(args) -> None:
    cfg = load_cfg()
    token = get_token(cfg)
    space = args.space or cfg.get("default_space")
    if not space:
        raise RuntimeError("缺 --space（或 feishu.json 里配 default_space）")
    for f in args.files:
        push_one(token, space, args.parent, Path(f), args.force)


def cmd_self_check(_args) -> int:
    try:
        tok = get_token(load_cfg())
        spaces = list_spaces()
        print(json.dumps({"ok": True, "token": bool(tok), "spaces": len(spaces)}, ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="feishu_kb")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("spaces").set_defaults(func=cmd_spaces)
    sub.add_parser("self-check").set_defaults(func=cmd_self_check)

    p = sub.add_parser("list"); p.add_argument("--space"); p.add_argument("--parent"); p.set_defaults(func=cmd_list)
    p = sub.add_parser("read"); p.add_argument("token"); p.set_defaults(func=cmd_read)
    p = sub.add_parser("search"); p.add_argument("keyword"); p.add_argument("--space"); p.set_defaults(func=cmd_search)
    p = sub.add_parser("create"); p.add_argument("--title", required=True); p.add_argument("--content-file")
    p.add_argument("--space"); p.add_argument("--parent"); p.set_defaults(func=cmd_create)
    p = sub.add_parser("append"); p.add_argument("token"); p.add_argument("--content-file"); p.set_defaults(func=cmd_append)
    p = sub.add_parser("move"); p.add_argument("token"); p.add_argument("--parent", required=True)
    p.add_argument("--space"); p.set_defaults(func=cmd_move)
    p = sub.add_parser("ensure-child"); p.add_argument("title"); p.add_argument("--space")
    p.add_argument("--parent"); p.set_defaults(func=cmd_ensure_child)
    p = sub.add_parser("append-image"); p.add_argument("token"); p.add_argument("image"); p.set_defaults(func=cmd_append_image)
    p = sub.add_parser("push"); p.add_argument("files", nargs="+"); p.add_argument("--space"); p.add_argument("--parent")
    p.add_argument("--force", action="store_true"); p.set_defaults(func=cmd_push)

    args = ap.parse_args(argv)
    try:
        rc = args.func(args)
        return int(rc) if isinstance(rc, int) else 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
