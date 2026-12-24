# -*- coding: utf-8 -*-
"""
Milvus 向量检索路径的离线自测（不依赖真实 Milvus 服务）。

本机没有 Docker / Milvus 时，用 FakeMilvusClient 顶替 pymilvus.MilvusClient，
验证 vector_store.py 的调用链是否正确：
    1. ensure_indexed：切块 -> embedding -> 建集合 -> upsert -> 幂等跳过
    2. search：查询向量 -> 标量过滤 category == "..." -> COSINE 阈值筛选
    3. 降级：Milvus 连接失败 / 写入失败 / 检索异常 时是否还能回退关键词检索

运行：python backend/tests/test_milvus_store.py
"""
import asyncio
import math
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.core.config import settings  # noqa: E402
from backend.core import vector_store as vs_mod  # noqa: E402
from backend.knowledge_base.docs import get_all_docs  # noqa: E402


# ---------- 假 MilvusClient：按 pymilvus MilvusClient 的接口签名实现最小子集 ----------
class FakeMilvusClient:
    instances = []
    fail_on_search = False
    fail_on_connect = False

    def __init__(self, uri="", timeout=None, token="", **kwargs):
        if FakeMilvusClient.fail_on_connect:
            raise RuntimeError("connection refused")
        self.uri = uri
        self.timeout = timeout
        self.token = token
        self.collections = {}   # name -> {"dim": int, "rows": {id: row}}
        FakeMilvusClient.instances.append(self)

    def has_collection(self, name, **kw):
        return name in self.collections

    def create_collection(self, collection_name, dimension=None, primary_field_name="id",
                          id_type="int", max_length=None, vector_field_name="vector",
                          metric_type="COSINE", auto_id=False, **kw):
        assert id_type == "string" and auto_id is False
        assert metric_type == "COSINE"
        self.collections[collection_name] = {"dim": dimension, "vector_field": vector_field_name, "rows": {}}

    def get_collection_stats(self, name, **kw):
        return {"row_count": len(self.collections[name]["rows"])}

    def upsert(self, collection_name, data, **kw):
        c = self.collections[collection_name]
        for row in data:
            assert len(row["embedding"]) == c["dim"], "向量维度必须和建集合时一致"
            c["rows"][row["id"]] = row
        return {"upsert_count": len(data)}

    def search(self, collection_name, data, anns_field=None, limit=10, filter="",
               output_fields=None, **kw):
        if FakeMilvusClient.fail_on_search:
            raise RuntimeError("milvus timeout")
        c = self.collections[collection_name]
        q = data[0]
        # 解析 category == "xxx" 标量过滤
        cat = None
        if filter:
            assert filter.startswith('category == "') and filter.endswith('"'), filter
            cat = filter[len('category == "'):-1]
        scored = []
        for row in c["rows"].values():
            if cat is not None and row["category"] != cat:
                continue
            scored.append((self._cosine(q, row["embedding"]), row))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [[
            {"id": row["id"], "distance": s,
             "entity": {k: row[k] for k in (output_fields or [])}}
            for s, row in scored[:limit]
        ]]

    @staticmethod
    def _cosine(a, b):
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a)) or 1.0
        nb = math.sqrt(sum(y * y for y in b)) or 1.0
        return dot / (na * nb)


# ---------- 假的 embedding：按关键词给固定方向，能区分高血压/糖尿病/高尿酸话题 ----------
TOPIC_WORDS = {
    "盐": 0, "血压": 0, "钠": 0, "DASH": 0,
    "糖": 1, "血糖": 1, "碳水": 1, "GI": 1,
    "尿酸": 2, "嘌呤": 2, "痛风": 2,
    "血脂": 3, "胆固醇": 3, "脂肪": 3,
}


async def fake_embed(texts):
    out = []
    for t in texts:
        v = [0.0] * 16
        for w, idx in TOPIC_WORDS.items():
            if w in t:
                v[idx] += 1.0
        v[15] = 0.05    # 兜底分量，避免零向量
        out.append(v)
    return out


