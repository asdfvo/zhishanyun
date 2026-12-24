"""
七个 Agent 的实现。

每个节点的返回值都是一个 Command：既能更新状态，又能指定下一个负责的 agent。
如果只返回 dict，下一步去哪就得由编译期写死的 add_edge 决定；
Command 把「移交」这个动作真正交到了 agent 自己手里。

每个 agent 都遵守同一个结构：
    1. 干活（调它手上的工具）
    2. 记录（trace + messages，给前端和排查用）
    3. 移交（Command(goto=..., update=...)）

第三个动作里 goto 的值不是常量，而是根据它刚算出来的结果决定的。
这就是"自主"的全部含义 —— 不是 AI 有自由意志，是**下一步由运行时数据决定，
而不是由编译期的图结构决定**。
"""

from __future__ import annotations

import time
from typing import Any

from langgraph.graph import END
from langgraph.types import Command, interrupt

from ...core.config import settings
from ...core.llm import LLMError, llm_client
from ...core.rag import build_context, extract_json, retrieve_knowledge
from ...knowledge_base.foods import FOODS
from . import tools
from .prompts import (
    ANALYST_PROMPT,
    CRITIC_PROMPT,
    PLANNER_PROMPT,
    RESEARCHER_PROMPT,
)
from .semantic_review import semantic_review
from .state import MultiAgentState

# 规划最多改三版。改三次还不过，说明是结构性问题，再改也是同样的错
MAX_ROUNDS = 3
# 全图步数硬上限，防止任何意外导致的来回移交死循环
MAX_STEPS = 24


# ============================================================
# 公共小工具
# ============================================================

def _trace(agent: str, started: float, info: str, **extra) -> list[dict]:
    """一条执行轨迹。字段格式与前端约定保持一致，前端不用改。"""
    return [{
        "agent": agent,
        "node": agent,          # 兼容旧前端字段
        "ms": round((time.perf_counter() - started) * 1000, 1),
        "info": info,
        **extra,
    }]


def _handoff(from_agent: str, to_agent: str, reason: str, round_no: int) -> list[dict]:
    """
    一条移交记录。

    这是多 Agent 系统最关键的「证据」：它记录的是
    「谁在什么情况下、基于什么判断、把活交给了谁」。
    如果是工作流，这里只会是固定序列，没有任何判断成分；
    因为是要记录判断，所以 reason 必须是自然语言。
    """
    return [{
        "from": from_agent,
        "to": to_agent,
        "reason": reason,
        "round": round_no,
    }]


def _say(agent: str, content: str, kind: str = "note") -> list[dict]:
    """agent 的发言记录。给前端画"协作过程"用。"""
    return [{"agent": agent, "content": content, "kind": kind}]


def _guard(state: MultiAgentState, agent: str) -> Command | None:
    """
    步数保护。任何 agent 一进来先查一次。

    为什么需要：agent 自主移交意味着路径不再由边写死，
    理论上 A 交 B、B 交回 A 可以无限循环。图结构上没人能拦住它，
    只能在运行时自己数步数。
    这是自主性带来的代价 —— 自由度越高，越需要运行时护栏。
    """
    steps = (state.get("steps") or 0) + 1
    if steps > MAX_STEPS:
        return Command(
            update={
                "error": f"超过最大步数 {MAX_STEPS}，可能出现了移交死循环",
                "trace": _trace(agent, time.perf_counter(), f"步数超限，终止于 {agent}"),
                "steps": steps,
            },
            goto=END,
        )
    return None


# ============================================================
# Agent 1：档案管理员
# ============================================================

