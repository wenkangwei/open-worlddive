"""Engine configuration: paths, FTS weights, ranking weights, synonyms.

Everything tunable lives here so search behaviour can be changed without
touching the indexer/search code. Weights start hand-tuned (no learned model);
use `kb_index.py eval` + the frozen golden set to compare changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_DEFAULT = Path(__file__).resolve().parents[2]

SCHEMA_VERSION = "1"

# FTS5 table columns and their BM25 weights (title > tags > headings > body).
FTS_COLUMNS = ("title", "tags", "headings", "body")
FTS_WEIGHTS = {"title": 8.0, "tags": 6.0, "headings": 2.5, "body": 1.0}
# BM25 saturation: normalized bm25 = raw / (raw + BM25_SAT_K), so weak single-shingle
# matches stay low instead of being inflated to 1.0 when they are the only candidate.
BM25_SAT_K = 10.0

# Multi-route recall: each route returns at most this many candidates.
RECALL_LIMIT = 50
DEFAULT_LIMIT = 10

# Linear ranking weights (full mode).  Scores are additive before status multiplier.
# All term-based signals are IDF-weighted (see IDF_SMOOTH): a query term that appears
# in many docs (agent/skill/知识库/手机...) counts far less than a rare one, and
# `phrase` is the IDF-weighted fraction of query terms matched whole (not max).
SCORE_WEIGHTS = {
    "bm25": 1.5,       # saturated FTS5 BM25 (0..1)
    "phrase": 2.0,     # IDF-weighted fraction of terms appearing verbatim
    "title": 1.5,      # IDF-weighted fraction of query terms found in title
    "tag": 1.0,        # IDF-weighted fraction of query terms matching a tag
    "coverage": 1.5,   # IDF-weighted fraction present in title+tags+headings+body
    "entity": 1.5,     # a rare (<=ENTITY_MAX_DF_RATIO) ASCII term is a word in title / exact tag
    "dense": 0.2,      # cosine similarity from local nomic-embed-text (optional route)
}
# Synonym expansion terms count half as much as the user's own terms in ranking.
EXPANSION_WEIGHT = 0.5

# Corpus document frequency -> IDF: idf(t) = ln((N + 1) / (df(t) + IDF_SMOOTH)).
IDF_SMOOTH = 0.5
# Rare ASCII terms (df <= N * ratio) can trigger the entity signal.
ENTITY_MAX_DF_RATIO = 0.25

# Answer-evidence gate (full mode only): drop a candidate unless the query has no
# informative terms (short/generic queries pass through) or the candidate matches at
# least one informative term — cheap lexical guard against no-answer false hits.
# An informative term has idf >= EVIDENCE_IDF (roughly df <= N/6); 2-char terms need
# EVIDENCE_SHORT_IDF (very rare) to count on their own.
EVIDENCE_IDF = 1.8
EVIDENCE_SHORT_IDF = 3.0

# Status weighting: active up-weighted, draft down-weighted, others neutral.
STATUS_WEIGHTS = {
    "active": 1.10,
    "reference": 1.00,
    "frozen": 1.00,
    "done": 1.00,
    "draft": 0.80,
}
STATUS_DEFAULT_WEIGHT = 0.95

# Results below this score are dropped (helps reject unanswerable queries).
# Recalibrated on golden-v2 dev after IDF-weighted scoring (lowest dev true answer ~1.07).
MIN_SCORE = 0.9

# Dense semantic recall via local Ollama embeddings (optional, best-effort).
# When doc vectors exist and Ollama is reachable, search adds a `dense` route and
# a cosine-similarity signal (0 at/below DENSE_FLOOR, 1 at cosine=1).
DENSE_ENABLED = True
DENSE_FLOOR = float(os.environ.get("KB_DENSE_FLOOR", "0.45"))
# Characters of body text embedded per document (nomic-embed-text ctx is 2048).
DENSE_TEXT_CHARS = 1100
# A dense-recall candidate may bypass the lexical evidence gate when its cosine is
# at least this value (disabled when >1.0). Tune on golden-v2 dev only.
DENSE_EVIDENCE_COS = float(os.environ.get("KB_DENSE_EVIDENCE_COS", "1.1"))
# Weight of the cosine signal in the final score (see SCORE_WEIGHTS["dense"]).
DENSE_WEIGHT = float(os.environ.get("KB_DENSE_WEIGHT", "0.2"))

# Optional small-model reranking (qwen2.5:7b-instruct via Ollama). Off by default;
# enable with search(..., rerank=True) / CLI --rerank. Only the top N candidates
# are scored; results are reordered by rerank score then lexical score.
RERANK_TOP_N = 8
RERANK_MIN_SCORE = 2  # 0-3 relevance; candidates below this are dropped (tune on dev)

# Near-duplicate folding: candidates with the same normalized title are folded
# only if their 3-gram Jaccard similarity >= this threshold.
DUP_JACCARD = 0.75

# Directories/files under knowledge/ that never enter the index.
EXCLUDED_DIRS = {"inbox"}
EXCLUDED_NAME_PREFIXES = ("_",)

# Frontmatter fields required for a "complete" header (completeness metric).
REQUIRED_FM_FIELDS = ("title", "type", "status", "domain", "tags", "updated", "source")

# Controlled-tag prefix namespaces (valid even when not listed verbatim in vocab).
TAG_PREFIX_NAMESPACES = ("skill/", "domain/")

# Synonym groups: if any member appears in a query, the other members are added
# as expansion terms (matched against title/tags/body).  Keep lowercase.
SYNONYM_GROUPS = [
    ["b站", "bilibili", "哔哩哔哩"],
    ["飞书", "feishu"],
    ["饲养员", "饲主"],
    ["考卷", "评测", "eval", "evals"],
    ["图证", "截图", "evidence"],
    ["档案馆", "evidence"],
    ["研究所", "scoreboard", "成绩单"],
    ["工厂", "sop", "流水线"],
    ["工作台", "workbench"],
    ["虚拟主播", "虚拟up主", "虚拟up", "vup"],
    ["圈层语言", "说话方式"],
    ["人设", "角色卡", "persona"],
    ["直播", "首播", "live"],
    ["通知", "通知队列", "notify"],
    ["声线", "声音", "voice"],
    ["智能体", "agent"],
    ["论文", "paper"],
]

# 语音输入常见同音词纠错（STT 误识别 -> 正确词）。只做「错误写法 -> 正确写法」的替换；
# 短语级映射优先，避免误伤正常词汇（如住持/会流/所引等只绑定具体上下文）。
STT_HOMOPHONE_FIXES = {
    "费书": "飞书", "飞输": "飞书", "知识裤": "知识库",
    "简索": "检索", "捡索": "检索", "减索": "检索",
    "脚色卡": "角色卡", "烤卷": "考卷", "克龙": "克隆",
    # 注意：不收录「直博→直播」这类本身是合法词的映射，会在无答案题上造成误命中
    "结图": "截图", "带理服务器": "代理服务器",
    "小红输": "小红书", "斗音": "抖音", "剪印": "剪映",
    "字慕": "字幕", "口波": "口播", "工作抬": "工作台",
    "通知对列": "通知队列", "智能题": "智能体", "论问": "论文",
    "威信": "微信", "平测": "评测", "重拍": "重排", "向亮": "向量",
    "照回": "召回", "图普": "图谱", "圈层语音": "圈层语言",
    "养耗": "养号", "选题词": "选题池", "分境": "分镜", "提示辞": "提示词",
    "蒸流": "蒸馏", "基县": "基线", "运营手侧": "运营手册", "手侧": "手册",
    "悬浮窗自动画": "悬浮窗自动化", "纸骗人": "纸片人", "live2d 住持": "live2d 主持",
    "寻检": "巡检", "资产裤": "资产库", "砖家": "专家", "百宝输": "百宝书",
    "开源设区": "开源社区", "流水现": "流水线", "数据会流": "数据回流",
    "周爆": "周报", "如职": "入职", "分玉": "分域", "负反溃": "负反馈",
    "充电专署": "充电专属", "生线": "声线", "车线": "声线",
}

# Query cleanup: multi-char question/function words are removed before splitting;
# single-char particles split chunks.  (Query text is NFKC-normalized + lowercased.)
STOPWORDS = [
    "为什么", "怎么样", "有没有", "是不是", "是什么", "有哪些", "怎么做", "怎么弄",
    "怎么办", "可不可以", "能不能", "请问", "一下", "什么", "怎么", "怎样", "如何",
    "哪些", "哪个", "哪里", "哪里", "多少", "是否", "我们", "你们", "他们", "这个",
    "那个", "这些", "那些", "可以", "需要", "应该", "关于", "以及", "或者",
    # Colloquial fillers from real-session questions (v2 dev); they only add noise tokens.
    "哪份", "哪种", "为什么", "为啥", "要不要", "会不会", "所有", "没有", "一个", "一些",
    "大家", "平时", "一般", "直接", "自己", "还是", "的话", "的时候", "之类", "区别",
    "分别", "排查", "解决", "处理", "回事", "三类",
]
STOP_CHARS = "的了吗呢啊呀是在和与及或要会能就都也把被给对从到为以之于而但且等个中里上下"


@dataclass(frozen=True)
class Paths:
    root: Path
    knowledge: Path
    index: Path
    golden: Path
    vocab: Path

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()


def resolve_paths(root: str | Path | None = None, index: str | Path | None = None,
                  golden: str | Path | None = None, vocab: str | Path | None = None) -> Paths:
    root_path = Path(root or os.environ.get("WB_REPO") or REPO_DEFAULT).expanduser().resolve()
    knowledge = root_path / "knowledge"
    if index is not None:
        index_path = Path(index).expanduser()
    else:
        env_index = os.environ.get("KB_INDEX_PATH")
        index_path = Path(env_index).expanduser() if env_index else root_path / ".agent/data/index/knowledge.db"
    if not index_path.is_absolute():
        index_path = (root_path / index_path).resolve()
    eval_dir = knowledge / "rubrics" / "retrieval-eval"
    golden_path = Path(golden).expanduser() if golden else eval_dir / "golden.json"
    vocab_path = Path(vocab).expanduser() if vocab else eval_dir / "tag-vocabulary.json"
    return Paths(root=root_path, knowledge=knowledge, index=index_path,
                 golden=golden_path, vocab=vocab_path)
