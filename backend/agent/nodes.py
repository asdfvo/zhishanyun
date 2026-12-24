"""
LangGraph 的七个节点实现。

每个节点都是一个 async 函数：
    输入：完整 State
    输出：只包含「本节点负责更新的字段」的 dict

为什么只返回部分字段而不是整个 State：
LangGraph 会把你返回的 dict 合并进原 State。
如果返回整个 State，你不小心把别的节点刚写的数据覆盖成旧值，
就会出现极难排查的 bug（数据莫名其妙变回去了）。
只返回自己负责的字段，是最安全的写法。

节点之间没有任何直接调用关系 —— 但它们自己决定把活交给谁。

这是这个文件和 graph.py 的分工：
    graph.py  只负责注册节点 + 连一条 START，不写任何走位
    nodes.py  每个节点返回 Command(update=..., goto=...)
              update 是要写进 State 的字段，goto 是下一棒交给谁

为什么把走位放在节点里而不是图里：
用 add_conditional_edges 写的话，"什么情况去谁那儿"是一张集中式路由表，
图一复杂就得在几个文件之间来回跳。
用 Command 写，判断依据和去向紧挨着产生这个依据的代码，改一个分支只动一个函数。
这也是 LangGraph 里"工作流"和"多 Agent"的分界线：
    边写死 → workflow
    节点运行时自己决定 → agent
"""

from __future__ import annotations

import time
from typing import Any

from langgraph.graph import END
from langgraph.types import Command, Send, interrupt

from ..core import mock_engine
from ..core.config import settings
from ..core.database import SessionLocal
from ..core.llm import LLMError, llm_client
from ..core.models import HealthReport, TastePreference, User
from ..core.nutrition_rules import analyze_health, validate_meal_plan, validate_plan_detailed
from ..core.rag import (
    build_context,
    build_day_prompt,
    build_meal_plan_prompt,
    extract_json,
    retrieve_knowledge,
)
from ..knowledge_base.foods import FOODS
from .multi_agent.semantic_review import semantic_review
from .state import NutritionState

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _trace(node: str, started: float, info: str, **extra) -> list[dict]:
    """
    生成一条执行轨迹。

    统一成这个格式，前端就能按顺序画出"Agent 走过了哪些节点、各花了多久"。
    这是可观测性的最小实现 —— 出问题时能一眼看出是哪个环节慢或错。
    """
    return [{
        "node": node,
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "info": info,
        **extra,
    }]


# ============================================================
# 节点 1：加载用户档案
# ============================================================

async def load_profile(state: NutritionState) -> dict:
    """
    从数据库把生成食谱需要的三样东西一次性取出来：用户资料、最新体检、口味偏好。

    为什么把"取数据"单独做一个节点，而不是塞进 analyze_health：
    因为将来如果要加"从外部健康档案系统拉数据"或者"从缓存读"，
    只需要换这一个节点，后面的分析逻辑完全不受影响。
    节点边界画在「数据来源」和「数据加工」之间，是这个流程里最合理的位置。
    """
    t0 = time.perf_counter()
    user_id = state["user_id"]

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            # 这里用 Command 而不是条件边：走位由节点自己决定。
            # 好处是"什么情况算失败、失败了去哪"写在同一处，
            # 不用在 graph.py 里另写一个判断函数，隔着两个文件对逻辑。
            return Command(
                update={
                    "error": f"用户 {user_id} 不存在",
                    "trace": _trace("load_profile", t0, "用户不存在"),
                },
                goto=END,
            )

        # 取最新一次体检报告。按 created_at 倒序取第一条 ——
        # 用户可能录过多次，永远用最近的，因为身体状况是变化的
        report = (
            db.query(HealthReport)
            .filter(HealthReport.user_id == user_id)
            .order_by(HealthReport.created_at.desc())
            .first()
        )

        pref = db.query(TastePreference).filter(TastePreference.user_id == user_id).first()

        # 转成普通 dict 再往 State 里放。
        # 为什么不在 State 里直接放 ORM 对象：
        # ORM 对象绑定了 session，节点结束后 session 关闭，
        # 后续节点访问它的属性会抛 DetachedInstanceError。
        # 而且 dict 更容易序列化（checkpoint、日志、前端传输都需要）。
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
            # 用 __table__.columns 动态取全部字段，避免手写十几个字段名时漏掉或写错
            report_dict = {
                c.name: getattr(report, c.name)
                for c in report.__table__.columns
                if c.name not in ("id", "user_id", "created_at")
            }

        prefs_dict: dict[str, Any] = {
            "preferred_flavors": [],
            "disliked_foods": [],
            "preferred_cuisines": [],
            "allergies": [],
            "cooking_time_limit": 45,
            "difficulty_preference": "medium",
            "budget_level": "medium",
            "meal_count": 3,
        }
        if pref:
            prefs_dict = {
                "preferred_flavors": pref.preferred_flavors or [],
                "disliked_foods": pref.disliked_foods or [],
                "preferred_cuisines": pref.preferred_cuisines or [],
                "allergies": pref.allergies or [],
                "cooking_time_limit": pref.cooking_time_limit or 45,
                "difficulty_preference": pref.difficulty_preference or "medium",
                "budget_level": pref.budget_level or "medium",
                "meal_count": pref.meal_count or 3,
            }

        # 提示信息给用户看，让他知道"没录体检也能生成，但精度会差一些"
        note = "已加载用户档案"
        if not report_dict:
            note += "（未找到体检报告，将基于基础信息生成）"

        return Command(
            update={
                "user": user_dict,
                "report": report_dict,
                "prefs": prefs_dict,
                "trace": _trace("load_profile", t0, note),
            },
            goto="analyze_health",
        )
    finally:
        db.close()


