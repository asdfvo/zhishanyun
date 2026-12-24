# -*- coding: utf-8 -*-
"""计划生成 + 硬校验的一次通过率评估（5 类典型人群）。

为什么单独评这一层：
    生成质量不能只看"模型说得像不像"，要看"这份食谱过不过得了硬指标"。
    规则引擎不依赖模型，所以这一组是可复现的基线：如果连规则引擎都过不了，
    说明要么规则太严，要么生成策略有问题，跟模型没关系。

评什么：
    一次通过率（首次生成即通过校验的比例）、每天剩余问题数、失败项分布。

怎么跑：
    cd D:/aiwork/ai-nutritionist-agent
    D:/conda_envs/rag_langchain/python.exe -m backend.tests.eval_plans
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.core.mock_engine import generate_meal_plan  # noqa: E402
from backend.core.nutrition_rules import analyze_health, validate_meal_plan  # noqa: E402

# 五类典型人群：一个全正常当对照，四个单病种/合并病种
USERS = [
    {
        "name": "健康对照",
        "user": {"username": "u_healthy", "gender": "男", "age": 28,
                 "height_cm": 175, "weight_kg": 68},
        "report": {"fasting_glucose": 5.1, "total_cholesterol": 4.2,
                   "triglycerides": 1.1, "ldl_cholesterol": 2.4,
                   "systolic_bp": 118, "diastolic_bp": 76, "uric_acid": 350},
        "allergies": [],
    },
    {
        "name": "糖尿病",
        "user": {"username": "u_dm", "gender": "男", "age": 52,
                 "height_cm": 172, "weight_kg": 78},
        "report": {"fasting_glucose": 8.6, "postprandial_glucose": 12.4},
        "allergies": [],
    },
    {
        "name": "高血压+高血脂",
        "user": {"username": "u_bp_lipid", "gender": "女", "age": 58,
                 "height_cm": 160, "weight_kg": 66},
        "report": {"systolic_bp": 158, "diastolic_bp": 96,
                   "total_cholesterol": 6.4, "ldl_cholesterol": 4.3,
                   "triglycerides": 2.6},
        "allergies": ["虾"],
    },
    {
        "name": "高尿酸",
        "user": {"username": "u_ua", "gender": "男", "age": 41,
                 "height_cm": 178, "weight_kg": 86},
        "report": {"uric_acid": 520, "triglycerides": 2.1},
        "allergies": [],
    },
    {
        "name": "贫血+减重",
        "user": {"username": "u_anemia", "gender": "女", "age": 33,
                 "height_cm": 165, "weight_kg": 62},
        "report": {"hemoglobin": 98, "fasting_glucose": 5.6},
        "allergies": ["牛奶"],
    },
]


def run() -> dict:
    rows = []
    passed_n = 0
    issue_counter: Counter = Counter()

    for case in USERS:
        analysis = analyze_health(case["report"], case["user"])
        prefs = {"allergies": case["allergies"], "disliked_foods": [], "meal_count": 3}
        plan = generate_meal_plan(case["user"], analysis, prefs)
        days = plan.get("days") or []
        passed, issues = validate_meal_plan(
            days, analysis, case["allergies"]
        )
        passed_n += 1 if passed else 0
        # 归一化问题类型：去掉具体数值，只留类别，方便统计哪类问题最常出现
        for it in issues:
            if "热量" in it:
                issue_counter["热量区间"] += 1
            elif "蛋白质" in it:
                issue_counter["蛋白质下限"] += 1
            elif "钠" in it:
                issue_counter["钠上限"] += 1
            elif "过敏原" in it or "禁忌" in it:
                issue_counter["安全红线"] += 1
            elif "无法确认" in it:
                issue_counter["未知成分"] += 1
            else:
                issue_counter["其他"] += 1
        rows.append((case["name"], analysis.get("risk_level"), len(issues), passed, issues))

    print(f"{'人群':<12} {'风险':<8} {'问题数':<6} {'结果':<6} 主要问题")
    print("-" * 96)
    for name, risk, cnt, ok, issues in rows:
        head = issues[0][:44] if issues else "—"
        print(f"{name:<12} {str(risk):<8} {cnt:<6} {'通过' if ok else '不通过':<6} {head}")

    n = len(USERS)
    print("-" * 96)
    print(f"一次通过率 {passed_n}/{n} = {passed_n / n:.0%}")
    if issue_counter:
        print("问题分布：" + "，".join(f"{k} {v}" for k, v in issue_counter.most_common()))

    return {"n": n, "pass": passed_n, "rate": passed_n / n, "dist": dict(issue_counter)}


if __name__ == "__main__":
    run()
