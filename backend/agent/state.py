"""
LangGraph 的共享状态定义。

理解这个文件是理解整个 Agent 的钥匙，说清三件事：

【一】为什么要有 State
LangGraph 的节点之间不直接互相调用，它们只读写一个共享的 State。
上一个节点的输出写在 State 里，下一个节点从 State 里读。
这样每个节点都是「纯函数」：给定 State，产出 State 的一部分更新。
好处是任何一个节点都可以单独测试、单独替换，不用管它前后是谁。

【二】total=False 是什么意思
表示所有字段都是可选的。因为流程刚进入时只有 user_id，
后面的字段是节点一个个填进去的。如果设成必填，第一个节点就没法构造 State 了。

【三】Annotated + reducer —— 这是最容易搞错的地方
默认情况下，节点返回 {"trace": [...]} 会「覆盖」旧值。
但 trace（执行轨迹）需要「累加」，每个节点都要往里加一条。
所以写成：
    trace: Annotated[list, operator.add]
operator.add 就是 list 的 + 运算，LangGraph 看到这个标注，
就会把新返回的 list 和旧 list 拼起来，而不是替换。
这就是 reducer —— 决定"同一个 key 被多次写入时怎么合并"。

validation_issues 反过来，它每次都该被最新的校验结果覆盖（旧问题解决了就不该残留），
所以不加 reducer，用默认的覆盖语义。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class NutritionState(TypedDict, total=False):
    """工作流在节点之间传递的全部数据。"""

    # ============ 输入（外部传进来）============
    user_id: int
    plan_name: str

    # ============ load_profile 节点填充 ============
    user: dict[str, Any]          # 用户基础资料（性别/年龄/身高/体重/BMI/健康目标）
    report: dict[str, Any]        # 最新一次体检报告
    prefs: dict[str, Any]         # 口味偏好

    # ============ analyze_health 节点填充 ============
    analysis: dict[str, Any]      # 规则引擎算出的完整分析（含 risk_flags / 营养目标 / 禁忌）
    risk_level: str               # low / medium / high，供条件边分流用

    # ============ retrieve_knowledge 节点填充 ============
    retrieved: list[dict]         # 检索到的知识片段（含正文和分数）
    citations: list[dict]         # 精简后的引用信息，给前端展示"依据来源"

    # ============ 扇出分支填充（7 个并行分支各写一条）============
    # 为什么这里必须用 reducer：7 个分支是并行跑的，谁先跑完不知道。
    # 如果按普通字段处理，后写的会覆盖先写的，最后只剩一天的食谱。
    # 每条记录自带 day 和 attempt，assemble_days 再按「天」取最新一版拼回去。
    day_results: Annotated[list[dict], operator.add]

    # ============ assemble_days 节点填充 ============
    days: list[dict]              # 7 天食谱（排好序的最终版）
    raw_output: str               # 模型原始输出（出问题时排查用）
    model_used: str               # 实际用的大模型名 / "rule-engine"

    # ============ human_review 节点填充（人工闸）============
    review_required: bool         # 是否被判定为需要人工审批
    review_payload: dict[str, Any]  # 递给营养师看的东西（菜单摘要、问题清单）
    review_decision: dict[str, Any]  # 营养师的决定 {approved, note, reviewer}
    review_round: int             # 被驳回后重做的次数（上限 1 次）

    # ============ validate_plan 节点填充 ============
    validation_issues: list[str]  # 本次校验发现的问题（每次覆盖，不累加）
    feedback: list[str]           # 传给下一轮生成的修正意见
    retry_count: int              # 已经生成过几次（用于判断还要不要重试）
    passed: bool                  # 最终是否通过校验
    # 安全审查的两层证据：规则层命中明细 + 语义复核结论。
    # 和多 Agent 版保持同名字段，落库和前端渲染才能共用一套逻辑。
    allergen_hits: list[dict]
    semantic_review: dict[str, Any]

    # ============ finalize 节点填充 ============
    shopping_list: dict[str, list]  # 按类别聚合的购物清单
    summary: dict[str, Any]         # 统计摘要（总热量均值、达标情况等）

    # ============ 贯穿全程 ============
    # 节点执行轨迹。用 operator.add 做累加合并 ——
    # 这是 LangGraph reducer 的典型用法，也是"能回放 Agent 走位"的基础
    trace: Annotated[list[dict], operator.add]
    error: str


def initial_state(user_id: int, plan_name: str = "智能周食谱") -> NutritionState:
    """
    构造初始 State。

    显式给 trace 一个空列表而不是省略，是因为 reducer 在第一次合并时
    需要一个可加的初始值；省略虽然多数情况也能跑，但不够明确。
    """
    return {
        "user_id": user_id,
        "plan_name": plan_name,
        "trace": [],
        "retry_count": 0,
        "validation_issues": [],
    }
