"""
运行时设置管理：把前端「模型设置」弹窗里改的内容安全地落到服务端。

为什么不让前端把 API Key 存 localStorage 再每次带上来：
1. localStorage 任何 XSS 脚本都能读，等于把密钥挂在浏览器里；
2. 浏览器历史 / 插件 / 同步账号都可能把密钥带出去；
3. 后端其他模块（Agent、RAG、报告识别）都在服务端调模型，Key 放服务端才是唯一需要它的地方。

所以设计成：
    - 密钥只存在服务端 backend/.env（该文件已在 .gitignore 里，不会随代码上传）；
    - 任何接口都只返回「是否已配置 + 掩码」（如 sk-••••••••abcd），绝不返回明文；
    - 前端输入框 type=password，保存后立刻清空输入，不写 localStorage / Pinia；
    - 写回 .env 后同步刷新内存里的 settings 和 llm_client，不用重启服务就生效。
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from .config import BASE_DIR, settings
from .llm import llm_client

ENV_FILE: Path = BASE_DIR / ".env"

# 并发保护：两个请求同时保存设置时，避免一个写一半被另一个覆盖
_write_lock = threading.Lock()


def mask_key(key: str) -> str:
    """把密钥变成可展示的掩码：保留前 3 位和后 4 位，中间固定 8 个圆点。"""
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        # 短 key 连前后缀都不露，避免几乎等于明文
        return "•" * len(key)
    return f"{key[:3]}{'•' * 8}{key[-4:]}"


def sanitize_text(text: str) -> str:
    """把错误信息里可能带出的明文密钥替换成掩码（防止上游报错把 Key 回显到前端）。"""
    key = settings.LLM_API_KEY.strip()
    if key and key in text:
        text = text.replace(key, mask_key(key))
    return text


def public_settings() -> dict:
    """给前端看的设置视图 —— 永远不包含明文 Key。"""
    key = settings.LLM_API_KEY.strip()
    return {
        "llm": {
            "enabled": settings.llm_enabled,
            "model": settings.LLM_MODEL,
            "base_url": settings.LLM_BASE_URL,
            "vision_model": settings.LLM_VISION_MODEL,
            "has_key": bool(key),
            "key_masked": mask_key(key),
        },
        "privacy": {
            "storage": "服务端 backend/.env（已加入 .gitignore）",
            "browser_storage": False,
            "returned_plaintext": False,
        },
    }


def _write_env(updates: dict[str, str]) -> None:
    """
    只改动指定的键，其他行（注释、数据库配置、Embedding 配置）原样保留。

    为什么不用 dotenv.set_key：它会丢掉注释和顺序，用户自己写的说明就没了。
    这里逐行处理，找不到的键追加到文件末尾，最后用临时文件原子替换，
    防止写到一半进程挂掉把 .env 写坏。
    """
    lines: list[str] = []
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        matched_key = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                matched_key = k
        if matched_key:
            out.append(f"{matched_key}={remaining.pop(matched_key)}")
        else:
            out.append(line)

    for k, v in remaining.items():
        out.append(f"{k}={v}")

    tmp = ENV_FILE.with_suffix(".env.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(ENV_FILE)


def apply_llm_settings(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    vision_model: str | None = None,
    clear_key: bool = False,
) -> dict:
    """
    保存并立即生效。

    规则：
      - api_key 留空（None 或空串）= 保持原密钥不变；想清空必须显式传 clear_key=True
      - base_url / model 留空 = 保持原值
    这样前端每次保存只需要在用户真的输入了新 Key 时才提交 Key，
    页面不知道原 Key 也能安全地改模型名。
    """
    with _write_lock:
        updates: dict[str, str] = {}

        new_key = settings.LLM_API_KEY
        if clear_key:
            new_key = ""
            updates["LLM_API_KEY"] = ""
        elif api_key is not None and api_key.strip():
            new_key = api_key.strip()
            updates["LLM_API_KEY"] = new_key

        new_base = (base_url or "").strip().rstrip("/") or settings.LLM_BASE_URL
        if new_base != settings.LLM_BASE_URL:
            updates["LLM_BASE_URL"] = new_base

        new_model = (model or "").strip() or settings.LLM_MODEL
        if new_model != settings.LLM_MODEL:
            updates["LLM_MODEL"] = new_model

        new_vision = (vision_model or "").strip() or settings.LLM_VISION_MODEL
        if new_vision != settings.LLM_VISION_MODEL:
            updates["LLM_VISION_MODEL"] = new_vision

        if updates:
            _write_env(updates)

        # 同步内存配置（settings 是全局单例，其他模块都引用它）
        settings.LLM_API_KEY = new_key
        settings.LLM_BASE_URL = new_base
        settings.LLM_MODEL = new_model
        settings.LLM_VISION_MODEL = new_vision

        # llm_client 在 __init__ 时把 key/base_url/model 拷贝成了实例属性，
        # 不刷新它的话改了设置也要重启才生效
        llm_client.api_key = new_key
        llm_client.base_url = new_base
        llm_client.model = new_model

    return public_settings()


# base_url 基本校验：必须是 http(s) 地址，且不能带空白
_BASE_URL_RE = re.compile(r"^https?://[^\s]+$")


def validate_llm_update(base_url: str | None, model: str | None, vision_model: str | None) -> str | None:
    """返回错误文案；None 表示校验通过。"""
    if base_url is not None and base_url.strip():
        if not _BASE_URL_RE.match(base_url.strip()):
            return "Base URL 格式不正确，应以 http:// 或 https:// 开头"
    if model is not None and model.strip():
        if any(c.isspace() for c in model.strip()):
            return "模型名称不能包含空格"
    if vision_model is not None and vision_model.strip():
        if any(c.isspace() for c in vision_model.strip()):
            return "视觉模型名称不能包含空格"
    return None
