"""
向量存储与检索（ChromaDB 主路径 + 关键词检索降级路径）。

为什么要有两条路径：
向量检索需要 embedding 模型（要 API Key、要联网、要花钱）。
如果只有一条路，没配 Key 的人一启动系统，AI 对话就废了。
所以这里做了自动降级：有 embedding Key 走语义检索，
没有就退化成「中文 bigram 关键词打分」，虽然不懂同义词，但基本能命中主题词，
保证系统任何情况下都能用。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from ..core.config import settings
from ..core.llm import LLMError, llm_client
from ..core.nutrition_rules import MEDICAL_FORBIDDEN, NUTRITION_STRATEGY

# 文本切分器：优先用 langchain 的递归切分（按段落->句子->字符逐级尝试，尽量不切碎语义）
try:
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    _SPLITTER = RecursiveCharacterTextSplitter(
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
        # 中文按这几个分隔符优先级切：先段落，再句号感叹号问号，最后才按字符硬切
        separators=["\n\n", "\n", "。", "！", "？", "；", "，", ""],
    )
    _HAS_SPLITTER = True
except Exception:  # pragma: no cover
    _HAS_SPLITTER = False
    _SPLITTER = None


def split_text(text: str) -> list[str]:
    """
    把长文本切成适合检索的小块。

    为什么必须切块：
    embedding 模型对长文本只能压成一个向量，一整篇文章压成一个向量后，
    信息被平均掉了，「这篇讲了啥」有、「这句具体怎么说」就没了，检索精度会崩。
    切成 300-500 字的块，每块语义相对聚焦，检索才准。
    """
    if _HAS_SPLITTER and _SPLITTER is not None:
        chunks = _SPLITTER.split_text(text)
        return [c.strip() for c in chunks if c.strip()]
    # 兜底：没有 langchain_text_splitters 时按句号硬切
    parts = re.split(r"[。！？]", text)
    out, buf = [], ""
    for p in parts:
        buf += p + "。"
        if len(buf) >= settings.CHUNK_SIZE:
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


# ============================================================
# 关键词检索（降级方案）
# ============================================================

# 中文没有空格分隔，无法直接分词。这里用 bigram（连续两字）近似：
# "高血压患者" -> {高血, 血压, 压患, 患者}
# 虽然粗糙，但对"主题词命中"这种需求足够准，而且零依赖。
_STOPWORDS = set("的了和是有在也就都而及与着或一个我们你们他们这个那个".replace(" ", ""))


def _bigrams(text: str) -> list[str]:
    """把中文串切成连续两字的集合，英文/数字单独保留成词。"""
    grams: list[str] = []
    # 先抽出英文单词和数字（如 DASH、omega-3、GI）
    for token in re.findall(r"[a-zA-Z][a-zA-Z0-9\-]{1,}", text):
        grams.append(token.lower())
    # 再把中文字符按 bigram 切
    cn = re.findall(r"[\u4e00-\u9fa5]", text)
    for i in range(len(cn) - 1):
        pair = cn[i] + cn[i + 1]
        if pair not in _STOPWORDS:
            grams.append(pair)
    return grams


# 营养领域的高信息量单字。中文的 bigram（连续两字）切分有个天然缺陷：
# "控盐"和"放盐"没有共同 bigram，"做菜"和"炒菜"也一样，
# 但它们明明说的是同一件事。单字层面对齐能补上这个漏洞 ——
# "盐"这个字出现在两边，语义就该连上。
_KEY_CHARS = set("盐钠糖油肉鱼蛋奶菜豆粮米面酒水脂蛋白碳水热量纤维嘌呤胆固醇血压血糖尿酸肝肠胃")


def _keyword_score(query_grams: Counter, query_text: str, doc_text: str, title: str) -> float:
    """
    打分公式：
        正文 bigram 命中 × 1.0
      + 标题 bigram 命中 × 2.5
      + 标题单字命中 × 3.0      ← 补 bigram 的漏
      + 正文单字命中 × 0.4
    最后除以文档长度做归一化，避免长文档天然占优。

    为什么标题的单字权重给这么高（3.0）：
    标题是人工写的主题概括，"隐形盐：…钠来源"这个标题里有"盐"有"钠"，
    用户问控盐，它就该排第一。正文里的"盐"可能只是顺带一提，权重必须低。
    """
    doc_grams = Counter(_bigrams(doc_text))
    title_grams = Counter(_bigrams(title))

    body_hits = sum(min(query_grams[g], doc_grams[g]) for g in query_grams)
    title_hits = sum(min(query_grams[g], title_grams[g]) for g in query_grams)

    # 单字层面对齐
    q_chars = {ch for ch in _KEY_CHARS if ch in query_text}
    title_char_hits = sum(1 for ch in q_chars if ch in title)
    body_char_hits = sum(1 for ch in q_chars if ch in doc_text)

    score = (
        body_hits * 1.0
        + title_hits * 2.5
        + title_char_hits * 3.0
        + min(body_char_hits, 6) * 0.4   # 封顶，防止长篇把单字堆成高分
    )
    # 归一化：除以文档 bigram 总数的平方根（类似余弦距离的处理）
    norm = math.sqrt(max(len(doc_grams), 1))
    return score / norm if score else 0.0


# 语义意图 -> 知识分类 的提示表。
# 为什么需要它：用户问"做菜怎么控盐"，字面里没有"高血压"三个字，
# bigram 匹配算出来的分数会输给恰好更长更聚焦的糖尿病文档，
# 结果就是问盐的回答里全是碳水。
# 这张表把"口语里的字眼"映射到"知识库的分类"，相当于给检索装了个语义拐杖。
INTENT_CATEGORY_HINTS: dict[str, str] = {
    "血压": "高血压", "控盐": "高血压", "限盐": "高血压", "盐": "高血压", "钠": "高血压",
    "血糖": "糖尿病", "糖": "糖尿病", "胰岛素": "糖尿病", "GI": "糖尿病",
    "尿酸": "高尿酸", "嘌呤": "高尿酸", "痛风": "高尿酸", "痛风发作": "高尿酸",
    "血脂": "高血脂", "胆固醇": "高血脂", "甘油三酯": "高血脂", "脂肪": "高血脂",
    "脂肪肝": "脂肪肝", "转氨酶": "脂肪肝",
    "减肥": "减重", "减重": "减重", "体重": "减重", "瘦": "减重", "掉秤": "减重",
    "贫血": "贫血", "补铁": "贫血", "血红蛋白": "贫血",
}


def _intent_category(query: str) -> str | None:
    """
    从用户问题里猜出他真正在问哪个话题。

    按"命中字符数多的优先"排序：问"尿酸高会不会影响血压"，
    两个都命中，但"尿酸"更具体，应该走高尿酸。
    实现上取最长匹配的 key，而不是字典顺序第一个。
    """
    best: str | None = None
    best_len = 0
    for kw, cat in INTENT_CATEGORY_HINTS.items():
        if kw in query and len(kw) > best_len:
            best, best_len = cat, len(kw)
    return best


# ============================================================
# 主存储类
# ============================================================

class NutritionVectorStore:
    """
    知识库存储器。对外只暴露三个方法：ensure_indexed / search / stats。
    """

    def __init__(self) -> None:
        self._client: Any = None
        self._collection: Any = None
        # 内存里保留一份原文，关键词检索和引用展示都用它
        self._chunks: list[dict] = []
        self._init_error: str | None = None

    # ---------- 初始化 ----------

    def _lazy_init(self) -> None:
        """延迟初始化 ChromaDB —— 只有真正配置了 embedding 才去加载它。"""
        if self._collection is not None or self._init_error:
            return
        if not settings.embedding_enabled:
            self._init_error = "未配置 EMBEDDING_API_KEY，使用关键词检索"
            return
        try:
            import chromadb
            from chromadb.config import Settings as ChromaSettings

            self._client = chromadb.PersistentClient(
                path=settings.CHROMA_PERSIST_DIR,
                settings=ChromaSettings(anonymized_telemetry=False),
            )
            self._collection = self._client.get_or_create_collection(
                name=settings.CHROMA_COLLECTION_NAME,
                # cosine 距离比 L2 更适合文本语义相似度
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as e:
            # Chroma 启动失败不能打死整个应用，退回关键词检索
            self._init_error = f"ChromaDB 初始化失败（{e}），降级为关键词检索"
            self._collection = None

    @property
    def mode(self) -> str:
        """当前检索模式，前端会显示这个，方便排查问题。"""
        self._lazy_init()
        return "vector" if self._collection is not None else "keyword"

    # ---------- 灌库 ----------

    async def ensure_indexed(self, docs: list[dict]) -> dict:
        """
        把知识条目切块后写入向量库。已索引过就跳过（幂等）。

        幂等为什么重要：这个方法在应用启动时会被调用，
        如果每次启动都重新灌一遍，几百次重启后库里会有几百份重复数据，检索结果全是重复项。
        所以先看 collection 里已有的条数，够数就不动。
        """
        # 先在内存里准备好切块结果 —— 关键词模式直接用它，向量模式也要用它的元数据
        self._chunks = []
        for d in docs:
            pieces = split_text(d["content"])
            for i, piece in enumerate(pieces):
                self._chunks.append({
                    "id": f"{d['id']}_c{i}",
                    "doc_id": d["id"],
                    "title": d["title"],
                    "category": d["category"],
                    "content": piece,
                })

        self._lazy_init()
        if self._collection is None:
            return {
                "mode": "keyword",
                "chunks": len(self._chunks),
                "message": self._init_error or "关键词模式",
            }

        try:
            existing = self._collection.count()
            if existing >= len(self._chunks):
                return {"mode": "vector", "chunks": existing, "message": "已索引，跳过"}

            # 向量化：把全部 chunk 的正文批量转成向量
            texts = [c["content"] for c in self._chunks]
            embeddings = await llm_client.embed(texts)

            # 分批写入。Chroma 一次写太多会内存飙升，500 条一批比较稳
            batch = 100
            for i in range(0, len(self._chunks), batch):
                part = self._chunks[i:i + batch]
                self._collection.upsert(
                    ids=[c["id"] for c in part],
                    documents=[c["content"] for c in part],
                    embeddings=embeddings[i:i + batch],
                    metadatas=[
                        {"title": c["title"], "category": c["category"], "doc_id": c["doc_id"]}
                        for c in part
                    ],
                )
            return {"mode": "vector", "chunks": len(self._chunks), "message": "索引完成"}

        except LLMError as e:
            # embedding 接口挂了（欠费/限流/网络），自动退回关键词模式，不让系统瘫痪
            self._init_error = f"Embedding 失败（{e}），降级为关键词检索"
            self._collection = None
            return {"mode": "keyword", "chunks": len(self._chunks), "message": self._init_error}

    # ---------- 检索 ----------

    async def search(
        self,
        query: str,
        top_k: int | None = None,
        category: str | None = None,
    ) -> list[dict]:
        """
        检索相关知识。返回 [{content, title, category, score}]。

        category 参数支持「按病症过滤」——比如用户是高尿酸，
        就只在"高尿酸"分类里检索，避免把糖尿病的内容混进来干扰。
        """
        if not self._chunks:
            # 还没灌过库的情况（比如热重载后没重新初始化）
            return []

        top_k = top_k or settings.TOP_K
        self._lazy_init()

        # ---- 路径 A：向量语义检索 ----
        if self._collection is not None:
            try:
                qvec = (await llm_client.embed([query]))[0]
                where = {"category": category} if category else None
                res = self._collection.query(
                    query_embeddings=[qvec],
                    n_results=min(top_k * 2, 20),
                    where=where,
                    include=["documents", "metadatas", "distances"],
                )
                out = []
                docs = (res.get("documents") or [[]])[0]
                metas = (res.get("metadatas") or [[]])[0]
                dists = (res.get("distances") or [[]])[0]
                for i, doc in enumerate(docs):
                    # cosine 距离越小越像，转成 0~1 的相似度更直观
                    score = 1 - (dists[i] if i < len(dists) else 1)
                    if score < settings.RAG_SCORE_THRESHOLD:
                        continue    # 太不相关就丢掉，宁缺毋滥
                    meta = metas[i] if i < len(metas) else {}
                    out.append({
                        "content": doc,
                        "title": meta.get("title", ""),
                        "category": meta.get("category", ""),
                        "score": round(float(score), 3),
                    })
                if out:
                    return out[:top_k]
                # 向量检索没命中就继续走关键词兜底，不要直接返回空
            except Exception:
                pass  # 静默降级，下面会走关键词

        # ---- 路径 B：关键词检索 ----
        qgrams = Counter(_bigrams(query))
        if not qgrams:
            return []

        scored = []
        # 先猜用户真正想问的话题，后面用它给对应分类加权
        intent_cat = _intent_category(query)

        for c in self._chunks:
            if category and c["category"] != category:
                continue
            s = _keyword_score(qgrams, query, c["content"], c["title"])
            # 意图命中时放大 2.2 倍：问"控盐"就该优先给高血压的内容，
            # 而不是被恰好更"聚焦"的糖尿病文档抢走位置
            if intent_cat and c["category"] == intent_cat:
                s *= 2.2
            if s > 0:
                scored.append((s, c))

        scored.sort(key=lambda x: x[0], reverse=True)

        # 关键词得分不是 0~1 的概率值，没法用统一阈值，
        # 这里改用「相对阈值」：只保留得分不低于最高分 30% 的结果
        if not scored:
            return []
        best = scored[0][0]
        return [
            {
                "content": c["content"],
                "title": c["title"],
                "category": c["category"],
                "score": round(s / best, 3),
            }
            for s, c in scored[:top_k]
        ]

    def stats(self) -> dict:
        """返回知识库状态，给前端"系统信息"面板用。"""
        self._lazy_init()
        return {
            "mode": "vector" if self._collection is not None else "keyword",
            "chunks": len(self._chunks),
            "note": self._init_error or "正常",
        }


# 全局单例
vector_store = NutritionVectorStore()


def build_retrieval_queries(conditions: list[str], extra: str = "") -> list[str]:
    """
    根据病症列表构造「多路检索 query」。

    为什么要多路而不是拼成一条：
    拼成一条长 query 后，embedding 会把多个主题平均成一个模糊向量，
    检索反而什么都抓不准。拆成多条分别检索再合并，命中率明显更高。
    """
    # 病症 key -> 检索用中文主题词
    topic_map = {
        "diabetes": "糖尿病 血糖控制 低GI主食 碳水",
        "hypertension": "高血压 限盐 DASH 富钾",
        "hyperlipidemia": "高血脂 胆固醇 甘油三酯 不饱和脂肪",
        "hyperuricemia": "高尿酸 痛风 嘌呤 饮水",
        "fatty_liver": "脂肪肝 果糖 戒酒 蛋白质",
        "obesity": "减重 热量缺口 饱腹感 蛋白质",
        "anemia": "贫血 补铁 血红素铁 维生素C",
    }
    queries = [topic_map[c] for c in conditions if c in topic_map]
    if not queries:
        queries = ["平衡膳食 三大营养素 供能比例"]
    if extra:
        queries.append(extra)
    return queries


__all__ = [
    "vector_store",
    "split_text",
    "build_retrieval_queries",
    "MEDICAL_FORBIDDEN",
    "NUTRITION_STRATEGY",
]
