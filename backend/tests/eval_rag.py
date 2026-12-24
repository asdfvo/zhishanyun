# -*- coding: utf-8 -*-
"""检索层召回评估（30 题）。

为什么单独评检索：
    RAG 出问题，八成不是模型不会答，是没把对的那一条捞上来。检索和生成必须
    分开量，否则"答错了"到底是没找到还是没照材料写，永远说不清。

评什么：
    1. 命中率 hit@1 / hit@3 / hit@5 —— 期望条款有没有进前 k 条
    2. MRR —— 期望条款排在第几，越靠前越好（只排第一没用，但排第五和排第一差别很大）
    3. 病种纯度 —— 带病种的问题，前 5 条里属于该病种（或通用的食材/总则）的比例

怎么跑：
    cd D:/aiwork/ai-nutritionist-agent
    D:/conda_envs/rag_langchain/python.exe -m backend.tests.eval_rag

注意：
    没配 EMBEDDING_API_KEY 时走的是中文 bigram 关键词降级路径，指标会低于向量路径。
    脚本会把当前模式打出来，报数的时候必须连模式一起报，否则不可比。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.core.rag import retrieve_knowledge  # noqa: E402
from backend.core.vector_store import vector_store  # noqa: E402
from backend.knowledge_base.docs import get_all_docs  # noqa: E402

# (问题, 病种 key 或空, 期望命中的文档标题, 期望所属分类集合)
# 分类集合用于算"病种纯度"：通用问题不过滤，病种问题只认该病种 + 通用类。
CASES: list[tuple[str, str, str, set[str]]] = [
    ("每天吃几餐合适，热量怎么分到三餐", "", "每日餐次与热量分配", set()),
    ("三大营养素供能比例应该是多少", "", "三大宏量营养素的供能比例", set()),
    ("平衡膳食的基本准则有哪些", "", "平衡膳食的八条基本准则", set()),
    ("糖尿病主食总量怎么控制", "diabetes", "糖尿病的碳水化合物总量控制原则", {"糖尿病", "总则", "食材"}),
    ("升糖指数和升糖负荷有什么区别", "diabetes", "升糖指数GI与升糖负荷GL的区别", {"糖尿病", "总则", "食材"}),
    ("糖尿病前期还能逆转吗", "diabetes", "糖尿病前期是可以逆转的窗口期", {"糖尿病", "总则", "食材"}),
    ("糖尿病人蛋白质和脂肪怎么选", "diabetes", "糖尿病患者的蛋白质与脂肪选择", {"糖尿病", "总则", "食材"}),
    ("DASH 饮食为什么能降压", "hypertension", "DASH饮食：被验证的降压饮食模式", {"高血压", "总则", "食材"}),
    ("隐形盐都藏在哪些食物里", "hypertension", "隐形盐：比炒菜放盐更可怕的钠来源", {"高血压", "总则", "食材"}),
    ("高血压要不要减重，能不能喝酒", "hypertension", "高血压的体重管理与限酒", {"高血压", "总则", "食材"}),
    ("怎么降低低密度脂蛋白", "hyperlipidemia", "降LDL的饮食四大抓手", {"高血脂", "总则", "食材"}),
    ("甘油三酯高是先戒酒还是先戒油", "hyperlipidemia", "甘油三酯高：先戒酒和糖，而不是戒油", {"高血脂", "总则", "食材"}),
    ("血脂异常哪些食物要少吃", "hyperlipidemia", "血脂异常的食物红绿灯", {"高血脂", "总则", "食材"}),
    ("高尿酸哪些食物嘌呤高", "hyperuricemia", "高尿酸血症的嘌呤分级与食物选择", {"高尿酸", "总则", "食材"}),
    ("痛风为什么要多喝水，果糖有什么问题", "hyperuricemia", "痛风的饮水与果糖陷阱", {"高尿酸", "总则", "食材"}),
    ("痛风发作期和缓解期吃法一样吗", "hyperuricemia", "痛风急性期与缓解期的饮食差异", {"高尿酸", "总则", "食材"}),
    ("脂肪肝饮食怎么干预", "fatty_liver", "非酒精性脂肪肝的饮食干预", {"脂肪肝", "总则", "食材"}),
    ("减重的热量缺口要多大，一周瘦多少合适", "obesity", "科学减重的热量缺口与速度", {"减重", "总则", "食材"}),
    ("怎么吃更扛饿", "obesity", "提高饱腹感的实用技巧", {"减重", "总则", "食材"}),
    ("减肥到了平台期怎么办", "obesity", "减重平台期的成因与突破", {"减重", "总则", "食材"}),
    ("缺铁性贫血吃什么补铁", "anemia", "缺铁性贫血的饮食补铁策略", {"贫血", "总则", "食材"}),
    ("主食怎么从精白米面换成全谷", "", "主食的选择：从精白到全谷", set()),
    ("蒸煮炒炸对热量影响大吗", "", "烹调方式对营养与热量的影响", set()),
    ("优质蛋白从哪些食物来，怎么搭配", "", "优质蛋白的来源与搭配", set()),
    ("脂肪都是坏的吗，脂肪酸怎么分类", "", "脂肪不是敌人：认识脂肪酸构成", set()),
    ("每天吃多少蔬菜水果，颜色要怎么搭", "", "蔬菜水果的摄入量与颜色法则", set()),
    ("不吃晚饭能减肥吗", "", "常见营养误区：不吃晚饭能减肥吗", set()),
    ("零脂肪食品是不是更健康", "", "常见营养误区：零脂肪食品更健康吗", set()),
    ("保健品能代替吃饭吗", "", "常见营养误区：保健品能替代食物吗", set()),
    ("高血压又有糖尿病，盐和碳水都要控怎么办", "hypertension", "DASH饮食：被验证的降压饮食模式", {"高血压", "糖尿病", "总则", "食材"}),
]


def mrr_of(rank: int | None) -> float:
    """命中排名的倒数：第 1 名 1.0，第 2 名 0.5，第 5 名 0.2，没命中 0。"""
    return 0.0 if not rank else 1.0 / rank


async def run() -> dict:
    docs = get_all_docs()
    info = await vector_store.ensure_indexed(docs)
    print(f"索引进度：{info}")
    print(f"检索模式：{vector_store.mode}\n")

    hit1 = hit3 = hit5 = 0
    mrr_sum = 0.0
    purity_sum, purity_n = 0.0, 0
    rows = []

    for question, cond, expect_title, allowed in CASES:
        got = await retrieve_knowledge([cond] if cond else [], extra_query=question, top_k=5)
        titles = [d.get("title", "") for d in got]
        rank = titles.index(expect_title) + 1 if expect_title in titles else None

        hit1 += 1 if rank == 1 else 0
        hit3 += 1 if rank and rank <= 3 else 0
        hit5 += 1 if rank else 0
        mrr_sum += mrr_of(rank)

        purity = None
        if allowed:
            ok = sum(1 for d in got if d.get("category") in allowed)
            purity = ok / len(got) if got else 0.0
            purity_sum += purity
            purity_n += 1

        rows.append((question, cond or "-", expect_title, rank, purity))

    n = len(CASES)
    print(f"{'问题':<26} {'病种':<12} {'期望条款':<24} {'排名':<4} 纯度")
    print("-" * 100)
    for q, cond, title, rank, purity in rows:
        r = str(rank) if rank else "未命中"
        p = f"{purity:.0%}" if purity is not None else "-"
        print(f"{q[:24]:<26} {cond:<12} {title[:22]:<24} {r:<4} {p}")

    print("-" * 100)
    print(f"题数 {n}")
    print(f"hit@1 {hit1}/{n} = {hit1 / n:.1%}")
    print(f"hit@3 {hit3}/{n} = {hit3 / n:.1%}")
    print(f"hit@5 {hit5}/{n} = {hit5 / n:.1%}")
    print(f"MRR   {mrr_sum / n:.3f}")
    if purity_n:
        print(f"病种纯度@5（{purity_n} 道病种题） {purity_sum / purity_n:.1%}")

    return {"n": n, "hit1": hit1 / n, "hit3": hit3 / n, "hit5": hit5 / n,
            "mrr": mrr_sum / n, "purity": (purity_sum / purity_n) if purity_n else None}


if __name__ == "__main__":
    asyncio.run(run())