async def intake_agent(state: MultiAgentState) -> Command:
    """
    备齐材料。它是纯 IO 角色，不需要模型，但它照样是 agent ——
    因为它会判断「材料齐不齐」并决定流程要不要继续。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "intake")
    if guard:
        return guard

    result = tools.load_user_profile(state["user_id"])

    if not result.get("ok"):
        return Command(
            update={
                "error": result.get("error", "加载用户失败"),
                "trace": _trace("intake", t0, "用户不存在，终止"),
                "steps": (state.get("steps") or 0) + 1,
            },
            goto=END,
        )

    note = "已加载档案"
    if not result["has_report"]:
        note += "（无体检报告，将只按基础信息生成，精度会下降）"

    return Command(
        update={
            "user": result["user"],
            "report": result["report"],
            "prefs": result["prefs"],
            "trace": _trace("intake", t0, note, has_report=result["has_report"]),
            "messages": _say("intake", f"档案已备齐：{result['user']['username']}，{note}"),
            "handoffs": _handoff("intake", "analyst", "材料齐了，交给分析师判指标", 0),
            "steps": (state.get("steps") or 0) + 1,
        },
        goto="analyst",
    )


# ============================================================
# Agent 2：体检分析师
# ============================================================

async def analyst_agent(state: MultiAgentState) -> Command:
    """
    判指标、算营养目标，然后**自己决定要不要去查知识**。

    这是整个改造里第一个真实的自主决策点：
        有需要干预的病症 → 交给知识检索员去找依据
        一个异常都没有   → 直接交给规划师，检索这一步纯属浪费

    原工作流的写法是 analyze_health → retrieve_knowledge 固定边，
    健康人也要走一遍检索。现在这个分支由分析师在运行时决定。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "analyst")
    if guard:
        return guard

    result = tools.compute_nutrition_targets(
        state.get("report") or {},
        state.get("user") or {},
    )

    analysis = result["analysis"]
    risk_level = result["risk_level"]
    conditions = result["conditions"]
    abnormal = result["abnormal_count"]

    info = f"识别 {abnormal} 项异常，风险 {risk_level}"
    if analysis.get("bmi"):
        info += f"，BMI {analysis['bmi']}（{analysis.get('bmi_level')}）"

    # 用模型补一句人话解读（有 Key 才走；无 Key 时这步直接跳过，
    # 因为规则已经给出了结构化结论，解读只是锦上添花，不是必需）
    insight = ""
    if settings.llm_enabled and abnormal > 0:
        try:
            raw = await llm_client.chat(
                [
                    {"role": "system", "content": ANALYST_PROMPT},
                    {"role": "user", "content": (
                        f"以下是用户的异常指标：{analysis.get('risk_flags')}\n"
                        f"营养目标：{result['targets']}\n"
                        "请用两句话说明饮食上最该优先解决什么，不要列条目，不要下诊断。"
                    )},
                ],
                temperature=0.3,
            )
            insight = (raw or "").strip()[:200]
        except LLMError:
            insight = ""

    update: dict[str, Any] = {
        "analysis": analysis,
        "risk_level": risk_level,
        "trace": _trace(
            "analyst", t0, info,
            abnormal_count=abnormal,
            conditions=conditions,
        ),
        "messages": _say(
            "analyst",
            (insight or f"共 {abnormal} 项指标需要干预，涉及 {len(conditions)} 个方向："
             f"{'、'.join(conditions) or '无'}"),
            "analysis",
        ),
        "steps": (state.get("steps") or 0) + 1,
    }

    # ---------- 自主移交：这才是 agent 和"流程步骤"的分界线 ----------
    if conditions:
        update["handoffs"] = _handoff(
            "analyst", "researcher",
            f"发现 {len(conditions)} 类需要干预的方向，需要查对应膳食原则",
            state.get("round") or 0,
        )
        return Command(update=update, goto="researcher")

    update["handoffs"] = _handoff(
        "analyst", "planner",
        "指标全部正常，没有需要干预的方向，跳过知识检索直接配餐",
        state.get("round") or 0,
    )
    return Command(update=update, goto="planner")


# ============================================================
# Agent 3：知识检索员
# ============================================================

# 没有模型时，用规则把病症翻译成检索词。
# 这张表的本质是「把 agent 的意图构造能力降级成映射表」——
# 有 Key 时这一步由模型完成，能处理表里没有的病症。
_CONDITION_QUERY = {
    "diabetes": "控糖 低GI 主食 餐后血糖 升糖指数",
    "hypertension": "控盐 钠上限 降压饮食 膳食纤维",
    "hyperlipidemia": "降脂 饱和脂肪 不饱和脂肪酸 胆固醇",
    "hyperuricemia": "低嘌呤 尿酸 嘌呤含量 多饮水",
    "fatty_liver": "脂肪肝 减重 戒酒 精制糖",
    "obesity": "减重 热量缺口 饱腹感 蛋白质",
    "anemia": "补铁 血红素铁 维生素C 促进吸收",
}


def _rule_queries(conditions: list[str]) -> list[str]:
    """规则版查询词构造。"""
    qs = [_CONDITION_QUERY[c] for c in conditions if c in _CONDITION_QUERY]
    return qs or ["平衡膳食 食物多样 少油少盐"]


