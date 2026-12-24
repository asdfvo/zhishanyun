"""
Agent 可调用的工具集。

为什么要单独抽一层 tools，而不是在 agent 里直接写代码：
多 Agent 系统里，agent 的能力边界应该由「它手上有什么工具」来定义，
而不是由「它的函数体里写了什么」来定义。

这两件事在代码上的差别是：
    agent 里直接写   → 想把「查食物库」换成「查外部营养数据库」，得改 agent
    agent 里只调工具 → 换工具实现，agent 一行不动

而且有了这一层，将来接支持 tool calling 的模型时，
只需要把这些工具的 schema 交给模型，agent 代码还是不用改。
"""

from __future__ import annotations

from typing import Any

from ...core import mock_engine
from ...core.database import SessionLocal
from ...core.models import HealthReport, TastePreference, User
from ...core.nutrition_rules import analyze_health, validate_meal_plan
from ...core.rag import retrieve_knowledge
from ...knowledge_base.foods import FOODS


# ============================================================
# 工具 1：读取用户档案
# ============================================================

def load_user_profile(user_id: int) -> dict[str, Any]:
    """
    取用户基础资料、最新体检、口味偏好。

    返回 dict 而不是 ORM 对象：
    ORM 对象绑定 session，session 一关，后续 agent 访问属性就抛
    DetachedInstanceError。而且 dict 能进 checkpoint、能序列化给前端。
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            return {"ok": False, "error": f"用户 {user_id} 不存在"}

        report = (
            db.query(HealthReport)
            .filter(HealthReport.user_id == user_id)
            .order_by(HealthReport.created_at.desc())
            .first()
        )
        pref = db.query(TastePreference).filter(TastePreference.user_id == user_id).first()

        user_dict = {
            "id": user.id,
            "username": user.username,
            "gender": user.gender,
            "age": user.age,
            "height_cm": user.height_cm,
            "weight_kg": user.weight_kg,
            "bmi": user.bmi,
            "health_goals": user.health_goals or [],
        }

        report_dict: dict[str, Any] = {}
        if report:
            # 用 __table__.columns 动态取，避免手写十几个字段名时漏掉或写错
            report_dict = {
                c.name: getattr(report, c.name)
                for c in report.__table__.columns
                if c.name not in ("id", "user_id", "created_at")
            }

        prefs_dict = {
            "preferred_flavors": pref.preferred_flavors if pref and pref.preferred_flavors else [],
            "disliked_foods": pref.disliked_foods if pref and pref.disliked_foods else [],
            "preferred_cuisines": pref.preferred_cuisines if pref and pref.preferred_cuisines else [],
            "allergies": pref.allergies if pref and pref.allergies else [],
            "cooking_time_limit": (pref.cooking_time_limit if pref and pref.cooking_time_limit else 45),
            "difficulty_preference": (pref.difficulty_preference if pref else "medium") or "medium",
            "budget_level": (pref.budget_level if pref else "medium") or "medium",
            "meal_count": (pref.meal_count if pref and pref.meal_count else 3),
        }

        return {
            "ok": True,
            "user": user_dict,
            "report": report_dict,
            "prefs": prefs_dict,
            "has_report": bool(report_dict),
        }
    finally:
        db.close()


# ============================================================
# 工具 2：算营养目标
# ============================================================

def compute_nutrition_targets(report: dict, user: dict) -> dict[str, Any]:
    """
    按指南切点判指标，算出营养目标。

    刻意不用大模型 —— 血糖 7.0 是不是糖尿病切点，这是指南写死的，
    不能让模型"觉得"。这一层的可解释性比什么都重要：每一项异常
    都要能告诉用户依据是哪个阈值。
    """
    analysis = analyze_health(report, user)
    abnormal = [f for f in analysis.get("risk_flags", []) if f.get("level") != "normal"]
    return {
        "ok": True,
        "analysis": analysis,
        "risk_level": analysis.get("risk_level", "low"),
        "abnormal_count": len(abnormal),
        "conditions": analysis.get("conditions", []),
        "targets": analysis.get("nutrition_targets", {}),
    }


# ============================================================
# 工具 3：检索知识库
# ============================================================

async def search_knowledge(
    conditions: list[str],
    extra_query: str = "",
    top_k: int = 6,
) -> dict[str, Any]:
    """
    检索营养知识库。

    注意 extra_query 这个参数：它是 agent 自己想的查询词，
    和按病症分类召回是两条独立的路径，合并后一起去重。
    这就是为什么「控盐怎么吃」能命中高血压知识，
    而单纯按病症名「高血压」召回的往往是概述类条目。
    """
    docs = await retrieve_knowledge(conditions, extra_query=extra_query, top_k=top_k)
    citations = [
        {"title": d.get("title"), "category": d.get("category"), "score": d.get("score")}
        for d in docs
    ]
    return {"ok": True, "docs": docs, "citations": citations, "hit_count": len(docs)}


# ============================================================
# 工具 4：查食物库候选
# ============================================================

def query_food_candidates(
    group: str | None = None,
    max_sodium: float | None = None,
    max_purine: float | None = None,
    exclude_allergens: list[str] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """
    按约束筛食物候选，给规划师一个「可用的食材池」。

    为什么规划师需要这个工具：
    如果把整个食物库塞进 prompt，模型会挑出禁忌食材；
    先按用户约束筛一遍，模型能选错的概率直接降一个量级。
    这是「把约束前置到工具里」而不是「靠 prompt 提醒模型别选错」。
    """
    groups = [group] if group else list(FOODS.keys())
    allergens = [a for a in (exclude_allergens or []) if a]
    pool: list[dict] = []

    for g in groups:
        for f in FOODS.get(g, []):
            if allergens and any(a in (f.get("allergens") or []) for a in allergens):
                continue
            if max_sodium is not None and (f.get("sodium") or 0) > max_sodium:
                continue
            if max_purine is not None and (f.get("purine") or 0) > max_purine:
                continue
            pool.append({
                "name": f.get("name"),
                "group": g,
                "portion_g": f.get("portion_g"),
                "kcal": f.get("kcal"),
                "protein": f.get("protein"),
                "sodium": f.get("sodium"),
            })

    return {"ok": True, "candidates": pool[:limit], "total": len(pool)}


# ============================================================
# 工具 5：算一餐的营养
# ============================================================

def calculate_meal_nutrition(dishes: list[str], portions: dict[str, float] | None = None) -> dict[str, Any]:
    """
    按菜名反查食物库，算出这一餐的热量 / 蛋白 / 钠。
    找不到的菜名会被列出来，而不是静默跳过 —— 静默跳过会让校验结果失真。
    """
    portions = portions or {}
    name_map = {f["name"]: f for items in FOODS.values() for f in items}

    kcal = protein = sodium = 0.0
    unknown: list[str] = []

    for dish in dishes:
        f = name_map.get(dish)
        if not f:
            unknown.append(dish)
            continue
        portion = portions.get(dish, f.get("portion_g") or 100)
        ratio = portion / (f.get("portion_g") or 100)
        kcal += (f.get("kcal") or 0) * ratio
        protein += (f.get("protein") or 0) * ratio
        sodium += (f.get("sodium") or 0) * ratio

    return {
        "ok": True,
        "calories": round(kcal, 1),
        "protein_g": round(protein, 1),
        "sodium_mg": round(sodium, 1),
        "unknown_dishes": unknown,
    }


# ============================================================
# 工具 6：校验方案
# ============================================================

def check_plan(days: list[dict], analysis: dict, allergies: list[str] | None = None) -> dict[str, Any]:
    """
    硬校验：天数 / 热量 / 蛋白 / 钠 / 过敏原。
    这是质检员手上的核心工具，也是整个系统里唯一"不许模型说话"的地方。
    """
    passed, issues = validate_meal_plan(days, analysis, allergies or [])
    return {"ok": True, "passed": passed, "issues": issues, "issue_count": len(issues)}


def check_plan_detail(
    days: list[dict],
    analysis: dict,
    allergies: list[str] | None = None,
) -> dict[str, Any]:
    """
    硬校验的详细版：除了问题清单，还给出结构化的过敏原命中明细。

    区别在于「给谁看」：
    check_plan 给打回逻辑用，只要 passed 和 issues；
    check_plan_detail 给人看 —— 前端要显示「第 2 天午餐命中了花生的『宫保』，
    证据是菜名写法」，光有一句话描述撑不起来。

    两者查的是同一套规则，不存在"详细版更宽松"的可能。
    """
    from ...core.nutrition_rules import validate_plan_detailed

    r = validate_plan_detailed(days, analysis, allergies or [])
    return {"ok": True, **r, "issue_count": len(r["issues"])}


# ============================================================
# 工具 7：规则引擎出方案（无 Key 降级用）
# ============================================================

def compose_plan_with_rules(user: dict, analysis: dict, prefs: dict) -> dict[str, Any]:
    """
    规则引擎组餐。没有大模型 Key 时，规划师用这件工具照样能出方案。

    这不是"假实现"：营养数值是真算的，禁忌是真避开的，
    只是搭配逻辑是确定性规则而不是模型创作。
    """
    result = mock_engine.generate_meal_plan(user, analysis, prefs)
    days = result.get("days") or []
    return {"ok": True, "days": days, "day_count": len(days)}


# ============================================================
# 工具清单：给文档和将来的 tool calling 用
# ============================================================

TOOL_SPECS: list[dict] = [
    {
        "name": "load_user_profile",
        "agent": "intake",
        "desc": "读取用户档案、最新体检、口味偏好",
        "args": {"user_id": "int"},
    },
    {
        "name": "compute_nutrition_targets",
        "agent": "analyst",
        "desc": "按指南切点判指标并算出营养目标",
        "args": {"report": "dict", "user": "dict"},
    },
    {
        "name": "search_knowledge",
        "agent": "researcher",
        "desc": "按病症方向和自定义查询词检索营养知识库",
        "args": {"conditions": "list[str]", "extra_query": "str", "top_k": "int"},
    },
    {
        "name": "query_food_candidates",
        "agent": "planner",
        "desc": "按钠/嘌呤/过敏原约束筛出可用食材池",
        "args": {"group": "str|None", "max_sodium": "float", "exclude_allergens": "list[str]"},
    },
    {
        "name": "calculate_meal_nutrition",
        "agent": "planner",
        "desc": "按菜名算一餐的热量蛋白钠",
        "args": {"dishes": "list[str]", "portions": "dict"},
    },
    {
        "name": "compose_plan_with_rules",
        "agent": "planner",
        "desc": "无模型 Key 时用规则引擎组出七天菜单",
        "args": {"user": "dict", "analysis": "dict", "prefs": "dict"},
    },
    {
        "name": "check_plan",
        "agent": "critic",
        "desc": "四类硬校验，产出问题清单",
        "args": {"days": "list[dict]", "analysis": "dict", "allergies": "list[str]"},
    },
]
