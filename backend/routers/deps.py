"""
路由公共依赖。

FastAPI 的依赖注入（Depends）本质是"声明式取参数"：
函数签名里写 `user: User = Depends(get_optional_user)`，
框架就会在调用前先执行 get_optional_user 并把结果塞进来。
好处是鉴权、取数据库会话这些每处都要做的事，写一次就能到处复用。
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.models import User
from ..core.security import decode_token


def get_optional_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User | None:
    """
    可选鉴权：带了有效 token 就返回对应用户，没带或无效就返回 None。

    为什么做成"可选"而不是强制：
    这是本地单机运行的学习项目，强制鉴权会导致每次测试都要先登录拿 token，
    用 curl 调试极其别扭。但把逻辑留在这里，将来上生产只要改成
    `raise HTTPException(401)` 就立刻变成强制鉴权，不用动任何业务接口。

    生产环境应该做的：
        if not user: raise HTTPException(401, "请先登录")
    另外还应该校验 user.id 和路径里的 user_id 是否一致，防止越权查看他人数据。
    """
    if not authorization:
        return None

    # 兼容 "Bearer xxx" 和裸 token 两种传法
    token = authorization[7:] if authorization.lower().startswith("bearer ") else authorization
    uid = decode_token(token)
    if uid is None:
        return None
    return db.query(User).filter(User.id == uid).first()


def require_user(user_id: int, db: Session = Depends(get_db)) -> User:
    """
    路径里的 user_id 必须对应一个真实存在的用户，否则 404。

    抽出来是因为每个接口都要写这段，而且报错文案要一致 ——
    前端拿到 404 就知道是用户没了，该跳登录页。
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"用户 {user_id} 不存在",
        )
    return user


def ok(data=None, message: str = "success") -> dict:
    """
    统一成功响应。

    全站所有接口都用 {code, message, data} 这个壳，
    前端 axios 拦截器只需要写一次"code !== 200 就弹错误"，不用每个接口单独判断。
    """
    return {"code": 200, "message": message, "data": data}


def fail(message: str, code: int = 400, data=None) -> dict:
    """统一失败响应。注意 HTTP 状态码仍然是 200，业务错误靠 code 字段区分。"""
    return {"code": code, "message": message, "data": data}
