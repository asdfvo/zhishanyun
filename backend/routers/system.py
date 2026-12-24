"""
系统设置接口：在页面左下角「设置」里快速配置 API Key 和模型。

接口清单：
    GET  /api/system/settings   读取当前模型配置（只返回掩码，绝不返回明文 Key）
    PUT  /api/system/settings   保存配置，写回 backend/.env 并立即生效（不用重启）
    POST /api/system/llm/test   用当前配置发一条最小请求，验证 Key / 地址 / 模型是否可用

安全设计：
    - 所有接口都要求登录（get_optional_user 为空直接 401）；
    - 响应里只出现 has_key + key_masked，明文 Key 永远不出服务端；
    - 测试连接失败时把错误信息里的 Key 替换成掩码再返回，防止上游把 Key 回显出去。
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, status

from ..core import settings_manager
from ..core.config import settings
from ..core.llm import LLMError, llm_client
from ..core.models import User
from ..core.schemas import LLMSettingsUpdate
from .deps import get_optional_user, ok

router = APIRouter(prefix="/api/system", tags=["系统设置"])


def require_login(current: User | None = Depends(get_optional_user)) -> User:
    """设置类接口必须登录才能访问（未登录返回 HTTP 401）。"""
    if current is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录后再修改模型设置",
        )
    return current


@router.get("/settings", summary="读取模型设置（Key 仅返回掩码）")
def get_settings(_: User = Depends(require_login)):
    return ok(settings_manager.public_settings())


@router.put("/settings", summary="保存模型设置并立即生效")
def update_settings(payload: LLMSettingsUpdate, _: User = Depends(require_login)):
    err = settings_manager.validate_llm_update(payload.base_url, payload.model, payload.vision_model)
    if err:
        return {"code": 400, "message": err, "data": None}

    result = settings_manager.apply_llm_settings(
        api_key=payload.api_key,
        base_url=payload.base_url,
        model=payload.model,
        vision_model=payload.vision_model,
        clear_key=payload.clear_key,
    )
    msg = "已清除 API Key，当前为规则引擎模式" if payload.clear_key else "设置已保存并立即生效"
    return ok(result, msg)


@router.post("/llm/test", summary="测试大模型连接")
async def test_llm(_: User = Depends(require_login)):
    if not settings.llm_enabled:
        return ok({"ok": False, "message": "尚未配置 API Key，当前为规则引擎模式"})

    t0 = time.perf_counter()
    try:
        # 只要模型回一句话就说明 Key / 地址 / 模型名三者都对
        reply = await llm_client.chat(
            [{"role": "user", "content": "请只回复两个字：正常"}],
            temperature=0.0,
            max_tokens=16,
            timeout=25.0,
        )
        elapsed = round((time.perf_counter() - t0) * 1000)
        return ok({
            "ok": True,
            "message": f"连接成功（{elapsed}ms）",
            "model": settings.LLM_MODEL,
            "latency_ms": elapsed,
            "reply": (reply or "").strip()[:40],
        })
    except LLMError as e:
        # 错误信息可能带上游返回体，先脱敏再给前端
        return ok({
            "ok": False,
            "message": settings_manager.sanitize_text(str(e))[:300],
            "model": settings.LLM_MODEL,
        })