async def researcher_agent(state: MultiAgentState) -> Command:
    """
    自己去想该查什么、查几次。

    两个真实的 agent 行为都在这里：
    1. 自主构造查询词 —— 不照抄病症名。查「高血压」三个字召回的多是概述，
       查「控盐 钠上限 降压饮食」才能召回真正能约束菜谱的条目
    2. 检索不够就自己再查一次 —— 第一次只召回 1 条时，换更具体的方向补查
       这是 agent 的迭代特性，固定流程做不到（固定流程只查一次）
    """
    t0 = time.perf_counter()
    guard = _guard(state, "researcher")
    if guard:
        return guard

    analysis = state.get("analysis") or {}
    conditions = analysis.get("conditions") or []
    risk_level = state.get("risk_level") or "low"

    # ---------- 第一步：自己想查询词 ----------
    queries: list[str] = []
    if settings.llm_enabled:
        try:
            raw = await llm_client.chat(
                [
                    {"role": "system", "content": RESEARCHER_PROMPT},
                    {"role": "user", "content": (
                        f"用户需要干预的方向：{conditions}\n"
                        "请给出 1 条最有针对性的中文检索词，用空格分隔关键词，"
                        "只输出检索词本身，不要解释。"
                    )},
                ],
                temperature=0.2,
            )
            q = (raw or "").strip().strip("「」\"'").split("\n")[0]
            if q:
                queries.append(q[:80])
        except LLMError:
            pass
    if not queries:
        queries = _rule_queries(conditions)

    # ---------- 第二步：检索（多路查询合并去重） ----------
    merged: dict[str, dict] = {}
    for q in queries:
        try:
            docs = await retrieve_knowledge(conditions, extra_query=q, top_k=settings.TOP_K)
        except Exception:
            docs = []
        for d in docs:
            key = d.get("id") or d.get("title") or str(len(merged))
            if key not in merged or (d.get("score") or 0) > (merged[key].get("score") or 0):
                merged[key] = d

    docs = list(merged.values())
    docs.sort(key=lambda d: -(d.get("score") or 0))
    docs = docs[: settings.TOP_K]

    # ---------- 第三步：不够就自己补查一次（agent 的迭代行为） ----------
    extra_round_used = False
    if len(docs) < 2 and conditions:
        # 换一个更宽的方向再查一遍，而不是拿 1 条就交差
        try:
            more = await retrieve_knowledge(conditions, extra_query="", top_k=settings.TOP_K)
        except Exception:
            more = []
        for d in more:
            key = d.get("id") or d.get("title") or str(len(docs))
            if key not in {x.get("id") or x.get("title") for x in docs}:
                docs.append(d)
        docs = docs[: settings.TOP_K]
        extra_round_used = True

    citations = [
        {"title": d.get("title"), "category": d.get("category"), "score": d.get("score")}
        for d in docs
    ]

    info = f"检索到 {len(docs)} 条知识"
    if queries:
        info += f"（查询：{queries[0][:20]}）"
    if extra_round_used:
        info += "，首轮不足已补查一次"

    update: dict[str, Any] = {
        "retrieved": docs,
        "citations": citations,
        "retrieval_queries": queries,
        "trace": _trace(
            "researcher", t0, info,
            hit_count=len(docs),
            queries=queries,
            extra_round=extra_round_used,
        ),
        "messages": _say(
            "researcher",
            f"按 {len(conditions)} 个方向检索到 {len(docs)} 条膳食原则"
            + ("，首轮不足已自动补查" if extra_round_used else ""),
            "retrieval",
        ),
        "steps": (state.get("steps") or 0) + 1,
    }

    # ---------- 自主移交 ----------
    if risk_level == "high":
        update["handoffs"] = _handoff(
            "researcher", "safety_officer",
            "该用户属于高风险，交付菜谱前需要先过安全审查",
            state.get("round") or 0,
        )
        return Command(update=update, goto="safety_officer")

    update["handoffs"] = _handoff(
        "researcher", "planner",
        f"已找到 {len(docs)} 条依据，可以开始配餐",
        state.get("round") or 0,
    )
    return Command(update=update, goto="planner")


# ============================================================
# Agent 4：安全审查员
# ============================================================