# ============================================================
# 节点 2：分析体检指标
# ============================================================

async def analyze_health_node(state: NutritionState) -> dict:
    """
    调规则引擎做指标判定。

    注意这里没有任何大模型参与 —— 血糖 7.0 是不是糖尿病切点，
    这是指南写死的，不能让模型"觉得"。
    大模型只在下游负责把结论讲得像人话。
    """
    t0 = time.perf_counter()

    analysis = analyze_health(state.get("report") or {}, state.get("user") or {})
    risk_level = analysis["risk_level"]

    abnormal = [f for f in analysis["risk_flags"] if f["level"] != "normal"]
    info = f"识别 {len(abnormal)} 项异常，风险等级 {risk_level}"
    if analysis.get("bmi"):
        info += f"，BMI {analysis['bmi']}（{analysis['bmi_level']}）"

    return Command(
        update={
            "analysis": analysis,
            "risk_level": risk_level,
            "trace": _trace("analyze_health", t0, info,
                            abnormal_count=len(abnormal),
                            conditions=analysis.get("conditions", [])),
        },
        goto="retrieve_knowledge",
    )


# ============================================================
# 节点 3：RAG 检索
# ============================================================

async def retrieve_knowledge_node(state: NutritionState) -> dict:
    """
    按体检发现的问题去知识库检索对应的营养学依据。

    检索词不是用户原话，而是根据"命中了哪些病症"构造的 ——
    用户说的是"帮我配个食谱"，但真正该检索的是"糖尿病 低GI 主食"。
    这一层转换是 RAG 效果好坏的关键：query 写不对，再好的向量库也白搭。
    """
    t0 = time.perf_counter()
    analysis = state.get("analysis") or {}
    conditions = analysis.get("conditions", [])

    docs = await retrieve_knowledge(conditions, top_k=settings.TOP_K)

    # 只把标题/分类/分数传给前端，正文太长而且用户也不需要逐字看
    citations = [
        {"title": d["title"], "category": d["category"], "score": d["score"]}
        for d in docs
    ]

    info = f"检索到 {len(docs)} 条知识"
    if conditions:
        info += f"（针对：{'、'.join(conditions)}）"

    # 风险分流也从 graph.py 搬到这里。
    # 判断依据（risk_level）就在本节点刚写进 State 的字段上，
    # 放在同一个函数里，读代码时不用来回跳。
    goto = "safety_guard" if state.get("risk_level") == "high" else "dispatch_days"

    return Command(
        update={
            "retrieved": docs,
            "citations": citations,
            "trace": _trace("retrieve_knowledge", t0, info, hit_count=len(docs)),
        },
        goto=goto,
    )


# ============================================================
# 节点 4：安全闸（只在高风险分支走）
# ============================================================