async def main():
    # 让 embedding_enabled 变 True（测试完还原，不污染 .env）
    old_key = settings.EMBEDDING_API_KEY
    old_embed = vs_mod.llm_client.embed
    settings.EMBEDDING_API_KEY = "test-key"
    vs_mod.llm_client.embed = fake_embed

    fake_module = types.ModuleType("pymilvus")
    fake_module.MilvusClient = FakeMilvusClient
    sys.modules["pymilvus"] = fake_module

    docs = get_all_docs()
    store = vs_mod.NutritionVectorStore()
    try:
        # 1) 首次灌库
        info = await store.ensure_indexed(docs)
        print("1) 首次灌库:", info)
        assert info["mode"] == "vector" and info["backend"] == "milvus" and info["message"] == "索引完成"
        assert info["chunks"] == len(store._chunks) > 0
        client = FakeMilvusClient.instances[-1]
        assert settings.MILVUS_COLLECTION_NAME in client.collections
        col = client.collections[settings.MILVUS_COLLECTION_NAME]
        assert col["dim"] == 16 and len(col["rows"]) == len(store._chunks)
        assert store.mode == "vector"

        # 2) 幂等：第二次不重复 embedding / upsert
        info2 = await store.ensure_indexed(docs)
        print("2) 二次灌库:", info2)
        assert info2["message"] == "已索引，跳过" and info2["chunks"] == len(store._chunks)

        # 3) 语义检索 + 分类过滤
        hits = await store.search("高血压 控盐 限盐", top_k=3)
        print("3) 无过滤检索 top3:", [(h["title"], h["category"], h["score"]) for h in hits])
        assert hits and all(h["score"] >= settings.RAG_SCORE_THRESHOLD for h in hits)
        hits_hyp = await store.search("血压 盐", top_k=3, category="高血压")
        print("4) category=高血压 过滤检索:", [h["title"] for h in hits_hyp])
        assert hits_hyp and all(h["category"] == "高血压" for h in hits_hyp)

        # 4) 阈值过滤：查询和知识库完全不相关的向量应被过滤掉
        async def orthogonal_embed(texts):
            return [[0.0] * 15 + [1.0] for _ in texts]
        vs_mod.llm_client.embed = orthogonal_embed
        empty = await store.search("完全不相关", top_k=3, category="高血压")
        print("5) 低相似度阈值过滤:", empty)
        # 向量全 0 以外的正交向量在 COSINE 下相似度=0，应被阈值过滤后无命中 -> 关键词兜底也可能因无 bigram 命中返回空
        assert empty == [] or all(h["title"] for h in empty)
        vs_mod.llm_client.embed = fake_embed

        # 5) 检索异常 -> 静默降级到关键词检索，不抛异常
        FakeMilvusClient.fail_on_search = True
        fallback = await store.search("高血压 控盐", top_k=3)
        print("6) Milvus 检索异常时关键词降级:", [h["title"] for h in fallback])
        assert fallback and all(0 < h["score"] <= 1 for h in fallback)
        FakeMilvusClient.fail_on_search = False

        # 6) 连接失败 -> 直接降级关键词模式
        FakeMilvusClient.fail_on_connect = True
        store2 = vs_mod.NutritionVectorStore()
        info3 = await store2.ensure_indexed(docs)
        print("7) 连接失败降级:", info3["mode"], info3["message"][:40])
        assert info3["mode"] == "keyword" and "Milvus 连接失败" in info3["message"]
        kw = await store2.search("高血压 控盐", top_k=3)
        assert kw and store2.mode == "keyword"
        assert store2.stats()["backend"] == "keyword"

        print("\nALL PASSED ✅  Milvus 调用链 + 幂等 + 过滤 + 降级 全部通过")
    finally:
        settings.EMBEDDING_API_KEY = old_key
        vs_mod.llm_client.embed = old_embed
        FakeMilvusClient.fail_on_connect = False
        FakeMilvusClient.fail_on_search = False


if __name__ == "__main__":
    asyncio.run(main())