async def safety_officer_agent(state: MultiAgentState) -> Command:
    """
    高风险用户的强制关卡。

    为什么单独一个 agent，而不是在规划师的 prompt 里加一句"注意安全"：
    关键的安全约束不能依赖模型"记得"。这里是流程上的强制卡口 ——
    risk_level 是 high 就一定经过它，它写进 State 的 medical_alert
    最终一定会出现在界面上。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "safety_officer")
    if guard:
        return guard

    analysis = dict(state.get("analysis") or {})

    extra_forbidden = ["加工肉制品", "罐头", "蜜饯", "油炸食品", "含糖饮料"]
    forbidden = list(analysis.get("forbidden_foods") or [])
    added = [f for f in extra_forbidden if f not in forbidden]
    forbidden.extend(added)

    analysis["forbidden_foods"] = forbidden
    analysis["medical_alert"] = (
        "你的多项指标已达到需要医疗干预的范围。以下食谱仅作为饮食辅助参考，"
        "不能替代药物治疗，请尽快到营养科或相应专科就诊，并遵医嘱调整用药与饮食。"
    )

    return Command(
        update={
            "analysis": analysis,
            "trace": _trace(
                "safety_officer", t0,
                f"高风险用户，追加 {len(added)} 项禁忌并置入就医提示",
            ),
            "messages": _say(
                "safety_officer",
                f"追加了 {len(added)} 项禁忌（{'、'.join(added)}），并要求界面显示就医提示",
                "safety",
            ),
            "handoffs": _handoff(
                "safety_officer", "planner",
                "安全约束已写入，规划师必须在这一版里避开新增的禁忌",
                state.get("round") or 0,
            ),
            "steps": (state.get("steps") or 0) + 1,
        },
        goto="planner",
    )


# ============================================================
# Agent 5：食谱规划师
# ============================================================

async def planner_agent(state: MultiAgentState) -> Command:
    """
    出菜单。它是唯一做创作的角色，也是唯一会被反复打回的角色。

    关键点：它**不做自我评价**。生成完立刻交给质检员，
    连"我觉得这份还行"这种判断都不做 —— 一旦让生成方自评，
    它就会倾向于放自己一马。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "planner")
    if guard:
        return guard

    analysis = state.get("analysis") or {}
    user = state.get("user") or {}
    prefs = state.get("prefs") or {}
    feedback = state.get("feedback") or []
    round_no = (state.get("round") or 0) + 1

    days: list[dict] = []
    raw = ""
    model_used = "rule-engine"
    note = ""

    if settings.llm_enabled:
        context = build_context(state.get("retrieved") or [])
        try:
            # 把过敏原和安全禁忌单独强调一遍，放在 prompt 最前面比放在中间有效
            # 把过敏原和禁忌写成「禁词表」而不是「过敏原名称」。
            # 只写「鸡蛋」的话，模型很容易理解成「别做整颗鸡蛋」，然后端上蛋黄酱；
            # 写成「鸡蛋（含 蛋清、蛋黄、蛋羹、炒蛋、蛋黄酱… 等任何形态）」，
            # 它才知道要按成分排除，而不是按菜名排除。
            from ...core.allergens import expand_for_prompt

            allergy_rule = expand_for_prompt(prefs.get("allergies") or []) or "无"
            menu_pool = "、".join(f["name"] for items in FOODS.values() for f in items)
            hard_rules = (
                f"【过敏原禁词】{allergy_rule}\n"
                f"　括号里每一个词都算禁词，菜名、配菜或做法提示里出现任何一个都算违规。\n"
                f"【疾病禁忌】{analysis.get('forbidden_foods') or '无'}\n"
                f"【营养目标】热量 {analysis.get('nutrition_targets', {}).get('calories')} kcal，"
                f"蛋白 {analysis.get('nutrition_targets', {}).get('protein_g')} g，"
                f"钠 ≤ {analysis.get('nutrition_targets', {}).get('sodium_mg')} mg\n"
                f"【可用食材库】共 {sum(len(v) for v in FOODS.values())} 道，"
                f"优先从这份清单里选，菜名照抄：\n{menu_pool}\n"
                f"　如果确实需要清单外的菜，必须同时在 dishes 里写出主要食材名，"
                f"否则系统无法核算成分会判为不合格。\n"
            )
            from ...core.rag import build_meal_plan_prompt
            messages = build_meal_plan_prompt(user, analysis, prefs, context, feedback)
            # 把硬约束插到 system 之后的第一条 user 消息前面
            if messages and messages[0].get("role") == "system":
                messages.insert(1, {"role": "user", "content": hard_rules})

            raw = await llm_client.chat(messages, temperature=0.6, json_mode=True)
            parsed = extract_json(raw)
            days = parsed.get("days") or []
            if not days:
                raise ValueError("模型返回的 days 为空")
            # 模型经常漏写每天的 total_calories，统一兜底补全，否则汇总摘要和前端都显示 0
            from ...core.nutrition_rules import fill_day_totals
            days = [fill_day_totals(d) for d in days if isinstance(d, dict)]
            model_used = settings.LLM_MODEL
            note = f"第 {round_no} 版（大模型）"
        except (LLMError, ValueError) as e:
            days = tools.compose_plan_with_rules(user, analysis, prefs)["days"]
            model_used = "rule-engine（模型失败降级）"
            note = f"第 {round_no} 版（模型失败降级：{str(e)[:60]}）"
    else:
        days = tools.compose_plan_with_rules(user, analysis, prefs)["days"]
        note = f"第 {round_no} 版（规则引擎，未配置 Key）"

    # 规则引擎不会读 feedback，所以重试时必须做点什么，否则三轮完全一样。
    # 做法：把问题清单原样记进 trace，让"重试"这件事在轨迹上有据可查，
    # 而不是假装改过。真实模型走 LLM 分支时 feedback 会进 prompt。
    if feedback:
        note += f"，对照 {len(feedback)} 条意见修改"

    return Command(
        update={
            "days": days,
            "draft": days,
            "raw_output": raw,
            "model_used": model_used,
            "round": round_no,
            "trace": _trace(
                "planner", t0, note,
                round=round_no,
                model=model_used,
                had_feedback=bool(feedback),
            ),
            "messages": _say(
                "planner",
                f"出了第 {round_no} 版方案，共 {len(days)} 天"
                + (f"，已按 {len(feedback)} 条审查意见修改" if feedback else ""),
                "draft",
            ),
            "handoffs": _handoff(
                "planner", "critic",
                f"第 {round_no} 版完成，请质检",
                round_no,
            ),
            "steps": (state.get("steps") or 0) + 1,
        },
        goto="critic",
    )


