"""
LangGraph 单流程引擎（图原生版）。

和上一版的区别，一句话说清：
    上一版：走位写在图里（add_conditional_edges），节点只返回 dict。
    这一版：走位写在节点里（Command(goto=...)），图里只剩一条静态边。

图长这样（→ 为唯一的静态边，其余全是节点运行时自己决定）：

    START → load_profile
              ├─ 用户不存在 ──────────────────────→ END
              └─ 正常 → analyze_health → retrieve_knowledge
                          ├─ 高风险 → safety_guard ┐
                          └─ 常规 ─────────────────┤
                                                   ↓
                                              dispatch_days
                                                   │  Send × 7（并行扇出）
                                                   ↓
                                    plan_day(1..7) ──┬── 归并
                                                   ↓
                                              assemble_days
                                                   ↓
                                              validate_plan
                                ├─ 通过 + 高风险 → human_review（interrupt 挂起）
                                │                     ├─ 放行 → finalize
                                │                     └─ 驳回 → dispatch_days
                                ├─ 通过 ─────────────→ finalize
                                ├─ 不通过且还有次数 ─→ dispatch_days
                                └─ 次数用尽 ─────────→ finalize

三处「普通编排做不到」的地方，也是这一版存在的理由：
    1. Send 扇出      —— 7 天同时生成，不是 for 循环串行
    2. interrupt 挂起 —— 高风险食谱冻结等营养师，resume 从断点续跑
    3. Command 路由   —— 节点自己决定下一棒，加角色不用改图
"""

from __future__ import annotations

import uuid

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from ..core.vector_store import vector_store
from ..knowledge_base.docs import KNOWLEDGE_DOCS
from .nodes import (
    analyze_health_node,
    assemble_days_node,
    dispatch_days_node,
    finalize_node,
    human_review_node,
    load_profile,
    plan_day_node,
    retrieve_knowledge_node,
    safety_guard_node,
    validate_plan_node,
)
from .state import NutritionState, initial_state

# 节点名的中文标签，给前端画进度条用。
# 单独抽出来，避免前端和后端各写一份中文名导致对不上
NODE_LABELS: dict[str, str] = {
    "load_profile": "加载用户档案",
    "analyze_health": "分析体检指标",
    "retrieve_knowledge": "检索营养知识库",
    "safety_guard": "高风险安全闸",
    "dispatch_days": "拆分工单（7 路并行）",
    "plan_day": "生成单日食谱",
    "assemble_days": "归并 7 天食谱",
    "validate_plan": "营养指标校验",
    "human_review": "营养师复核",
    "finalize": "汇总购物清单",
}

# checkpointer 必须是「全局同一个实例」。
# 原因：resume 是一次全新的 HTTP 请求，它要读到上一次请求留下的挂起态。
# 如果每次跑图都 new 一个 MemorySaver，第二次请求就找不到那份存档了，
# interrupt 恢复会直接报 "thread not found"。
CHECKPOINTER = MemorySaver()


def build_meal_plan_graph():
    """
    建图。注意这里**一条业务边都没有** —— 只有 START → load_profile。

    为什么可以没有边：每个节点返回 Command(goto=...)，走位是运行时决定的。
    图结构退化成一个「节点注册表 + 共享 State」，这正是 agent 和 workflow 的分野。

    代价也要说清楚：走位不在图里，就没法只看 graph.py 知道全貌，
    得顺着每个节点的 goto 读一遍。图越复杂，这个代价越明显 ——
    所以多 Agent 版本才额外配了轮次闸和步数闸来兜底。
    """
    builder = StateGraph(NutritionState)

    builder.add_node("load_profile", load_profile)
    builder.add_node("analyze_health", analyze_health_node)
    builder.add_node("retrieve_knowledge", retrieve_knowledge_node)
    builder.add_node("safety_guard", safety_guard_node)
    builder.add_node("dispatch_days", dispatch_days_node)
    builder.add_node("plan_day", plan_day_node)
    builder.add_node("assemble_days", assemble_days_node)
    builder.add_node("validate_plan", validate_plan_node)
    builder.add_node("human_review", human_review_node)
    builder.add_node("finalize", finalize_node)

    # 全图只有两条静态边，一条是入口，一条是扇入的归并点。
    #
    # 为什么归并必须写成边而不是 Command：
    # 7 个分支如果各自 goto="assemble_days"，这个节点会被触发 7 次（每个分支一次），
    # 而我们要的是「等 7 个都回来，再合成一次」。
    # LangGraph 的语义是：凡是多个上游指向同一个节点，那个节点会在下一个超步
    # 只执行一次，输入是所有分支合并后的 State —— 这正是 map-reduce 的 join。
    builder.add_edge(START, "load_profile")
    builder.add_edge("plan_day", "assemble_days")

    return builder.compile(checkpointer=CHECKPOINTER)


# 编译一次，全局复用。
# 编译有成本（要解析图结构、准备 channel），每次请求都重建是浪费
meal_plan_graph = build_meal_plan_graph()


# ============================================================
# 对外调用接口
# ============================================================

