# -*- coding: utf-8 -*-
"""
LangGraph 状态机最小骨架 —— 把「状态机」这四个字拆开看

    State  = 一个共享记事本，节点之间不互相调用，只读写它
    节点    = 只会写记事本的普通函数（入参 State，出参「我要改哪几个字段」）
    边      = 路线图，规定谁能接谁
    条件边  = 路线图上的岔路口，下一步去哪由记事本里的内容决定

本项目 backend/agent/graph.py 就是这套东西放大了七倍：
State 换成 NutritionState（22 个字段），节点换成七个业务函数，
条件边换成「风险分流」和「校验不过就打回重做」。

运行：D:/conda_envs/rag_langchain/python.exe langgraph_状态机最小骨架.py
预期：走三轮（第 1、2 轮不达标被打回，第 3 轮通过）
"""

import sys
import operator
from typing import Annotated, TypedDict

sys.stdout.reconfigure(encoding="utf-8")

from langgraph.graph import StateGraph, START, END


# ============================================================
# ① State：唯一需要「设计」的东西，其他都是填空
# ============================================================
class S(TypedDict, total=False):
    """
    total=False 表示所有字段都可选。
    因为流程刚启动时只有 tries 一个字段，剩下的要节点一个个填。
    如果设成必填，第一次构造 State 就会报缺字段。
    """

    text: str
    """普通字段：节点返回新值就「覆盖」旧值，只保留最新那次。"""

    logs: Annotated[list, operator.add]
    """
    带 reducer 的字段：节点返回的 list 会和旧 list「拼起来」。
    operator.add 就是 list 的 + 运算。

    为什么要分这两种：logs 是「历史账本」，每轮都该留下痕迹；
    text 是「当前状态」，只关心最新一版。设计 State 时先问自己
    这个字段是账本还是现状，答案决定了加不加 reducer。
    """

    tries: int
    ok: bool


# ============================================================
# ② 节点：普通函数，返回「增量」而不是整个 State
# ============================================================
def write(state: S):
    """
    模拟「生成食谱」这类会产出内容的节点。

    注意返回值只有三个 key，不是整个 State。
    LangGraph 会拿这个 dict 去 merge 进全局 State ——
    这是最容易写错的地方：如果你 here 把整个 state 返回，
    带 reducer 的字段（logs）会被重新合并一遍，导致日志翻倍。
    """
    n = (state.get("tries") or 0) + 1
    return {
        "text": "草稿" + "!" * n,
        "tries": n,
        "logs": [f"write 第{n}稿"],
    }


def check(state: S):
    """模拟「校验节点」：只读结论，不改内容，所以它没权限动 text。"""
    ok = len(state.get("text") or "") >= 5
    return {"ok": ok, "logs": [f"check 判定 {ok}"]}


# ============================================================
# ③ 条件边：一个返回「字符串」的普通函数，不是节点
# ============================================================
def route(state: S) -> str:
    """
    它的返回值必须是 add_conditional_edges 第三个参数里的某个 key。
    写错了不会报错，只是那个分支永远走不到 —— 这是很隐蔽的 bug。
    """
    if state.get("ok"):
        return "done"
    if (state.get("tries") or 0) >= 3:
        return "done"   # 上限兜底：三次不成就认账，别无限循环烧钱
    return "retry"


# ============================================================
# ④ 建图：add_node 注册 + add_edge 连边
# ============================================================
builder = StateGraph(S)

builder.add_node("write", write)     # 第一个参数是节点名，后面路由里用的就是它
builder.add_node("check", check)

builder.add_edge(START, "write")     # START 是虚拟起点，固定从谁开始
builder.add_edge("write", "check")   # 普通边：写完必然去校验

builder.add_conditional_edges(
    "check",                          # 从哪个节点出发
    route,                            # 用哪个函数判断
    {"retry": "write", "done": END},  # 判断结果 → 目标节点。这一行就是「循环」的来源
)

# 编译一次全局复用。编译要做图结构解析和 channel 准备，每次请求都重建是浪费。
graph = builder.compile()


# ============================================================
# ⑤ 调用
# ============================================================
if __name__ == "__main__":
    out = graph.invoke({"tries": 0, "logs": []})
    print("最终 text :", out["text"])
    print("最终 ok   :", out["ok"])
    print("走了几轮  :", out["tries"])
    print("轨迹      :", " -> ".join(out["logs"]))
