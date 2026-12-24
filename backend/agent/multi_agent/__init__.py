"""
多 Agent 饮食规划系统。

七个角色用 Command(goto=...) 自主移交，路径不写在图里，写在运行时的判断里。

    from backend.agent.multi_agent import run_multi_agent, stream_multi_agent
"""

from .graph import (
    AGENT_LABELS,
    extract_interrupt,
    extract_snapshot_interrupt,
    get_snapshot,
    multi_agent_graph,
    new_thread_id,
    resume_multi_agent,
    run_multi_agent,
    stream_multi_agent,
)
from .prompts import AGENT_ROLES
from .state import MultiAgentState, initial_state

__all__ = [
    "AGENT_LABELS",
    "AGENT_ROLES",
    "MultiAgentState",
    "extract_interrupt",
    "extract_snapshot_interrupt",
    "get_snapshot",
    "initial_state",
    "multi_agent_graph",
    "new_thread_id",
    "resume_multi_agent",
    "run_multi_agent",
    "stream_multi_agent",
]