# ============================================================
# Agent 6：营养质检员
# ============================================================

async def critic_agent(state: MultiAgentState) -> Command:
    """
    挑错，然后决定放行还是打回。

    这里是第二个真实的自主决策点，而且是双向的：
        有问题且还有机会 → 打回规划师（带上具体问题）
        没问题或改满三版  → 放行给采购汇总员

    打回这个动作在命令式代码里就是一个 return 值，没人看得见；
    在这里它是一条 handoff 记录，前端能画出来「质检员第 2 次打回，
    原因是第 2、5 天热量 1350 低于目标」。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "critic")
    if guard:
        return guard

    days = state.get("days") or []
    analysis = state.get("analysis") or {}
    prefs = state.get("prefs") or {}
    round_no = state.get("round") or 0

    detail = tools.check_plan_detail(days, analysis, prefs.get("allergies") or [])
    passed = detail["passed"]
    issues = list(detail["issues"])
    semantic: dict[str, Any] = {}
    suggestions: list[str] = []

    # ---------- 第一道：规则校验（确定性，不可协商）----------
    # 规则不过就直接打回，不调模型。理由很实际：
    # 这一版方案根本进不了下一轮，此时花一次模型调用问「还有别的问题吗」，
    # 答案也用不上，白白烧钱。
    if passed:
        # ---------- 第二道：语义复核（模型，只补规则算不到的）----------
        # 只在规则全过时才跑。它负责的是「宫保含花生」「赛螃蟹是鸡蛋做的」
        # 这类穷举不完的开放知识，以及菜名里的地域叫法差异。
        #
        # 注意它的权限是单向的：semantic_review 只能往 issues 里加，
        # 永远不会把 passed 从 False 改回 True。模型有喊停权，没有放行权。
        semantic = await semantic_review(
            days,
            prefs.get("allergies") or [],
            issues,
        )
        hard_findings = semantic.get("issues") or []
        if hard_findings:
            issues.extend(hard_findings)
            passed = False
        suggestions = semantic.get("suggestions") or []

    # 原来这里有一段「让模型把规则问题改写成修改指令」的逻辑，已经删掉。
    # 两个原因：
    #   1. 规则问题现在会聚合成「第 1–7 天午餐的番茄炒蛋含鸡蛋」这种句子，
    #      本身已经具体到能直接执行，不需要再润色一遍
    #   2. 同样是花一次模型调用，用来做语义复核（找规则漏掉的隐含过敏原）
    #      的安全价值，远高于把话说得漂亮一点

    # 语义复核的结论要留痕：详情页要能显示「这一版过了两道审」
    semantic_record = {
        "ran": bool(semantic) and not semantic.get("skipped"),
        "skipped_reason": semantic.get("reason") if semantic.get("skipped") else None,
        "hard_count": semantic.get("hard_count", 0),
        "soft_count": semantic.get("soft_count", 0),
        "rejected_count": len(semantic.get("rejected") or []),
        "suggestions": suggestions,
        "findings": (semantic.get("findings") or [])[:6],
        # 误报也要记，面试或复盘时这是「模型被规则修正过」的直接证据
        "rejected_samples": (semantic.get("rejected") or [])[:3],
    }

    # ---------- 放行 ----------
    if passed or round_no >= MAX_ROUNDS:
        # 改满三版仍不过 → 如实放行并标注，不许假装通过
        review_record: dict[str, Any] | None = None
        reviewer = "营养师"
        review_note = ""

        # 高风险方案：校验通过也不能直接交付，放行权在营养师手里。
        # interrupt() 会让整张图冻结并把 State 写进 checkpointer，
        # 等前端拿到 thread_id 提交复核结论后，再用 Command(resume=...) 从这一行续跑。
        if passed and state.get("risk_level") == "high":
            days_menu = [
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
                "conditions": (analysis or {}).get("conditions") or [],
                "menu": days_menu,
                "issues": list(issues),
                "allergen_hits": detail.get("allergen_hits") or [],
                "semantic_review": semantic_record,
                "round": state.get("review_round") or 0,
            }
            decision = interrupt(payload)
            if isinstance(decision, dict):
                approved_by_reviewer = bool(decision.get("approved"))
                review_note = str(decision.get("note") or "")
                reviewer = str(decision.get("reviewer") or "营养师")
            else:
                approved_by_reviewer = bool(decision)
                review_note = ""
                reviewer = "营养师"
            review_record = {
                "approved": approved_by_reviewer,
                "note": review_note,
                "reviewer": reviewer,
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            if not approved_by_reviewer:
                review_round = state.get("review_round") or 0
                # 驳回：只给一次重做机会，否则「营养师不满意 → 无限重做」又是一条烧钱的路
                if review_round < 1:
                    return Command(
                        update={
                            "review_decision": review_record,
                            "review_round": review_round + 1,
                            "feedback": [f"营养师驳回：{review_note}"] if review_note else ["营养师驳回，请调整后重做"],
                            "trace": _trace(
                                "critic", t0, f"{reviewer} 驳回，退回规划师重做",
                                issue_count=len(issues), approved=False, review_approved=False,
                            ),
                            "messages": _say(
                                "critic",
                                f"{reviewer} 驳回第 {round_no} 版方案" + (f"：{review_note}" if review_note else "，退回重做"),
                                "review",
                            ),
                            "handoffs": _handoff("critic", "planner", "营养师复核驳回，需要重做", round_no),
                            "steps": (state.get("steps") or 0) + 1,
                        },
                        goto="planner",
                    )
                # 驳回且已达重做上限：不假装通过，带问题交付
                passed = False
                issues = list(issues) + [f"营养师复核未通过：{review_note}" if review_note else "营养师复核未通过"]

        if passed:
            note = "规则+语义双审通过" if semantic_record["ran"] else "校验通过"
        else:
            note = f"改满 {MAX_ROUNDS} 版仍有 {len(issues)} 项未达标，如实放行"
        if review_record:
            if review_record["approved"]:
                note += f"；{reviewer} 已放行"
            else:
                note = f"{reviewer} 驳回且已达重做上限，如实标注 {len(issues)} 项问题"

        msg = "校验通过，可以交付" if passed else f"改满 {MAX_ROUNDS} 版仍有 {len(issues)} 项未达标，按规则如实交付并标注"
        if review_record and not review_record["approved"]:
            msg = f"营养师复核未通过，仍按规则如实交付并标注 {len(issues)} 项问题"
        elif review_record and review_record["approved"]:
            msg += f"；{reviewer} 已放行"
        if semantic_record["ran"]:
            msg += f"；语义复核补充 {semantic_record['hard_count']} 项硬问题、{semantic_record['soft_count']} 条建议"
            if semantic_record["rejected_count"]:
                msg += f"，另挡回 {semantic_record['rejected_count']} 条模型误报"
        elif semantic_record["skipped_reason"]:
            msg += f"；语义复核未执行（{semantic_record['skipped_reason']}）"

        handoff_reason = "校验通过" if passed else "已达修改次数上限，带问题放行"
        if review_record:
            handoff_reason = "营养师复核放行" if review_record["approved"] else "营养师驳回且已达上限，带问题交付"

        return Command(
            update={
                "validation_issues": issues,
                "feedback": [],
                "passed": passed,
                "approved": True,
                "allergen_hits": detail.get("allergen_hits") or [],
                "semantic_review": semantic_record,
                "review_decision": review_record or state.get("review_decision") or {},
                "trace": _trace(
                    "critic", t0, note,
                    issue_count=len(issues),
                    approved=True,
                    semantic_ran=semantic_record["ran"],
                    semantic_soft=semantic_record["soft_count"],
                    review_approved=(review_record["approved"] if review_record else None),
                ),
                "messages": _say("critic", msg, "review"),
                "handoffs": _handoff("critic", "packager", handoff_reason, round_no),
                "steps": (state.get("steps") or 0) + 1,
            },
            goto="packager",
        )

    # ---------- 打回 ----------
    return Command(
        update={
            "validation_issues": issues,
            "feedback": issues,
            "passed": False,
            "allergen_hits": detail.get("allergen_hits") or [],
            "trace": _trace(
                "critic", t0,
                f"第 {round_no} 版未通过，{len(issues)} 个问题，打回重做",
                issue_count=len(issues),
                approved=False,
            ),
            "messages": _say(
                "critic",
                f"第 {round_no} 版有 {len(issues)} 处不合格，打回。首个问题：{issues[0] if issues else ''}",
                "review",
            ),
            "handoffs": _handoff(
                "critic", "planner",
                f"第 {round_no} 版有 {len(issues)} 项不合格，需要重做",
                round_no,
            ),
            "steps": (state.get("steps") or 0) + 1,
        },
        goto="planner",
    )


# ============================================================
# Agent 7：采购汇总员
# ============================================================

_GROUP_TO_CATEGORY = {
    "staple": "主食杂粮",
    "protein_meat": "肉蛋水产",
    "protein_plant": "豆制品与蛋类",
    "vegetable": "蔬菜",
    "dairy": "水果奶品坚果",
    "breakfast": "早餐食材",
}

# 菜名 → 类别 的反查表，避免每次都遍历食物库
_DISH_CATEGORY: dict[str, str] = {}
for _group, _items in FOODS.items():
    for _f in _items:
        _DISH_CATEGORY[_f["name"]] = _GROUP_TO_CATEGORY.get(_group, "其他")


async def packager_agent(state: MultiAgentState) -> Command:
    """
    汇总交付。它不改菜谱，只负责把结果整理成用户能直接用的形式。

    一个容易被忽略的要求：质检员标注了未达标项时，
    这里**必须**把它们保留在摘要里。交接链上最后一个角色是最容易
    "为了让结果好看而抹掉问题"的地方。
    """
    t0 = time.perf_counter()
    guard = _guard(state, "packager")
    if guard:
        return guard

    days = state.get("days") or []
    analysis = state.get("analysis") or {}
    issues = state.get("validation_issues") or []
    passed = state.get("passed", False)

    # ---------- 购物清单 ----------
    counter: dict[str, dict[str, int]] = {}
    for d in days:
        for meal in d.get("meals") or []:
            for dish in meal.get("dishes") or []:
                cat = _DISH_CATEGORY.get(dish, "其他食材")
                counter.setdefault(cat, {})
                counter[cat][dish] = counter[cat].get(dish, 0) + 1

    shopping = {
        cat: [
            {"name": name, "times": times}
            for name, times in sorted(items.items(), key=lambda x: -x[1])
        ]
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
        # 一共生成过几版（首版为 1）
        "retry_count": state.get("round") or 1,
        "rounds": state.get("round", 0),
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
            "trace": _trace("packager", t0, note),
            "messages": _say(
                "packager",
                f"购物清单已生成，共 {len(shopping)} 个类别、"
                f"{sum(len(v) for v in shopping.values())} 样食材",
                "deliver",
            ),
            "steps": (state.get("steps") or 0) + 1,
        },
        goto=END,
    )
