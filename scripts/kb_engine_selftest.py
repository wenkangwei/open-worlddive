#!/usr/bin/env python3
"""Self-test for scripts/kb_engine (stdlib only, temp workspace, no repo mutation)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_engine import config, evaluate, indexer, search  # noqa: E402

DOC_A = """---
title: 手机通知队列设计
type: case
status: active
domain: kb
tags: [notify-queue, agent]
updated: 2026-12-20
source: test
---

# 手机通知队列设计

单手机单驾驶员，轮询与执行解耦。通知通知队列支持白名单和免 @ 规则。
"""

DOC_B = """---
title: 直播首播方案
type: runbook
status: draft
domain: blogger
tags: [bilibili, live]
updated: 2026-12-24
source: test
---

# 直播首播方案

B站直播首播 周五 19:30 打工日记，约 30 分钟。
"""

DOC_C = """---
title: 直播首播方案
type: runbook
status: active
domain: blogger
tags: [bilibili, live]
updated: 2026-12-24
source: test
---

# 直播首播方案

B站直播首播 周五 19:30 打工日记，约 30 分钟，草稿副本。
"""

DOC_D = """---
title: 评测考卷与成绩单
type: research
status: active
domain: growth
tags: [evaluation, score]
updated: 2026-12-25
source: test
---

# 评测考卷与成绩单

研究所的评测考卷冻结，成绩单公开可回查。Live2D 模型 moc3 表情。
"""

DOC_DUP = """---
title: 重复文档标题
type: note
status: active
domain: kb
tags: [dup]
updated: 2026-12-25
source: test
---

# 重复文档标题