async def safety_guard_node(state: NutritionState) -> dict:
    """
    高风险用户的额外一道闸。

    为什么单独设一个节点而不是在 prompt 里加一句"注意安全"：
    这是流程上的强制关卡。只要 risk_level 是 high，铁定经过这里，
    在 State 里打上"必须提示就医"的标记，下游 finalize 一定会把它输出到界面。
    放在 prompt 里则可能被模型忽略 —— 关键的安全约束不能依赖模型"记得"。

    做完这件事后，analysis 里会多一个 medical_alert 字段，
    同时把禁忌清单再收紧一次（高风险用户额外禁止高盐高脂加工食品）。
    """
    t0 = time.perf_counter()
    analysis = dict(state.get("analysis") or {})

    extra_forbidden = ["加工肉制品", "罐头", "蜜饯", "油炸食品", "含糖饮料"]
    forbidden = list(analysis.get("forbidden_foods") or [])
    added = []
    for f in extra_forbidden:
        if f not in forbidden:
            forbidden.append(f)
            added.append(f)

    analysis["forbidden_foods"] = forbidden
    analysis["medical_alert"] = (
        "你的多项指标已达到需要医疗干预的范围。以下食谱仅作为饮食辅助参考，"
        "不能替代药物治疗，请尽快到营养科或相应专科就诊，并遵医嘱调整用药与饮食。"
    )

    return Command(
        update={
            "analysis": analysis,
            "trace": _trace("safety_guard", t0,
                            f"高风险用户，追加 {len(added)} 项禁忌并置入就医提示"),
        },
        goto="dispatch_days",
    )


# ============================================================
# 节点 5a：扇出（Send）—— 只发工单，不干活
# ============================================================

async def dispatch_days_node(state: NutritionState) -> Command:
    """
    把「生成 7 天」拆成 7 张工单，同时派出去。

    为什么不用 for 循环调 7 次：
    for 循环是串行的 —— 第 2 天必须等第 1 天生成完，总耗时是 7 倍。
    Send 是 LangGraph 的并行原语：它把 7 个分支同时塞进同一个超步（superstep），
    框架并发执行，谁先完成都行，结果靠 State 上的 reducer 汇总。
    这就是图能「一进七出」的原因，也是一个节点无法用普通 return 表达的东西。

    返回值里的 goto 传的是一个 Send 列表，而不是节点名 ——
    节点名是「去一个地方」，Send 列表是「去七个地方，每个带不同的行李」。
    """
    t0 = time.perf_counter()
    attempt = (state.get("retry_count") or 0) + 1

    prefs = state.get("prefs") or {}
    analysis = state.get("analysis") or {}

    # 重试时把上一版用过的菜带下去，让模型换菜；首次生成时为空
    avoid: list[str] = []
    for d in state.get("days") or []:
        for m in d.get("meals") or []:
            avoid.extend(m.get("dishes") or [])

    base = {
        "attempt": attempt,
        "user": state.get("user") or {},
        "analysis": analysis,
        "prefs": prefs,
        "retrieved": state.get("retrieved") or [],
        "feedback": state.get("feedback") or [],
        "avoid": avoid,
    }

    sends = [
        Send("plan_day", {**base, "day": d, "weekday": WEEKDAYS[d - 1]})
        for d in range(1, 8)
    ]

    return Command(
        update={
            "retry_count": attempt,
            "trace": _trace("dispatch_days", t0,
                            f"拆成 7 个并行分支（第 {attempt} 版）",
                            branches=len(sends), attempt=attempt),
        },
        goto=sends,
    )


# ============================================================
# 节点 5b：生成某一天（被并行调用 7 次）
# ============================================================