def new_thread_id(user_id: int) -> str:
    """
    生成一次运行的线程 id。

    为什么要带 uuid 而不是只用 user_id：
    同一个用户可能同时生成两份食谱（换了个口味试试）。
    如果 thread_id 相同，两份任务的状态会在 checkpoint 里互相覆盖，
    出现"A 的食谱里混进了 B 的反馈"这种灵异 bug。

    挂起场景下它还有第二层作用：thread_id 就是「待审批工单号」，
    营养师点"通过"时靠它找回那份被冻结的 State。
    """
    return f"mealplan-{user_id}-{uuid.uuid4().hex[:12]}"


async def ensure_knowledge_ready() -> dict:
    """
    确保知识库索引已经建好。

    为什么图里要管知识库的事：retrieve_knowledge 依赖向量索引。
    应用正常启动时 FastAPI 的 lifespan 已经灌好了，但写脚本单独跑图时
    没有 lifespan，索引是空的 —— 表现为「检索到 0 条知识」，
    而流程不报错、照样出菜谱。

    stats 里 chunks 大于 0 就跳过，重复调用不会重建索引。
    """
    try:
        stats = vector_store.stats()
        if stats.get("chunks"):
            return stats
        return await vector_store.ensure_indexed(KNOWLEDGE_DOCS)
    except Exception:
        # 索引建不起来也不能让流程挂掉 —— 没有知识依据照样能出方案
        return {"mode": "unavailable", "chunks": 0, "note": "索引初始化失败"}


def extract_interrupt(state: dict) -> dict | None:
    """
    从运行结果里取出「挂起信息」。

    LangGraph 在 interrupt 时会把 Interrupt 对象塞进返回值的 __interrupt__ 键里。
    它不是一个异常 —— 图是正常停下的，State 也是完整的，
    只是「还有一棒没交出去」。所以这里返回 None / 字典，而不是 raise。
    """
    raw = (state or {}).get("__interrupt__")
    if not raw:
        return None
    item = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
    return {
        "value": getattr(item, "value", item),
        "id": getattr(item, "id", None),
    }


async def run_meal_plan(
    user_id: int,
    plan_name: str = "智能周食谱",
    thread_id: str | None = None,
) -> tuple[NutritionState, str]:
    """
    一次性跑完整个工作流，返回 (最终 State, thread_id)。

    用 ainvoke 而不是 invoke：节点都是 async 的（里面有网络请求和数据库操作），
    用同步版会阻塞事件循环，导致并发生成时互相卡住。

    注意：如果中途撞上 human_review，这里会「正常返回」一个带 __interrupt__ 的状态，
    而不是抛异常。调用方必须检查 extract_interrupt() —— 忘了检查，
    就会把一份没经过营养师放行的食谱当成完成了。
    """
    await ensure_knowledge_ready()
    tid = thread_id or new_thread_id(user_id)
    config = {"configurable": {"thread_id": tid}}
    state = initial_state(user_id, plan_name)

    result = await meal_plan_graph.ainvoke(state, config=config)
    return result, tid


async def resume_meal_plan(thread_id: str, decision: dict) -> NutritionState:
    """
    从挂起点继续跑。

    这里传的是 Command(resume=...) 而不是一个新 State ——
    区别很关键：新 State 等于重开一局，resume 是「回到那张冻结的存档上按继续」。
    前者会把体检分析、检索结果、已经生成好的 7 天食谱全部重做一遍（还多花一次模型钱），
    后者只从 interrupt 那一行往下走。

    恢复后节点会从 human_review 的开头重新执行（这是 LangGraph 的约定），
    所以 human_review 里 interrupt 之前只能有纯计算，不能写库、不能发外部请求。
    """
    config = {"configurable": {"thread_id": thread_id}}
    return await meal_plan_graph.ainvoke(Command(resume=decision), config=config)


async def get_snapshot(thread_id: str):
    """
    读某次运行的存档快照。

    用途有两个：
        1. 审批页刷新后，还能把「待审批的那份菜单」重新展示出来
        2. 排查问题时回看任意一步的 State，而不是只能看最后结果
    """
    config = {"configurable": {"thread_id": thread_id}}
    return await meal_plan_graph.aget_state(config)


async def stream_meal_plan(
    user_id: int,
    plan_name: str = "智能周食谱",
    thread_id: str | None = None,
):
    """
    流式跑工作流，每完成一个节点就 yield 一次。

    这是前端"Agent 正在思考"进度的来源 —— 用户能看到
    "分析体检指标 ✓ → 检索知识库 ✓ → 生成第 3 天…" 这样一步步推进，
    而不是对着转圈白等 20 秒。

    stream_mode="updates" 的含义：
    每个节点执行完，yield 一个 {节点名: 该节点返回的更新} 的字典。

    额外一条：interrupt 会以一个特殊 key `__interrupt__` 出现在流里。
    这里不改写它、原样往上抛，由路由层决定怎么推给前端 ——
    编排层不该知道"前端长什么样"。
    """
    await ensure_knowledge_ready()
    tid = thread_id or new_thread_id(user_id)
    config = {"configurable": {"thread_id": tid}}
    state = initial_state(user_id, plan_name)

    async for chunk in meal_plan_graph.astream(state, config=config, stream_mode="updates"):
        # chunk 形如 {"analyze_health": {...}} 或 {"__interrupt__": (Interrupt(...),)}
        for node_name, update in chunk.items():
            if node_name == "__interrupt__":
                item = update[0] if isinstance(update, (list, tuple)) and update else update
                yield "__interrupt__", {"value": getattr(item, "value", item)}, tid
            else:
                yield node_name, update, tid
