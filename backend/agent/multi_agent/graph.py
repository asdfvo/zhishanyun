"""
多 Agent 系统的图定义与执行入口。

这个文件里最值得看的地方，是**边几乎没有**。

整张图只有一条静态边：
    add_edge(START, "intake")

剩下的路怎么走，全部由每个 agent 返回的 Command(goto=...) 决定。
这是「工作流」和「多 Agent」的分界线 ——
不是节点数量，不是有没有 LLM，是路径在编译期写死还是在运行时决定。
"""

from __future__ import annotations

import uuid

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from ...core.vector_store import vector_store
from ...knowledge_base.docs import KNOWLEDGE_DOCS
from .agents import (
    analyst_agent,
    critic_agent,
    intake_agent,
    packager_agent,
    planner_agent,
    researcher_agent,
    safety_officer_agent,
)
from .state import MultiAgentState, initial_state

# 七个 Agent 的中文名。给前端画协作图用。
AGENT_LABELS: dict[str, str] = {
    "intake": "档案管理员",
    "analyst": "体检分析师",
    "researcher": "知识检索员",
    "safety_officer": "安全审查员",
    "planner": "食谱规划师",
    "critic": "营养质检员",
    "packager": "采购汇总员",
}


def build_multi_agent_graph():
    """
    建图并编译。

    注意每个节点都是 add_node 加进去的，但**一个 add_edge 都没有**
    （除了 START 指向入口）。
    编译是成功的 —— 因为 LangGraph 会静态扫描每个节点的返回值类型，
    发现它们返回 Command，就认为这些节点的去向由运行时决定，
    不需要在图上预先画边。
    """
    builder = StateGraph(MultiAgentState)

    builder.add_node("intake", intake_agent)
    builder.add_node("analyst", analyst_agent)
    builder.add_node("researcher", researcher_agent)
    builder.add_node("safety_officer", safety_officer_agent)
    builder.add_node("planner", planner_agent)
    builder.add_node("critic", critic_agent)
    builder.add_node("packager", packager_agent)

    # 唯一的一条边：入口是谁。
    # 之后的所有跳转都写在各 agent 的 Command(goto=...) 里。
    builder.add_edge(START, "intake")

    # checkpointer 会在每个 agent 执行后把完整 State 存档。
    # 多 Agent 场景下这个更重要：出问题时可以回看"第 2 版方案交给质检员时
    # 它看到的到底是什么"，而不是只能看最终结果猜。
    return builder.compile(checkpointer=MemorySaver())


multi_agent_graph = build_multi_agent_graph()


async def ensure_knowledge_ready() -> dict:
    """
    确保知识库索引已经建好。

    为什么 LangGraph 的图里要管知识库的事：
    检索员手上的 search_knowledge 工具依赖索引。应用正常启动时
    FastAPI 的 lifespan 会提前把索引灌好，但写脚本单独跑图、
    或者在冷启动的第一个请求上，索引可能还是空的 —— 表现为
    「检索到 0 条知识」，而流程不报错、照样出菜谱，属于最难发现的那种问题：
    系统看起来正常，只是所有建议都没有依据了。

    所以在这里兜一次底。stats 里 chunks 大于 0 就跳过，不会重复构建。
    """
    try:
        stats = vector_store.stats()
        if stats.get("chunks"):
            return stats
        return await vector_store.ensure_indexed(KNOWLEDGE_DOCS)
    except Exception:
        # 索引建不起来也不能让整个流程挂掉 —— 没有知识依据照样能出方案，
        # 只是引用为空，前端会显示"无引用"
        return {"mode": "unavailable", "chunks": 0, "note": "索引初始化失败"}


def new_thread_id(user_id: int) -> str:
    """
    生成线程 id。带 uuid 是为了避免同一用户并发生成时
    两份任务在 checkpoint 里互相覆盖。
    """
    return f"multiagent-{user_id}-{uuid.uuid4().hex[:12]}"