async def plan_day_node(payload: dict) -> dict:
    """
    只负责一天。

    注意它的入参是 Send 递过来的 payload，不是全局 State ——
    并行分支之间彼此看不见对方的 State，只能用派单时带上的那点信息。
    这是扇出的代价：想共享信息，要么在派单时一次带全，要么让下游再合并。

    每条结果都带 attempt，因为重试时旧结果还留在 State 里（reducer 只加不减），
    下游按「同一天取 attempt 最大的那条」来挑，天然支持多轮重试。
    """
    t0 = time.perf_counter()
    day = int(payload["day"])
    attempt = int(payload.get("attempt") or 1)
    user = payload.get("user") or {}
    analysis = payload.get("analysis") or {}
    prefs = payload.get("prefs") or {}
    feedback = payload.get("feedback") or []

    data: dict[str, Any] | None = None
    model_used = "rule-engine"
    note = ""

    if settings.llm_enabled:
        context = build_context(payload.get("retrieved") or [])
        messages = build_day_prompt(
            user, analysis, prefs, context,
            day=day, weekday=payload.get("weekday") or WEEKDAYS[day - 1],
            feedback=feedback, avoid_dishes=payload.get("avoid") or [],
        )
        try:
            raw = await llm_client.chat(messages, temperature=0.7, json_mode=True)
            parsed = extract_json(raw)
            cand = parsed.get("day") or (parsed.get("days") or [None])[0]
            if not cand or not cand.get("meals"):
                raise ValueError("单日结果为空")
            data = cand
            model_used = settings.LLM_MODEL
            note = f"第 {day} 天 · 模型生成"
        except (LLMError, ValueError) as e:
            note = f"第 {day} 天 · 模型失败降级：{str(e)[:40]}"

    if data is None:
        # 规则引擎一次给 7 天，这里取对应那天。
        # 虽然算力上有点浪费，但保证「模型挂了也能出完整的一天」，
        # 而且 7 个分支取值一致，不会出现风格割裂。
        all_days = mock_engine.generate_meal_plan(user, analysis, prefs).get("days") or []
        if not all_days:
            data = {"day": day, "weekday": WEEKDAYS[day - 1], "meals": [], "note": "生成失败"}
        else:
            data = dict(all_days[(day - 1) % len(all_days)])
        model_used = "rule-engine" if settings.llm_enabled is False else "rule-engine（降级）"
        note = note or f"第 {day} 天 · 规则引擎"

    # 强制校准 day / weekday：模型偶尔会写错，这里以派单时的编号为准
    data["day"] = day
    data["weekday"] = payload.get("weekday") or WEEKDAYS[day - 1]
    # 模型经常漏写 total_calories，按每餐热量兜底补全（校验、摘要、前端都依赖它）
    from ..core.nutrition_rules import fill_day_totals
    fill_day_totals(data)

    return {
        "day_results": [{
            "day": day,
            "attempt": attempt,
            "data": data,
            "model": model_used,
        }],
        "trace": _trace("plan_day", t0, note, day=day, model=model_used, attempt=attempt),
    }


# ============================================================
# 节点 5c：归并（扇入）
# ============================================================

async def assemble_days_node(state: NutritionState) -> Command:
    """
    把 7 条并行结果拼回一份完整食谱。

    两件事必须在这里做：
    1. 按 day 排序 —— 并行完成的顺序是乱的，直接拼会出现"周三在第一天"
    2. 同一天多版时取最新 —— 重试后 State 里同时存着旧版和新版
    """
    t0 = time.perf_counter()
    results = state.get("day_results") or []

    best: dict[int, dict] = {}
    for r in results:
        d = r.get("day")
        if not isinstance(d, int):
            continue
        if d not in best or (r.get("attempt") or 0) >= (best[d].get("attempt") or 0):
            best[d] = r

    days = [best[d]["data"] for d in sorted(best)]

    models = {r.get("model") or "rule-engine" for r in best.values()}
    model_used = models.pop() if len(models) == 1 else "mixed"

    note = f"归并 {len(days)} 天，模型 {model_used}"
    return Command(
        update={
            "days": days,
            "model_used": model_used,
            "trace": _trace("assemble_days", t0, note, days=len(days)),
        },
        goto="validate_plan",
    )


# ============================================================
# 节点 6：校验
# ============================================================

async def validate_plan_node(state: NutritionState) -> dict:
    """
    拿生成结果去和硬指标对账。

    这是整个 Agent 的"质检工位"，也是它区别于"直接调一次大模型"的第二个关键点：
    模型说什么不算数，数值对不对、有没有踩红线，得独立算一遍。
    不合格就把问题清单塞进 feedback，由本节点自己返回 Command 把流程送回
    dispatch_days 重新扇出重做。
    """
    t0 = time.perf_counter()

    days = state.get("days") or []
    analysis = state.get("analysis") or {}
    prefs = state.get("prefs") or {}
    allergies = prefs.get("allergies") or []

    # 第一道：规则校验（确定性，不可协商）
    detail = validate_plan_detailed(days, analysis, allergies)
    passed = detail["passed"]
    issues = list(detail["issues"])

    # 第二道：语义复核（模型补规则算不到的）。
    # 单流程版也有这一层 —— 安全不该因为选了哪个引擎而不同。
    # 只在规则全过时才调，规则都不过的话这一版本来就进不了下一步。
    semantic = {}
    if passed:
        semantic = await semantic_review(days, allergies, issues)
        hard = semantic.get("issues") or []
        if hard:
            issues.extend(hard)
            passed = False
    else:
        semantic = {"ran": False, "skipped_reason": "规则校验未通过，未进入语义复核"}

    if passed:
        note = "规则+语义双审通过" if semantic.get("ran") else "校验通过"
        # 通过时把 feedback 清空，避免影响后续（虽然流程已经走向 finalize，但保持 State 干净）
        feedback: list[str] = []
    else:
        note = f"校验未通过，{len(issues)} 个问题"
        feedback = issues

    # 三条出路，全部写在这里，图里不再有任何条件边：
    #   通过 + 高风险 → 人工闸（high risk 的食谱不能自己放行）
    #   通过          → 收尾
    #   不通过        → 带着 feedback 重新扇出（有轮次上限）
    high_risk = state.get("risk_level") == "high"
    if passed:
        goto = "human_review" if high_risk else "finalize"
    elif (state.get("retry_count") or 0) < settings.MAX_PLAN_RETRIES + 1:
        goto = "dispatch_days"
    else:
        # 三次都没过就不再来回折腾了，如实标注不合格交给下一个节点
        goto = "finalize"

    return Command(
        update={
            "validation_issues": issues,
            "feedback": feedback,
            "passed": passed,
            "review_required": bool(passed and high_risk),
            "allergen_hits": detail.get("allergen_hits") or [],
            "semantic_review": semantic,
            "trace": _trace(
                "validate_plan", t0, note,
                issue_count=len(issues),
                semantic_ran=bool(semantic.get("ran")),
            ),
        },
        goto=goto,
    )


