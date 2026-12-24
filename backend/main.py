"""
FastAPI 应用入口。

启动时按顺序做四件事：
    1. 确保数据库存在（MySQL 里没这个库就建一个）
    2. 建表（已存在则跳过，create_all 是幂等的）
    3. 把营养知识灌进检索库
    4. 挂路由

第 3 步必须在这里做而不是"用之前再做"：
索引是内存+磁盘状态，进程重启就没了。
放在 lifespan 里能保证每次启动都处于可用状态，
而且失败也不阻止启动（知识库挂了系统还能靠通用常识回答）。

启动命令（在项目根目录 D:/aiwork/ai-nutritionist-agent 下）：
    uvicorn backend.main:app --reload --port 8000
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .agent.multi_agent import AGENT_LABELS
from .core.config import settings
from .core.database import Base, engine, ensure_database_exists
from .core.vector_store import vector_store
from .knowledge_base.docs import get_all_docs
from .routers import agent, auth, health, meal_plan, preferences, system


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    应用生命周期钩子。

    yield 之前是"启动时"，yield 之后是"关闭时"。
    用 @asynccontextmanager 而不是旧的 @app.on_event("startup")，
    因为 on_event 在 FastAPI 新版本里已废弃。
    """
    print("\n" + "=" * 60)
    print(f"  {settings.APP_NAME} v{settings.APP_VERSION}")
    print("=" * 60)

    t0 = time.perf_counter()

    # ---- 1. 数据库 ----
    try:
        ensure_database_exists()
        Base.metadata.create_all(bind=engine)
        print(f"  [OK] 数据库就绪 ({settings.DATABASE_URL.split('@')[-1]})")
    except Exception as e:
        print(f"  [!!] 数据库初始化失败：{e}")
        print("       请检查 .env 里的 DATABASE_URL，或改用 SQLite：")
        print("       DATABASE_URL=sqlite:///./data/app.db")

    # ---- 2. 知识库 ----
    try:
        stats = await vector_store.ensure_indexed(get_all_docs())
        # 向量模式明确标出后端是 Milvus，方便确认到底连上没
        mode_cn = "向量语义检索（Milvus）" if stats["mode"] == "vector" else "关键词检索"
        print(f"  [OK] 知识库 {stats['chunks']} 个文本块，模式：{mode_cn}")
        if stats["mode"] != "vector":
            print(f"       （{stats['message']}）")
    except Exception as e:
        print(f"  [!!] 知识库初始化失败：{e}（不影响基本功能）")

    # ---- 3. 大模型状态 ----
    if settings.llm_enabled:
        print(f"  [OK] 大模型：{settings.LLM_MODEL} @ {settings.LLM_BASE_URL}")
    else:
        print("  [--] 未配置 LLM_API_KEY，使用内置营养规则引擎生成")
        print("       配置方法：backend/.env 里填 LLM_API_KEY 和 LLM_BASE_URL")

    print(f"  启动耗时 {round((time.perf_counter() - t0) * 1000)}ms")
    print("  文档地址 http://127.0.0.1:8000/docs")
    print("=" * 60 + "\n")

    yield   # ← 应用在这期间运行

    print("\n服务已关闭，释放资源")
    if hasattr(engine, "dispose"):
        engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description=(
        "**智膳云** —— 基于 **LangGraph** 七角色多 Agent 协作的智能饮食规划助手。\n\n"
        "核心能力：体检指标规则判定 → RAG 营养知识检索 → 大模型生成 7 天食谱 "
        "→ 营养指标自动校验 → 不合格自动重试。"
    ),
    lifespan=lifespan,
)

# CORS：允许前端（Vite 5173）跨域访问。
# allow_credentials 为 True 时 allow_origins 不能写 "*"，必须是明确列表，
# 这是浏览器的安全要求（否则凭据会被禁止携带）
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---- 挂载路由 ----
app.include_router(auth.router)
app.include_router(health.router)
app.include_router(preferences.router)
app.include_router(meal_plan.router)
app.include_router(agent.router)
app.include_router(system.router)


@app.get("/", tags=["系统"], summary="服务健康检查")
async def root():
    """最基础的探活接口，部署时用来看服务有没有起来。"""
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "running",
        "docs": "/docs",
    }


@app.get("/api/system/info", tags=["系统"], summary="系统能力信息")
async def system_info():
    """
    前端启动时调一次，用来决定界面上显示什么提示：
    比如没配大模型时，页面顶部应该有个横幅提醒"当前为离线规则模式"。

    这种"把后端能力暴露给前端"的做法比前端硬编码判断好 ——
    将来后端加了新模型或换了检索方式，前端不用改代码。
    """
    return {
        "code": 200,
        "data": {
            "app_name": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "llm": {
                "enabled": settings.llm_enabled,
                "model": settings.LLM_MODEL if settings.llm_enabled else "rule-engine",
                "base_url": settings.LLM_BASE_URL if settings.llm_enabled else None,
            },
            "retrieval": vector_store.stats(),
            "agent": {
                "architecture": "multi_agent",
                "nodes": list(AGENT_LABELS.keys()),
                "node_labels": AGENT_LABELS,
                "static_edges": 1,          # 全图只有 START → intake 一条静态边
                "max_rounds": 3,
                "max_retries": 2,
                "human_in_the_loop": True,   # 高风险方案在 critic 里 interrupt 等营养师复核
            },
        },
    }


@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception):
    """
    兜底异常处理。

    为什么要统一兜住：FastAPI 默认在 DEBUG 模式下会把完整堆栈暴露给客户端，
    里面可能含数据库连接串、文件路径这类信息。
    这里统一返回结构化错误，同时保留日志便于排查。
    """
    import traceback
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"code": 500, "message": f"服务内部错误：{str(exc)[:200]}", "data": None},
    )
