"""
用户与认证接口。

接口清单：
    POST /api/auth/register   注册（顺便直接返回 token，省一次登录）
    POST /api/auth/login      登录
    GET  /api/auth/me         用 token 换当前用户信息（前端刷新页面时恢复登录态）
    GET  /api/users/{id}      查用户资料
    PUT  /api/users/{id}      改用户资料
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.models import User
from ..core.schemas import LoginResult, UserCreate, UserLogin, UserOut, UserUpdate
from ..core.security import create_token, hash_password, verify_password
from .deps import get_optional_user, ok, require_user

router = APIRouter(tags=["用户"])


@router.post("/api/auth/register", summary="注册")
def register(payload: UserCreate, db: Session = Depends(get_db)):
    """
    注册新用户。

    注册成功直接返回 token，而不是让前端再发一次登录请求 ——
    少一次网络往返，体验更顺。这是很多产品实际的做法。
    """
    # 先查重。数据库虽然有 unique 约束，但靠它报错的话拿到的是
    # 一个 500 IntegrityError，前端没法给出友好提示，所以这里主动查
    exists = db.query(User).filter(User.username == payload.username).first()
    if exists:
        return {"code": 409, "message": "用户名已存在", "data": None}

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        gender=payload.gender,
        age=payload.age,
        height_cm=payload.height_cm,
        weight_kg=payload.weight_kg,
        health_goals=payload.health_goals or [],
    )
    db.add(user)
    db.commit()
    db.refresh(user)   # refresh 才能拿到自增 id 和数据库默认值（如 created_at）

    return ok(
        LoginResult(token=create_token(user.id), user=UserOut.model_validate(user)).model_dump(),
        message="注册成功",
    )


@router.post("/api/auth/login", summary="登录")
def login(payload: UserLogin, db: Session = Depends(get_db)):
    """
    登录。

    这里故意把"用户不存在"和"密码错误"返回同一个提示 ——
    如果分开提示，攻击者就能用登录接口枚举出哪些用户名存在。
    这是最基础的安全常识，面试里问"登录接口怎么设计"能直接答这一条。
    """
    user = db.query(User).filter(User.username == payload.username).first()
    if not user or not verify_password(payload.password, user.password_hash):
        return {"code": 401, "message": "用户名或密码错误", "data": None}

    return ok(
        LoginResult(token=create_token(user.id), user=UserOut.model_validate(user)).model_dump(),
        message="登录成功",
    )


@router.get("/api/auth/me", summary="获取当前登录用户")
def me(current: User | None = Depends(get_optional_user)):
    """前端启动时带着 localStorage 里的 token 来换用户信息，用来恢复登录态。"""
    if not current:
        return {"code": 401, "message": "未登录或登录已过期", "data": None}
    return ok(UserOut.model_validate(current).model_dump())


@router.get("/api/users/{user_id}", summary="查询用户资料")
def get_user(user_id: int, user: User = Depends(require_user)):
    return ok(UserOut.model_validate(user).model_dump())


@router.put("/api/users/{user_id}", summary="更新用户资料")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    只更新传了值的字段。

    用 exclude_unset=True 是关键：前端如果只想改体重，
    传 {"weight_kg": 78} 就够了，不会把 age 之类未传的字段刷成 None。
    少了这个参数，一个部分更新接口会变成"清空没传的字段"的破坏性操作。
    """
    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="没有需要更新的字段")

    for field, value in data.items():
        setattr(user, field, value)

    db.commit()
    db.refresh(user)
    return ok(UserOut.model_validate(user).model_dump(), "已更新")