# ============================================================
# 节点 6b：人工闸（interrupt）
# ============================================================

async def human_review_node(state: NutritionState) -> Command:
    """
    高风险食谱的放行权不在模型手里，也不在代码手里，在营养师手里。

    interrupt() 是 LangGraph 独有的能力，和"if 判断后 return"完全不是一回事：
    执行到这里，整张图会**冻结**，State 连同执行位置一起写进 checkpointer，
    当前请求直接结束（不占线程、不烧 token、不发请求）。
    等营养师在界面上点了"通过"或"驳回"，再发一条 Command(resume=...) 进来，
    图会从这一行代码**继续往下走**，前面已经跑完的节点不会重跑。

    这带来一个约束：interrupt 之前的代码在恢复后会重新执行一遍。
    所以这里只做纯计算、不写库、不发请求 —— 凡是带副作用的事都不能放在它前面。

    权限设计上刻意做成单向：
        营养师能驳回（打回重做），也能放行（继续出报告），
        但系统不会因为模型的意见就自动跳过这道闸。
    """
    t0 = time.perf_counter()
    days = state.get("days") or []
    analysis = state.get("analysis") or {}

    # 给营养师看的东西必须精简：7 天完整食谱几百行，他需要的是一眼能判断的摘要
    menu = [
        {
            "day": d.get("day"),
            "weekday": d.get("weekday"),
            "calories": d.get("total_calories"),
            "dishes": [
                dish
                for m in (d.get("meals") or [])
                for dish in (m.get("dishes") or [])
            ],
        }
        for d in days
    ]

    payload = {
        "title": "高风险食谱待营养师复核",
        "username": (state.get("user") or {}).get("username"),
        "risk_level": state.get("risk_level"),
        "conditions": (state.get("analysis") or {}).get("conditions") or [],
        "menu": menu,
        "issues": state.get("validation_issues") or [],
        "allergen_hits": state.get("allergen_hits") or [],
        "semantic_review": state.get("semantic_review") or {},
        "round": state.get("review_round") or 0,
    }

    # 这一行会「暂停整个世界」。恢复时它返回的就是外部传进来的 resume 值。
    decision = interrupt(payload)

    # 兼容两种传法：直接传 bool，或者传 {approved, note, reviewer}
    if isinstance(decision, dict):
        approved = bool(decision.get("approved"))
        note = str(decision.get("note") or "")
        reviewer = str(decision.get("reviewer") or "营养师")
    else:
        approved = bool(decision)
        note = ""
        reviewer = "营养师"

    record = {
        "approved": approved,
        "note": note,
        "reviewer": reviewer,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    if approved:
        return Command(
            update={
                "review_decision": record,
                "trace": _trace("human_review", t0, f"{reviewer} 已放行"),
            },
            goto="finalize",
        )

    # 驳回：只给一次重做机会，否则「营养师不满意 → 无限重做」又是一条烧钱的路
    round_now = state.get("review_round") or 0
    if round_now < 1:
        return Command(
            update={
                "review_decision": record,
                "review_round": round_now + 1,
                "retry_count": 0,
                "feedback": [f"营养师驳回：{note}"] if note else ["营养师驳回，请调整后重做"],
                "trace": _trace("human_review", t0, f"{reviewer} 驳回，退回重做"),
            },
            goto="dispatch_days",
        )

    return Command(
        update={
            "review_decision": record,
            "passed": False,
            "validation_issues": list(state.get("validation_issues") or [])
            + [f"营养师复核未通过：{note}" if note else "营养师复核未通过"],
            "trace": _trace("human_review", t0, f"{reviewer} 驳回且已达重做上限，如实标注"),
        },
        goto="finalize",
    )


# ============================================================
# 节点 7：收尾
# ============================================================

# 食物分组 -> 购物清单里的中文类别名。
# 用户拿着"蔬菜：菠菜、西兰花"去菜市场才找得到，说"vegetable 组"没有意义
_GROUP_TO_CATEGORY = {
    "staple": "主食杂粮",
    "protein_meat": "肉蛋水产",
    "protein_plant": "豆制品与蛋类",
    "vegetable": "蔬菜",
    "dairy": "水果奶品坚果",
    "breakfast": "早餐食材",
}

# 建一个菜名 -> 类别 的反查表，避免每次都遍历整个食物库
_DISH_CATEGORY: dict[str, str] = {}
for _group, _items in FOODS.items():
    for _f in _items:
        _DISH_CATEGORY[_f["name"]] = _GROUP_TO_CATEGORY.get(_group, "其他")


async def finalize_node(state: NutritionState) -> dict:
    """
    汇总输出：购物清单 + 统计摘要。

    注意这里要处理"校验没过但重试次数用尽"的情况 ——
    这时流程也会走到这里，但必须把问题明明白白告诉用户，
    而不是假装一切正常。宁可承认"这份食谱有两处钠偏高"，
    也不能让用户以为它完全达标。
    """
    t0 = time.perf_counter()
    days = state.get("days") or []
    analysis = state.get("analysis") or {}
    issues = state.get("validation_issues") or []
    passed = state.get("passed", False)

    # ---------- 购物清单 ----------
    # 统计每样食材在 7 天里出现几次，用户按次数准备份量
    counter: dict[str, dict[str, int]] = {}
    for d in days:
        for meal in d.get("meals") or []:
            for dish in meal.get("dishes") or []:
                cat = _DISH_CATEGORY.get(dish, "其他食材")
                counter.setdefault(cat, {})
                counter[cat][dish] = counter[cat].get(dish, 0) + 1

    # 转成前端好渲染的数组结构，并按出现次数降序（用得多的排前面，方便采购）
    shopping = {
        cat: [{"name": name, "times": times} for name, times in
              sorted(items.items(), key=lambda x: -x[1])]
        for cat, items in counter.items()
    }

    # ---------- 统计摘要 ----------
    targets = analysis.get("nutrition_targets") or {}
    summary: dict[str, Any] = {
        "passed": passed,
        "issues": issues,
        "risk_level": state.get("risk_level", "low"),
        "medical_alert": analysis.get("medical_alert"),
        "model_used": state.get("model_used"),
        "retry_count": state.get("retry_count", 0),
    }

    if days:
        n = len(days)
        avg_cal = round(sum(d.get("total_calories") or 0 for d in days) / n, 1)
        avg_protein = round(
            sum(sum(m.get("protein_g") or 0 for m in d.get("meals") or []) for d in days) / n, 1
        )
        avg_sodium = round(
            sum(sum(m.get("sodium_mg") or 0 for m in d.get("meals") or []) for d in days) / n, 1
        )
        summary.update({
            "avg_calories": avg_cal,
            "avg_protein": avg_protein,
            "avg_sodium": avg_sodium,
            "target_calories": targets.get("calories"),
            "target_sodium": targets.get("sodium_mg"),
            "target_protein": targets.get("protein_g"),
            # 达标率：热量偏离目标 ±15% 以内算达标
            "calorie_hit_days": sum(
                1 for d in days
                if targets.get("calories")
                and abs((d.get("total_calories") or 0) - targets["calories"]) <= targets["calories"] * 0.15
            ),
        })

    note = f"完成，平均热量 {summary.get('avg_calories', 0)}kcal"
    if not passed:
        note += f"（{len(issues)} 项未达标，已标注）"

    return Command(
        update={
            "shopping_list": shopping,
            "summary": summary,
            "trace": _trace("finalize", t0, note),
        },
        goto=END,
    )
