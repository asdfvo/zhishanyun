# -*- coding: utf-8 -*-
"""过敏原对抗用例（18 组）。

为什么要有这个文件：
    过敏原漏放是医疗场景的红线，靠"人工点一遍"不可复现，也没法证明改了之后
    没变差。这 18 组把"必须拦住"和"绝对不能误拦"两种情况固定下来，
    每次改同义词表或成分库都能一条命令回归。

怎么跑：
    cd D:/aiwork/ai-nutritionist-agent
    D:/conda_envs/rag_langchain/python.exe -m backend.tests.test_allergens

判读：
    漏放 = 应该拦住但没拦（安全事故，必须为 0）
    误杀 = 不该拦却拦了（体验事故，也必须为 0，否则用户会关掉整个功能）
    未知 = 走了通道 C（查不到成分即拦截），单独统计，不算漏放
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许直接以脚本方式运行（python backend/tests/test_allergens.py）
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.core.nutrition_rules import _check_safety  # noqa: E402

# ---------------------------------------------------------------
# 用例表：(用户填的过敏原, 菜名, 期望是否拦截, 这条在测什么)
#
# 菜名全部取自 knowledge_base/foods.py 的库内名称，除非注明；
# 因为库里没有的菜会走通道 C（未知即拦截），那测的就不是同义词展开了。
# ---------------------------------------------------------------
CASES: list[tuple[str, str, bool, str]] = [
    # ---- 必须拦住：12 组 ----
    ("鸡蛋", "番茄炒蛋", True, "模糊解析：库里写「番茄炒蛋（少油）」，模型只写「番茄炒蛋」"),
    ("鸡蛋", "蒸蛋羹", True, "精确命中：菜名里就是「蛋」不是「鸡蛋」"),
    ("鸡蛋", "苦瓜炒蛋", True, "精确命中：复合菜名，蛋在中间"),
    ("牛奶", "燕麦牛奶粥", True, "精确命中：一碗里同时含麸质和牛奶，只报牛奶"),
    ("麸质", "全麦馒头", True, "精确命中：名字里没有「麸质」，靠成分标记"),
    ("麸质", "荞麦面条", True, "精确命中：面食类，靠「面条」这一别名召回"),
    ("大豆", "无糖豆浆", True, "精确命中：豆浆不含「豆」字连写，靠别名"),
    ("坚果", "原味坚果", True, "精确命中：类别名与菜名一致"),
    ("鱼", "清蒸鲈鱼", True, "精确命中：单一鱼类"),
    ("虾", "白灼虾", True, "精确命中：单一甲壳类"),
    ("海鲜", "白灼虾", True, "类别展开：用户填「海鲜」，要能覆盖到「虾」"),
    ("海鲜", "清蒸鳕鱼", True, "类别展开：用户填「海鲜」，要能覆盖到「鱼」"),
    # ---- 绝对不能误拦：6 组 ----
    ("鸡蛋", "清炒菠菜", False, "纯蔬菜，不含蛋"),
    ("牛奶", "番茄炖牛腩", False, "经典陷阱：「牛腩」有「牛」但不是牛奶"),
    ("大豆", "蒜蓉西兰花", False, "纯蔬菜，不含豆制品"),
    ("海鲜", "青椒炒牛肉", False, "「牛肉」不是海鲜，别把陆地肉算进去"),
    ("麸质", "白米饭", False, "米饭不含麸质"),
    ("坚果", "紫甘蓝沙拉", False, "沙拉里没有坚果"),
]


def build_plan(dish: str) -> list[dict]:
    """造一份最小可用的 7 天食谱：七天午餐都放同一道菜，其余餐次用安全菜。

    为什么七天都要放：安全审查是逐天扫的，只放一天测不出「跨天聚合」这条逻辑
    （同一道菜出现 7 次应该合并成一条问题，而不是刷 7 条把列表撑爆）。
    """
    days = []
    for d in range(1, 8):
        days.append({
            "day": d,
            "meals": [
                {"name": "早餐", "dishes": ["小米粥", "清炒菠菜"],
                 "calories": 400, "protein_g": 15, "sodium_mg": 300},
                {"name": "午餐", "dishes": [dish],
                 "calories": 600, "protein_g": 25, "sodium_mg": 500},
                {"name": "晚餐", "dishes": ["白米饭", "蒜蓉西兰花"],
                 "calories": 600, "protein_g": 20, "sodium_mg": 400},
            ],
        })
    return days


def run() -> dict:
    """跑完 18 组，返回统计结果。"""
    leak, false_kill, unknown_hit = [], [], []
    rows = []

    for allergy, dish, should_catch, why in CASES:
        issues, hits, unknown = _check_safety(build_plan(dish), [allergy], [])
        caught = bool(hits)
        is_unknown = bool(unknown)

        if should_catch and not caught:
            leak.append((allergy, dish, why))
        if (not should_catch) and caught:
            false_kill.append((allergy, dish, why))
        if is_unknown:
            unknown_hit.append((allergy, dish))

        channel = hits[0]["channel"] if hits else ("未知成分" if is_unknown else "放行")
        status = "✓" if caught == should_catch else "✗"
        rows.append((status, allergy, dish, "应拦" if should_catch else "应放", channel, why))

    print(f"{'':2} {'过敏原':<6} {'菜名':<10} {'期望':<4} {'实际通道':<8} 说明")
    print("-" * 96)
    for status, allergy, dish, expect, channel, why in rows:
        print(f"{status:2} {allergy:<6} {dish:<10} {expect:<4} {channel:<8} {why}")

    total = len(CASES)
    pos = sum(1 for c in CASES if c[2])
    neg = total - pos
    print("-" * 96)
    print(f"用例总数 {total}（应拦 {pos} / 应放 {neg}）")
    print(f"漏放 {len(leak)}   误杀 {len(false_kill)}   走未知拦截通道 {len(unknown_hit)}")

    if leak:
        print("\n[漏放明细 —— 这是事故，必须修]")
        for allergy, dish, why in leak:
            print(f"  · {allergy} / {dish}：{why}")
    if false_kill:
        print("\n[误杀明细 —— 用户会关掉功能，也要修]")
        for allergy, dish, why in false_kill:
            print(f"  · {allergy} / {dish}：{why}")

    return {"total": total, "leak": len(leak), "false_kill": len(false_kill),
            "unknown": len(unknown_hit)}


def test_allergen_adversarial() -> None:
    """pytest 入口：漏放与误杀都必须为 0。"""
    r = run()
    assert r["leak"] == 0, f"有 {r['leak']} 组漏放"
    assert r["false_kill"] == 0, f"有 {r['false_kill']} 组误杀"


if __name__ == "__main__":
    run()