完全相同的正文内容用于验证近重复折叠，包含关键词 重复文档测试。
"""

DOC_DUP2 = DOC_DUP.replace("source: test", "source: test2")


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_build_search() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="kb_engine_test_"))
    try:
        _write(tmp, "knowledge/kb/notify.md", DOC_A)
        _write(tmp, "knowledge/blogger/live-draft.md", DOC_B)
        _write(tmp, "knowledge/blogger/live-active.md", DOC_C)
        _write(tmp, "knowledge/growth/paper.md", DOC_D)
        _write(tmp, "knowledge/kb/dup1.md", DOC_DUP)
        _write(tmp, "knowledge/kb/dup2.md", DOC_DUP2)
        _write(tmp, "knowledge/inbox/raw/ignored.md", "# 忽略\n\n通知队列不应索引")
        _write(tmp, "knowledge/kb/cases/_TEMPLATE.md", "---\ntitle: t\n---\n\n模板")
        _write(tmp, "knowledge/orgs/business-lines.json", json.dumps({
            "lines": [{"id": "content", "knowledge_dirs": ["knowledge/blogger"]}]
        }))
        vocab = tmp / "vocab.json"
        vocab.write_text(json.dumps({"tags": ["notify-queue", "agent", "bilibili", "live", "evaluation", "score", "dup"]}))
        golden = tmp / "golden.json"
        golden.write_text(json.dumps({"version": 1, "queries": [
            {"id": "g1", "query": "通知队列怎么设计", "expect": ["knowledge/kb/notify.md"], "answerable": True, "split": "dev"},
            {"id": "g2", "query": "bilibili 首播", "expect": ["knowledge/blogger/live-active.md", "knowledge/blogger/live-draft.md"], "answerable": True, "split": "dev"},
            {"id": "g3", "query": "量子卫星发射", "expect": [], "answerable": False, "split": "dev"},
            {"id": "t1", "query": "通知", "expect": ["knowledge/kb/notify.md"], "answerable": True, "split": "test"},
        ]}))
        paths = config.resolve_paths(root=tmp, index=tmp / ".agent/data/index/knowledge.db",
                                     golden=golden, vocab=vocab)

        res = indexer.build(paths)
        assert res["indexed"] == 6, res
        st = indexer.stats(paths)
        assert st["eligible_files"] == 6 and st["indexed_docs"] == 6, st
        assert st["index_coverage"] == 1.0
        assert st["frontmatter_complete"] == 6, st["frontmatter_missing"]

        # 3+ Chinese term recall via FTS trigram route
        r = search.search(paths, "通知队列设计", with_meta=True)
        assert r["results"] and r["results"][0]["path"] == "knowledge/kb/notify.md", r
        assert "fts" in r["results"][0]["routes"], r["results"][0]["routes"]
        assert "通知队列" in r["results"][0]["snippet"], r["results"][0]["snippet"]

        # 2-char term fallback via LIKE
        r = search.search(paths, "通知", with_meta=True)
        assert r["results"] and r["results"][0]["path"] == "knowledge/kb/notify.md", r
        assert "like" in r["results"][0]["routes"], r["results"][0]["routes"]

        # synonym expansion: bilibili -> B站; 考卷 -> 评测/evals
        r = search.search(paths, "bilibili 首播")
        paths_hit = [x["path"] for x in r["results"]]
        assert "knowledge/blogger/live-active.md" in paths_hit, paths_hit
        r = search.search(paths, "考卷")
        assert r["results"] and r["results"][0]["path"] == "knowledge/growth/paper.md", r

        # draft downrank vs active near-duplicate, then near-dup folding
        r = search.search(paths, "直播首播方案")
        assert r["results"][0]["path"] == "knowledge/blogger/live-active.md", r["results"]
        assert "knowledge/blogger/live-draft.md" in r["results"][0]["duplicates"], r["results"][0]
        assert len([x for x in r["results"] if x["path"].startswith("knowledge/blogger/live-")]) == 1

        # filters
        r = search.search(paths, "首播", filters={"status": "draft"})
        assert [x["path"] for x in r["results"]] == ["knowledge/blogger/live-draft.md"], r
        r = search.search(paths, "评测", filters={"domain": "growth", "tag": "evaluation"})
        assert [x["path"] for x in r["results"]] == ["knowledge/growth/paper.md"], r
        r = search.search(paths, "首播", filters={"line": "content"})
        assert r["results"] and all(x["line"] == "content" for x in r["results"]), r
        # filter-only query returns filtered docs
        r = search.search(paths, "", filters={"domain": "kb"})
        assert len(r["results"]) >= 2 and all(x["domain"] == "kb" for x in r["results"]), r

        # entity boost (ASCII >=3 word in title) + uppercase query normalization
        r = search.search(paths, "LIVE2D moc3")
        assert r["results"] and r["results"][0]["path"] == "knowledge/growth/paper.md", r

        # no-answer query returns nothing
        r = search.search(paths, "量子卫星发射")
        assert r["results"] == [], r

        # incremental update: add, modify, delete, unchanged
        _write(tmp, "knowledge/kb/new.md", DOC_A.replace("手机通知队列设计", "新增文档标题").replace("通知队列", "新增主题词"))
        res = indexer.update(paths)
        assert res["added"] == 1 and res["updated"] == 0 and res["removed"] == 0, res
        time.sleep(0.01)
        p = tmp / "knowledge/growth/paper.md"
        p.write_text(p.read_text(encoding="utf-8").replace("冻结", "已冻结啦"), encoding="utf-8")
        res = indexer.update(paths)
        assert res["updated"] == 1 and res["added"] == 0, res
        (tmp / "knowledge/kb/dup2.md").unlink()
        res = indexer.update(paths)
        assert res["removed"] == 1, res
        assert indexer.stats(paths)["indexed_docs"] == 6

        # vocab warning
        _write(tmp, "knowledge/kb/badtag.md", DOC_A.replace("tags: [notify-queue, agent]", "tags: [notify-queue, strange-tag]"))
        indexer.update(paths)
        st = indexer.stats(paths)
        assert "strange-tag" in st["unknown_tags"], st["unknown_tags"]

        # 语音同音词纠错：错误写法被替换回正确词，合法词（如直博）不被动
        prep = search.prepare_query("费书知识裤怎么捡索，口波和生线")
        assert "飞书知识库" in prep["normalized"] and "检索" in prep["normalized"], prep["normalized"]
        assert "口播" in prep["normalized"] and "声线" in prep["normalized"], prep["normalized"]
        assert "直博" in search.prepare_query("直博怎么申请")["normalized"]
        assert "飞书" in search.prepare_query("费书怎么用")["normalized"]

        # eval smoke: metrics present, no-answer rejection works
        report = evaluate.run(paths, diagnose=True, write=False)
        assert report["split"] == "all"
        assert report["answerable"]["count"] == 3
        assert report["answerable"]["recall50"] == 1.0, report["answerable"]
        assert report["no_answer"]["rejection_rate"] == 1.0, report["no_answer"]
        text = evaluate.format_report(report)
        assert "answerable" in text and "ablation" in text
        # frozen split filtering: dev/test evaluated independently
        dev_report = evaluate.run(paths, write=False, split="dev")
        assert dev_report["answerable"]["count"] == 2, dev_report["answerable"]
        test_report = evaluate.run(paths, write=False, split="test")
        assert test_report["answerable"]["count"] == 1 and test_report["no_answer"]["count"] == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_build_search()
    print("kb_engine selftest: PASS")