async def run_multi_agent(
    user_id: int,
    plan_name: str = "智能周食谱",
    thread_id: str | None = None,
) -> tuple[MultiAgentState, str]:
    """一次性跑完，返回 (最终状态, thread_id)。"""
    await ensure_knowledge_ready()
    tid = thread_id or new_thread_id(user_id)
    config = {"configurable": {"thread_id": tid}}
    state = initial_state(user_id, plan_name)
    result = await multi_agent_graph.ainvoke(state, config=config)
    return result, tid


def extract_interrupt(state: dict) -> dict | None:
    """
    从运行结果里取出「挂起信息」。

    LangGraph 在 interrupt 时会把 Interrupt 对象塞进返回值的 __interrupt__ 键里，
    它不是一个异常 —— 图是正常停下的，State 也是完整的，只是「还有一棒没交出去」。
    """
    raw = (state or {}).get("__interrupt__")
    if not raw:
        return None
    item = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
    return {
        "value": getattr(item, "value", item),
        "id": getattr(item, "id", None),
    }


def extract_snapshot_interrupt(snap) -> dict | None:
    """
    从 checkpointer 快照里取出挂起信息。

    注意：ainvoke 的返回值里 __interrupt__ 在顶层，但 aget_state 的快照
    把中断放在 snapshot.interrupts / snapshot.tasks[i].interrupts 里，
    不在 values 里。审批页刷新后要靠这个函数把待审批菜单捞回来。
    """
    pending = extract_interrupt(dict(getattr(snap, "values", None) or {}))
    if pending:
        return pending

    items = getattr(snap, "interrupts", None) or ()
    if items:
        item = items[0] if isinstance(items, (list, tuple)) else items
        return {"value": getattr(item, "value", item), "id": getattr(item, "id", None)}

    for task in getattr(snap, "tasks", ()) or ():
        ints = getattr(task, "interrupts", None) or ()
        if ints:
            item = ints[0]
            return {"value": getattr(item, "value", item), "id": getattr(item, "id", None)}
    return None


async def resume_multi_agent(thread_id: str, decision: dict) -> MultiAgentState:
    """
    从营养师复核的挂起点继续跑。

    传 Command(resume=...) 而不是新 State：新 State 等于重开一局，
    resume 是「回到冻结的存档按继续」—— 前面已完成的体检分析、检索、
    7 天食谱都不重算，只从 critic 里的 interrupt 那一行往下走。
    """
    config = {"configurable": {"thread_id": thread_id}}
    return await multi_agent_graph.ainvoke(Command(resume=decision), config=config)


async def get_snapshot(thread_id: str):
    """读某次运行的存档快照，用于审批页刷新后恢复待审批菜单，以及排查问题。"""
    config = {"configurable": {"thread_id": thread_id}}
    return await multi_agent_graph.aget_state(config)


async def stream_multi_agent(
    user_id: int,
    plan_name: str = "智能周食谱",
    thread_id: str | None = None,
):
    """
    流式跑，每完成一个 agent 就 yield 一次：(agent 名, 该 agent 的更新, thread_id)。

    额外一条：高风险方案在 critic 里触发 interrupt 时，流里会出现
    `__interrupt__` 这个特殊 key。这里把它规整成 {"value": 待复核内容}
    原样往上抛，由路由层决定怎么推给前端 —— 编排层不该知道前端长什么样。
    """
    await ensure_knowledge_ready()
    tid = thread_id or new_thread_id(user_id)
    config = {"configurable": {"thread_id": tid}}
    state = initial_state(user_id, plan_name)

    async for chunk in multi_agent_graph.astream(state, config=config, stream_mode="updates"):
        # chunk 形如 {"analyst": {"analysis": {...}, "handoffs": [...], "trace": [...]}}
        # 或 {"__interrupt__": (Interrupt(...),)} —— 高风险方案等营养师复核
        for agent_name, update in chunk.items():
            if agent_name == "__interrupt__":
                item = update[0] if isinstance(update, (list, tuple)) and update else update
                yield "__interrupt__", {"value": getattr(item, "value", item)}, tid
            else:
                yield agent_name, update, tid
