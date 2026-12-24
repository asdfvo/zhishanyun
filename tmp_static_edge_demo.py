"""
静态边到底有什么用 —— 用三组对照实验把它逼出来。

实验思路：
    既然"全图只留一条静态边"听起来像是"几乎不用边"，
    那就把边删到零，看引擎会不会答应。
    如果删到零还能跑，说明那条边确实没用；
    如果删到零直接炸，那条边就是"入场券"，不是"流程"。

跑法（Windows）：
    D:/conda_envs/rag_langchain/python.exe tmp_static_edge_demo.py
"""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command


class S(TypedDict, total=False):
    log: list[str]


# 两个节点，都是"走位写在节点里"的写法：返回 Command，图里不用画边
def node_a(state: S):
    return Command(update={"log": (state.get("log") or []) + ["a"]}, goto="b")


def node_b(state: S):
    return Command(update={"log": (state.get("log") or []) + ["b"]}, goto=END)


def build(edges: list[tuple[str, str]]):
    """按传入的边清单建图，边清单为空就是"一条边都没有"。"""
    g = StateGraph(S)
    g.add_node("a", node_a)
    g.add_node("b", node_b)
    for src, dst in edges:
        g.add_edge(src, dst)
    return g


print("=" * 60)
print("实验 1：一条边都不加（两个节点都返回 Command）")
print("=" * 60)
try:
    g1 = build([]).compile()
    out = g1.invoke({"log": []})
    print("编译成功，运行结果：", out)
except Exception as e:
    print(f"✗ 失败：{type(e).__name__}")
    print(f"  {e}")

print()
print("=" * 60)
print("实验 2：只加 START → a 这一条静态边")
print("=" * 60)
try:
    g2 = build([(START, "a")]).compile()
    out = g2.invoke({"log": []})
    print("编译成功，运行结果：", out)
    print("→ 后续 a→b、b→END 都没画边，靠 Command(goto=...) 走完")
except Exception as e:
    print(f"✗ 失败：{type(e).__name__}")
    print(f"  {e}")

print()
print("=" * 60)
print("实验 3：a 既有静态边 a → b，又在节点里 goto='b'（两种声明打架）")
print("=" * 60)
try:
    g3 = build([(START, "a"), ("a", "b")]).compile()
    out = g3.invoke({"log": []})
    print("编译成功，运行结果：", out)
except Exception as e:
    print(f"✗ 失败：{type(e).__name__}")
    print(f"  {e}")

print()
print("=" * 60)
print("实验 4：静态边走 a → END，但节点里 goto='b'（静态边把路改掉了？）")
print("=" * 60)


def node_a_bad(state: S):
    # 故意和静态边冲突：边上写着去 END，节点却想去 b
    return Command(update={"log": (state.get("log") or []) + ["a"]}, goto="b")


try:
    g4 = StateGraph(S)
    g4.add_node("a", node_a_bad)
    g4.add_node("b", node_b)
    g4.add_edge(START, "a")
    g4.add_edge("a", END)
    g4 = g4.compile()
    out = g4.invoke({"log": []})
    print("编译成功，运行结果：", out)
    print("→ 看 log 里有没有 b，就知道谁说了算")
except Exception as e:
    print(f"✗ 失败：{type(e).__name__}")
    print(f"  {e}")
