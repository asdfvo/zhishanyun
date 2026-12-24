"""
食谱生成接口（含 SSE 流式进度推送）。

两个生成接口的区别：
    /generate  同步返回，等全部跑完才回结果。简单，但用户要干等十几秒（大模型更久）。
    /stream    SSE 流式，每完成一个节点就推一条消息。用户能看到 Agent 一步步在干什么。

SSE 是什么：
Server-Sent Events，服务器单向往客户端推文本流。
比 WebSocket 轻——不需要握手协议、不需要双向、就是一个不关闭的 HTTP 响应。
它天生适合"服务端持续汇报进度"这种场景，正好匹配 LangGraph 的 astream。

为什么不用 WebSocket：
本场景只需要服务端推、客户端听，没有客户端持续发消息的需求。
用 WebSocket 属于拿加特林打蚊子，还得处理心跳、重连、连接管理。
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..agent.graph import (
    NODE_LABELS,
    extract_interrupt,
    get_snapshot,
    meal_plan_graph,
    new_thread_id,
    resume_meal_plan,
    run_meal_plan,
    stream_meal_plan,
)
from ..agent.multi_agent import (
    AGENT_LABELS,
    AGENT_ROLES,
    multi_agent_graph,
    stream_multi_agent,
)
from ..agent.multi_agent import run_multi_agent as run_multi_agent_flow
from ..core.database import SessionLocal, get_db
from ..core.models import MealPlan, User
from ..core.schemas import MealPlanBrief, MealPlanOut
from .deps import ok, require_user

router = APIRouter(prefix="/api/meal-plans", tags=["智能食谱"])

# 工作流总节点数（用于算进度百分比）
TOTAL_STEPS = len(NODE_LABELS)


# ============================================================
# 两套引擎：多 Agent 版本 与 单流程版本
# ============================================================

def _resolve_engine(name: str) -> dict:
    """
    按名字选一套引擎。

    为什么保留两套：多 Agent 版本是主推，但单流程版本不能删 ——
    它是"同一个业务、两种编排方式"的对照物。面试或技术评审时，
    能当场把同一份需求跑出两种架构，比嘴上讲区别有说服力得多。

    两套的 State 字段、trace 结构、SSE 事件格式完全一致，
    所以下面的路由代码不需要写两遍。
    """
    if name == "workflow":
        return {
            "name": "workflow",
            "labels": NODE_LABELS,
            "total": len(NODE_LABELS),
            "run": run_meal_plan,
            "stream": stream_meal_plan,
            "graph": meal_plan_graph,
            "thread": new_thread_id,
        }
    from ..agent.multi_agent import new_thread_id as new_multi_thread_id

    return {
        "name": "multi",
        "labels": AGENT_LABELS,
        "total": len(AGENT_LABELS),
        "run": run_multi_agent_flow,
        "stream": stream_multi_agent,
        "graph": multi_agent_graph,
        "thread": new_multi_thread_id,
    }


def _save_plan(state: dict, user_id: int, plan_name: str, thread_id: str) -> MealPlan:
    """
    把工作流的最终 State 落库。

    为什么要存 agent_trace 而不只是最终的 7 天食谱：
    这份项目最有价值的调试信息就是"Agent 走了哪几步、重试了几次、哪一步慢"。
    用户反馈"生成的食谱不对"时，看 trace 就能判断是
    体检分析错了、检索没命中、还是模型没遵守 prompt。
    不存的话，问题永远只能靠猜。
    """
    db = SessionLocal()
    try:
        summary = state.get("summary") or {}

        plan = MealPlan(
            user_id=user_id,
            plan_name=plan_name,
            status="completed" if state.get("days") else "failed",
            days={"days": state.get("days") or []},
            shopping_list=state.get("shopping_list") or {},
            health_analysis={
                "bmi": (state.get("analysis") or {}).get("bmi"),
                "risk_level": state.get("risk_level"),
                "risk_flags": (state.get("analysis") or {}).get("risk_flags", []),
                "nutrition_targets": (state.get("analysis") or {}).get("nutrition_targets", {}),
                "medical_alert": (state.get("analysis") or {}).get("medical_alert"),
                "summary": summary,
                # 多 Agent 版本专有：谁把活交给了谁、因为什么。
                # 单流程版本这两项是空列表。前端可以据此画"协作链"，
                # 也可以完全忽略 —— 不影响原有渲染。
                "agent_handoffs": state.get("handoffs") or [],
                "agent_messages": state.get("messages") or [],
                "rounds": state.get("round"),
                # 安全审查的两层证据分开存：
                # allergen_hits 是规则层的确定性命中（可以写进报告、可以审计）
                # semantic_review 是模型层的语义复核（含它报错被规则挡回的记录）
                "allergen_hits": state.get("allergen_hits") or [],
                "semantic_review": state.get("semantic_review") or {},
                # 人工复核结论也要落库：这是"谁批准了这份医疗建议"的凭证，
                # 只放在内存里等于没有审计记录。
                "review_decision": state.get("review_decision") or {},
            },
            risk_level=state.get("risk_level"),
            # 字段名叫 retry_count，但语义是「一共生成过几版」（单流程那边也是这个语义：
            # 首次生成后值为 1）。多 Agent 版本用 round 换算，保持两边一致，
            # 否则前端"生成 N 次"会显示成 0
            retry_count=(
                state.get("retry_count")
                if state.get("retry_count") is not None
                else (state.get("round") or 1)
            ),
            agent_trace=state.get("trace") or [],
            rag_citations=state.get("citations") or [],
            model_used=state.get("model_used"),
            error_message=state.get("error"),
        )
        db.add(plan)
        db.commit()
        db.refresh(plan)

        # 提前把需要的标量值取出来。ORM 对象一旦离开 session 就会过期，
        # 在路由里再访问 plan.id 会抛 DetachedInstanceError
        _ = plan.id
        db.expunge(plan)
        return plan
    finally:
        db.close()


def _result_payload(state: dict, plan: MealPlan, engine_name: str, thread_id: str) -> dict:
    """
    组装「生成完成」的统一返回体。

    为什么单独抽一个函数：同步接口和人工复核接口的返回格式必须一模一样，
    否则前端要写两套解析。这种"同一份数据两个出口"的地方最容易慢慢长歪，
    抽出来只有一处需要改。
    """
    return {
        "plan_id": plan.id,
        "plan_name": plan.plan_name,
        "engine": engine_name,
        "days": state.get("days"),
        "shopping_list": state.get("shopping_list"),
        "summary": state.get("summary"),
        "citations": state.get("citations"),
        "agent_trace": state.get("trace"),
        "handoffs": state.get("handoffs") or [],
        "messages": state.get("messages") or [],
        "model_used": state.get("model_used"),
        "risk_level": state.get("risk_level"),
        "retry_count": plan.retry_count,
        "allergen_hits": state.get("allergen_hits") or [],
        "semantic_review": state.get("semantic_review") or {},
        "review_decision": state.get("review_decision") or {},
        "thread_id": thread_id,
    }


@router.post("/generate/{user_id}", summary="生成周食谱（同步）")
async def generate(
    user_id: int,
    plan_name: str = Query(default="智能周食谱"),
    engine: str = Query(default="multi", description="multi=多Agent编排，workflow=单流程编排"),
    user: User = Depends(require_user),
):
    """
    同步生成：一直等到工作流跑完才返回。

    适合：脚本调用、自动化测试、以及前端"我就想要个结果不关心过程"的场景。
    缺点是大模型生成时可能要等 30 秒以上，HTTP 有超时风险，
    所以前端实际用的是下面的 /stream。
    """
    eng = _resolve_engine(engine)
    state, thread_id = await eng["run"](user_id, plan_name)

    if state.get("error"):
        return {"code": 500, "message": state["error"], "data": None}

    # 高风险用户会在 human_review 处挂起。这不是错误，是「等人」——
    # 所以返回 202 语义的 pending 状态，把 thread_id 交给前端，
    # 前端拿它去调 /review/{thread_id} 把流程推完。
    pending = extract_interrupt(state)
    if pending:
        return ok({
            "status": "pending_review",
            "engine": eng["name"],
            "thread_id": thread_id,
            "review": pending["value"],
            "message": "该用户属于高风险，食谱需营养师复核后才可交付",
        }, "等待营养师复核")

    plan = _save_plan(state, user_id, plan_name, thread_id)

    return ok(_result_payload(state, plan, eng["name"], thread_id), "生成完成")


@router.get("/stream/{user_id}", summary="生成周食谱（SSE 流式）")
async def generate_stream(
    user_id: int,
    plan_name: str = Query(default="智能周食谱"),
    engine: str = Query(default="multi", description="multi=多Agent编排，workflow=单流程编排"),
    db: Session = Depends(get_db),
):
    """
    SSE 流式生成。

    为什么用 GET 而不是 POST：
    浏览器的 EventSource API 只支持 GET，而且不能自定义 header。
    如果坚持 POST 就得用 fetch + ReadableStream 手动解析，
    前端代码量翻倍且容易出兼容问题。所以这里把参数放 query 里。

    事件类型：
        event: start  开始，告诉前端总共几步
        event: node   某个节点完成，带进度和该节点的产出摘要
        event: done   全部完成，带 plan_id 和最终数据
        event: error  出错
    """

    async def event_generator():
        eng = _resolve_engine(engine)
        labels = eng["labels"]
        total = eng["total"]

        # 先发一条 start，让前端立刻把进度条画出来（而不是等第一次节点完成）
        yield _sse("start", {
            "engine": eng["name"],
            "total": total,
            "nodes": labels,
            "plan_name": plan_name,
        })

        step = 0
        # 多 Agent 版本会重试，节点会被重复执行 —— 用「出现过几个不同的角色」
        # 来算进度，而不是「执行了几次」，否则重试一次进度条就冲到 130%
        seen: set[str] = set()
        thread_id = eng["thread"](user_id)
        final_state: dict = {}

        try:
            async for node_name, update, tid in eng["stream"](user_id, plan_name, thread_id):
                thread_id = tid

                # 挂起事件：图在这儿冻结了，等人。不算一步进度，也不再往下落库。
                # 前端收到后应该弹审批框，然后调 /review/{thread_id} 继续。
                if node_name == "__interrupt__":
                    yield _sse("interrupt", {
                        "status": "pending_review",
                        "thread_id": thread_id,
                        "engine": eng["name"],
                        "review": update.get("value") or {},
                        "percent": round(len(seen) / total * 100),
                    })
                    return

                step += 1
                seen.add(node_name)

                # 每个节点的 trace 里带了耗时和一句话说明，直接取最后一条
                trace = update.get("trace") or []
                last = trace[-1] if trace else {}

                # 移交信息：这个 agent 干完活把责任交给了谁
                # 同时给英文 key 和中文标签，前端可以直接用 to_label 显示，
                # 不用在前端再维护一份映射表
                handoffs = update.get("handoffs") or []
                handoff = None
                if handoffs:
                    h = handoffs[-1]
                    handoff = {
                        "from": h.get("from"),
                        "to": h.get("to"),
                        "from_label": labels.get(h.get("from"), h.get("from")),
                        "to_label": labels.get(h.get("to"), h.get("to")),
                        "reason": h.get("reason"),
                        "round": h.get("round"),
                    }

                payload = {
                    "node": node_name,
                    "label": labels.get(node_name, node_name),
                    "step": step,
                    "total": total,
                    "percent": round(len(seen) / total * 100),
                    "ms": last.get("ms"),
                    "info": last.get("info", ""),
                    "handoff": handoff,
                }

                # 把关键中间结果透给前端，让进度展示有内容可看不只是转圈。
                # 注意不要把所有数据都塞进去 —— 7 天食谱很大，中途传过去没意义还卡带宽
                # 两套引擎的节点名不同（analyze_health / analyst），这里都认
                if node_name in ("analyze_health", "analyst"):
                    analysis = update.get("analysis") or {}
                    payload["abnormal"] = [
                        {"label": f["label"], "desc": f["desc"], "level": f["level"]}
                        for f in analysis.get("risk_flags", [])
                        if f.get("level") != "normal"
                    ]
                    payload["risk_level"] = analysis.get("risk_level")
                elif node_name in ("retrieve_knowledge", "researcher"):
                    payload["citations"] = [
                        {"title": c["title"], "category": c["category"]}
                        for c in (update.get("citations") or [])
                    ]
                elif node_name in ("validate_plan", "critic"):
                    payload["passed"] = update.get("passed")
                    payload["issues"] = update.get("validation_issues") or []
                    payload["round"] = update.get("round")
                elif node_name in ("plan_meals", "planner", "dispatch_days", "plan_day", "assemble_days"):
                    # 扇出/单日/归并三个节点的产出形状不一样，统一从 update 里挑能拿到的
                    branch = update.get("day_results") or []
                    payload["model_used"] = (
                        update.get("model_used")
                        or (branch[0].get("model") if branch else None)
                    )
                    payload["round"] = update.get("round") or update.get("retry_count")
                    if node_name == "plan_day":
                        payload["day"] = (branch[0].get("day") if branch else None)

                yield _sse("node", payload)

            # 流结束后从 checkpointer 里取最终完整 State
            config = {"configurable": {"thread_id": thread_id}}
            snapshot = await eng["graph"].aget_state(config)
            final_state = dict(snapshot.values or {})

            if final_state.get("error"):
                yield _sse("error", {"message": final_state["error"]})
                return

            # 落库。放在流末尾而不是开头：
            # 万一中途客户端断开，不会在库里留下一堆 status=generating 的僵尸记录
            plan = _save_plan(final_state, user_id, plan_name, thread_id)

            yield _sse("done", {
                "plan_id": plan.id,
                "plan_name": plan.plan_name,
                "engine": eng["name"],
                "days": final_state.get("days"),
                "shopping_list": final_state.get("shopping_list"),
                "summary": final_state.get("summary"),
                "citations": final_state.get("citations"),
                "agent_trace": final_state.get("trace"),
                "handoffs": final_state.get("handoffs") or [],
                "messages": final_state.get("messages") or [],
                "model_used": final_state.get("model_used"),
                "risk_level": final_state.get("risk_level"),
                "retry_count": plan.retry_count,
                # 安全审查的两层证据也一起推给前端，
                # 否则用户得刷新页面进详情才看得到自己有没有过敏原被拦住
                "allergen_hits": final_state.get("allergen_hits") or [],
                "semantic_review": final_state.get("semantic_review") or {},
                "thread_id": thread_id,
            })

        except Exception as e:
            # 流里抛异常如果不捕获，前端只会看到连接莫名断开，什么提示都没有。
            # 包成 error 事件至少能让用户知道发生了什么
            yield _sse("error", {"message": f"生成失败：{str(e)[:200]}"})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",       # 禁止中间层缓存流
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",         # 关掉 nginx 的缓冲，否则消息会被攒着一起发
        },
    )


def _sse(event: str, data: dict) -> str:
    """
    拼一条 SSE 消息。

    格式必须是 `event: xxx\\ndata: {...}\\n\\n` ——
    最后那个空行是消息结束标记，少了它浏览器不会触发 onmessage。
    这个空行是最经典的 SSE 踩坑点。
    """
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ReviewDecision(BaseModel):
    """营养师复核的输入。缺省值按「放行」处理，避免误点直接卡死流程。"""

    approved: bool = True
    note: str = ""
    reviewer: str = "营养师"


@router.get("/review/{thread_id}", summary="查看待复核的挂起任务")
async def review_get(thread_id: str):
    """
    重新取回「被冻结的那份菜单」。

    用途是页面刷新后还能接着审批：挂起态存在 checkpointer 里，
    前端只要还留着 thread_id，就能把当时的审批内容原样拉回来。
    """
    snap = await get_snapshot(thread_id)
    values = dict(snap.values or {})
    if not values:
        return {"code": 404, "message": "该任务不存在或已过期", "data": None}

    pending = extract_interrupt(values)
    if not pending:
        return ok({
            "status": "finished",
            "thread_id": thread_id,
            "plan_id": values.get("plan_id"),
        }, "该任务已结束，没有待办")

    return ok({
        "status": "pending_review",
        "thread_id": thread_id,
        "review": pending["value"],
    })


@router.post("/review/{thread_id}", summary="提交营养师复核结论")
async def review_submit(thread_id: str, body: ReviewDecision):
    """
    提交复核结论，把挂起的流程推完。

    走的是 Command(resume=...)：从断点续跑，前面已完成的体检分析、
    检索结果、7 天食谱都不会重算。这正是 interrupt 相比「if 不过就 return」
    的价值 —— 后者要么让用户从头再点一次，要么把整条链路重跑一遍。

    复核之后还有两种可能，这里都处理了：
        放行 → finalize，出报告
        驳回 → 退回扇出重做；如果重做后仍是高风险，会再次挂起等你审
    """
    snap = await get_snapshot(thread_id)
    values = dict(snap.values or {})
    if not values:
        return {"code": 404, "message": "该任务不存在或已过期", "data": None}

    user_id = values.get("user_id")
    plan_name = values.get("plan_name") or "智能周食谱"

    state = await resume_meal_plan(thread_id, body.model_dump())

    if state.get("error"):
        return {"code": 500, "message": state["error"], "data": None}

    # 驳回后重新生成，若再次触发人工闸（仍属高风险），要继续挂起而不是硬放行
    pending = extract_interrupt(state)
    if pending:
        return ok({
            "status": "pending_review",
            "thread_id": thread_id,
            "review": pending["value"],
        }, "已驳回并重做，仍需复核")

    plan = _save_plan(state, user_id, plan_name, thread_id)
    return ok(_result_payload(state, plan, "workflow", thread_id), "复核完成")


@router.get("/nodes", summary="编排节点定义")
def node_labels(engine: str = Query(default="multi")):
    """
    给前端初始渲染进度条用，避免前端硬编码节点名和中文标签。

    engine=multi 时返回七个 Agent 的中文角色名（档案管理员、体检分析师…），
    engine=workflow 时返回单流程的节点名（加载用户档案、分析体检指标…）。
    """
    eng = _resolve_engine(engine)
    return ok({"engine": eng["name"], "nodes": eng["labels"], "total": eng["total"]})


@router.get("/agents", summary="多 Agent 角色定义")
def agent_roles():
    """
    返回七个角色的职责、是否调用大模型、以及能移交给谁。

    这个接口专门给"展示协作结构"用：前端可以据此画一张角色卡片，
    也可以拿来对照"谁在干什么"。它同时也是这段代码的自我说明 ——
    想知道这套系统有几个 agent，请求一次就知道了。
    """
    agents = []
    for key, label in AGENT_LABELS.items():
        meta = AGENT_ROLES.get(key, {})
        agents.append({
            "key": key,
            "label": label,
            "duty": meta.get("duty", ""),
            "use_llm": meta.get("llm", False),
            "can_handoff": meta.get("can_handoff", False),
            "handoff_to": meta.get("handoff_to", []),
            "handoff_labels": [AGENT_LABELS.get(t, t) for t in meta.get("handoff_to", [])],
        })
    return ok({
        "total": len(agents),
        "entry": "intake",
        "static_edges": 1,          # 只有 START → intake 一条，其余全靠 agent 自主移交
        "agents": agents,
    })


@router.get("/{user_id}", summary="食谱列表")
def list_plans(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    plans = (
        db.query(MealPlan)
        .filter(MealPlan.user_id == user_id)
        .order_by(MealPlan.created_at.desc())
        .all()
    )
    return ok([MealPlanBrief.model_validate(p).model_dump() for p in plans])


@router.get("/detail/{plan_id}", summary="食谱详情")
def plan_detail(plan_id: int, db: Session = Depends(get_db)):
    plan = db.query(MealPlan).filter(MealPlan.id == plan_id).first()
    if not plan:
        return {"code": 404, "message": "食谱不存在", "data": None}
    return ok(MealPlanOut.model_validate(plan).model_dump())


@router.delete("/{plan_id}", summary="删除食谱")
def delete_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.query(MealPlan).filter(MealPlan.id == plan_id).first()
    if not plan:
        return {"code": 404, "message": "食谱不存在", "data": None}
    db.delete(plan)
    db.commit()
    return ok(None, "已删除")
