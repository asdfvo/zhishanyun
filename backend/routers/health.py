"""
体检报告接口。

除了常规增删查改，多提供了一个 /analysis 接口：
它只跑「规则引擎」给出健康评估，不生成食谱。
控制台首页要展示 BMI、风险等级、异常项，用它就够了，
不用为了看几个数字去触发一次完整的 Agent 工作流（那要十几秒）。
这是很实际的接口设计考虑：按使用场景拆分，而不是按数据表拆分。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..core import nutrition_rules
from ..core.database import get_db
from ..core.models import HealthReport, TastePreference, User
from ..core.schemas import HealthReportCreate, HealthReportOut
from .deps import ok, require_user

router = APIRouter(prefix="/api/health", tags=["体检报告"])


@router.post("/{user_id}", summary="录入体检报告")
def create_report(
    user_id: int,
    payload: HealthReportCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    录入一次体检。

    一个人可以录多次（每年体检），系统永远取最新那份做分析。
    这里不做"覆盖旧报告"，因为历史数据本身就是有价值的 ——
    将来做趋势图、看指标改善情况都要靠它。
    """
    report = HealthReport(
        user_id=user_id,
        # model_dump(exclude_unset=False) 把没填的指标也带上（值为 None），
        # 这样 ORM 里对应的列就是 NULL，符合"未检测"的语义
        **payload.model_dump(),
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    return ok(HealthReportOut.model_validate(report).model_dump(), "已录入")


@router.get("/{user_id}/reports", summary="体检报告列表")
def list_reports(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """按时间倒序返回全部历史报告。"""
    reports = (
        db.query(HealthReport)
        .filter(HealthReport.user_id == user_id)
        .order_by(HealthReport.created_at.desc())
        .all()
    )
    return ok([HealthReportOut.model_validate(r).model_dump() for r in reports])


@router.get("/{user_id}/latest", summary="最新一次体检")
def latest_report(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    report = (
        db.query(HealthReport)
        .filter(HealthReport.user_id == user_id)
        .order_by(HealthReport.created_at.desc())
        .first()
    )
    return ok(HealthReportOut.model_validate(report).model_dump() if report else None)


@router.get("/{user_id}/analysis", summary="健康分析（不生成食谱）")
def health_analysis(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    直接返回规则引擎的分析结果，供控制台首页展示。

    这个接口是"轻量预览"：同步、毫秒级、不调大模型。
    控制台上的 BMI 卡片、风险徽标、异常项列表都从这里拿数据。
    """
    report = (
        db.query(HealthReport)
        .filter(HealthReport.user_id == user_id)
        .order_by(HealthReport.created_at.desc())
        .first()
    )

    report_dict = {}
    if report:
        report_dict = {
            c.name: getattr(report, c.name)
            for c in report.__table__.columns
            if c.name not in ("id", "user_id", "created_at")
        }

    user_dict = {
        "gender": user.gender,
        "age": user.age,
        "height_cm": user.height_cm,
        "weight_kg": user.weight_kg,
        "health_goals": user.health_goals or [],
    }

    analysis = nutrition_rules.analyze_health(report_dict, user_dict)
    # conditions 是给内部逻辑用的字段，前端不需要，去掉减少噪音
    analysis.pop("strategies", None)
    return ok(analysis)


@router.delete("/report/{report_id}", summary="删除体检报告")
def delete_report(report_id: int, db: Session = Depends(get_db)):
    report = db.query(HealthReport).filter(HealthReport.id == report_id).first()
    if not report:
        return {"code": 404, "message": "报告不存在", "data": None}
    db.delete(report)
    db.commit()
    return ok(None, "已删除")
