"""
口味偏好接口。

一个用户只有一份偏好，所以这里是"upsert"语义：
第一次 POST 是新建，之后再 POST 就是覆盖更新。
前端只调一个接口，不用判断"我该 PUT 还是 POST"。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.models import TastePreference, User
from ..core.schemas import TastePreferenceIn, TastePreferenceOut
from .deps import ok, require_user

router = APIRouter(prefix="/api/preferences", tags=["口味偏好"])


@router.post("/{user_id}", summary="保存口味偏好")
def save_preferences(
    user_id: int,
    payload: TastePreferenceIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    保存偏好（有则更新，无则新建）。

    为什么过敏原要单独强调：
    preferred_flavors 这类字段填错了只是不好吃，
    allergies 填错了是安全问题 —— Agent 会拿它做硬拦截，
    所以前端在保存时应该给出明确的提示"请务必如实填写，系统会据此排除菜品"。
    """
    pref = db.query(TastePreference).filter(TastePreference.user_id == user_id).first()

    if pref is None:
        pref = TastePreference(user_id=user_id, **payload.model_dump())
        db.add(pref)
        message = "偏好已创建"
    else:
        # 全量覆盖：前端每次都是提交完整表单，直接整体赋值最省事
        for field, value in payload.model_dump().items():
            setattr(pref, field, value)
        message = "偏好已更新"

    db.commit()
    db.refresh(pref)
    return ok(TastePreferenceOut.model_validate(pref).model_dump(), message)


@router.get("/{user_id}", summary="获取口味偏好")
def get_preferences(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    没设置过就返回一份默认值，而不是 null。

    这样前端表单可以直接绑定，不用写"如果为空则用默认值"的分支逻辑，
    空实现细节兜在后端，前端代码会更干净。
    """
    pref = db.query(TastePreference).filter(TastePreference.user_id == user_id).first()
    if not pref:
        return ok(TastePreferenceIn().model_dump(), "未设置，返回默认值")

    return ok(TastePreferenceOut.model_validate(pref).model_dump())
