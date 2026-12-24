"""
多 Agent 版本的共享状态。

状态字段分两类（这两类也是多 Agent 协作相对普通工作流多出来的信息）：

【一】agent 之间的「对话记录」
    handoffs      谁把活交给了谁、为什么交 —— 这是多 Agent 的证据
    messages      各 agent 说的话（分析结论 / 检索意图 / 审查意见）
    这两个都用 operator.add 累加，重试时不会覆盖掉前面几轮的记录。

【二】规划轮次与放行状态
    round         当前是第几版方案（critic 每打回一次 +1）
    approved      critic 是否放行
    steps         全图步数，防止 agent 之间无限来回移交

为什么沿用了原来一大半字段（user / report / analysis / days …）：
前端、数据库、SSE 都按这套字段读，换字段等于同时改三层。
多 Agent 改造应该只改「谁来决定下一步」，不该顺手把数据契约也换掉。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class MultiAgentState(TypedDict, total=False):
    """多 Agent 系统在 agent 之间流转的全部数据。"""

    # ============ 输入 ============
    user_id: int
    plan_name: str

    # ============ intake（档案管理员）============
    user: dict[str, Any]
    report: dict[str, Any]
    prefs: dict[str, Any]

    # ============ analyst（体检分析师）============
    analysis: dict[str, Any]
    risk_level: str

    # ============ researcher（知识检索员）============
    retrieved: list[dict]
    citations: list[dict]
    retrieval_queries: Annotated[list[str], operator.add]  # 它自己想了哪些查询词

    # ============ planner（食谱规划师）============
    days: list[dict]
    draft: list[dict]          # 当前这一版方案，critic 审的就是它
    raw_output: str
    model_used: str

    # ============ critic（营养质检员）============
    validation_issues: list[str]   # 最新一轮的问题，覆盖语义
    feedback: list[str]            # 打回时带给 planner 的修改意见
    passed: bool
    # 规则层查出的过敏原命中明细（第几天、哪一餐、命中了哪个词、证据来自哪里）
    allergen_hits: list[dict]
    # 语义复核（第二道审）的结论。规则审是确定性的，语义审是模型补充，
    # 两者分开记录，才能说清「这一版是靠规则过的还是靠模型看过的」
    semantic_review: dict[str, Any]

    # ============ packager（采购汇总员）============
    shopping_list: dict[str, list]
    summary: dict[str, Any]

    # ============ 多 Agent 特有 ============
    round: int                                   # 第几版方案
    approved: bool                               # critic 是否放行
    steps: int                                   # 全图步数保护
    # ============ 营养师人工复核（高风险方案）============
    # 高风险且校验通过的方案，在 critic 里用 interrupt() 冻结等营养师放行/驳回
    review_decision: dict[str, Any]              # 复核结论（approved/note/reviewer/at）
    review_round: int                            # 营养师驳回了几次（最多重做 1 次）
    handoffs: Annotated[list[dict], operator.add]     # 移交记录（累加）
    messages: Annotated[list[dict], operator.add]     # agent 发言记录（累加）

    # ============ 贯穿全程 ============
    trace: Annotated[list[dict], operator.add]
    error: str


def initial_state(user_id: int, plan_name: str = "智能周食谱") -> MultiAgentState:
    """
    构造初始状态。

    所有 Annotated[list, operator.add] 的字段都必须显式给空列表，
    否则第一次合并时 reducer 没有可加的初始值。
    """
    return {
        "user_id": user_id,
        "plan_name": plan_name,
        "trace": [],
        "handoffs": [],
        "messages": [],
        "retrieval_queries": [],
        "round": 0,
        "steps": 0,
        "validation_issues": [],
        "feedback": [],
        "approved": False,
        "review_decision": {},
        "review_round": 0,
    }
