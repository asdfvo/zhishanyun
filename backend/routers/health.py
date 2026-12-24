"""
体检报告接口。

除了常规增删查改，多提供了一个 /analysis 接口：
它只跑「规则引擎」给出健康评估，不生成食谱。
控制台首页要展示 BMI、风险等级、异常项，用它就够了，
不用为了看几个数字去触发一次完整的 Agent 工作流（那要十几秒）。
这是很实际的接口设计考虑：按使用场景拆分，而不是按数据表拆分。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..core import nutrition_rules, report_parser, settings_manager
from ..core.config import settings
from ..core.database import get_db
from ..core.llm import LLMError
from ..core.models import HealthReport, TastePreference, User
from ..core.schemas import HealthReportCreate, HealthReportOut
from .deps import fail, ok, require_user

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


# ============================================================
# 上传体检报告：自动识别指标 → 入库 → 直接出分析
# ============================================================

# 单个文件大小上限：10MB。体检报告图片/PDF 一般几百 KB，超过这个多半是拍错了或传了大图
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# 指标字段 → 分析结果里的 risk_flag key（血压和肝功是多字段合并成一个判定项）
_FIELD_TO_FLAG = {
    "systolic_bp": "blood_pressure",
    "diastolic_bp": "blood_pressure",
    "alt": "liver",
    "ast": "liver",
}


def _build_analysis(report: HealthReport, user: User) -> dict:
    """复用首页同一套规则引擎，保证上传后看到的判读和手动录入完全一致。"""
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
    analysis.pop("strategies", None)
    return analysis


@router.post("/{user_id}/upload", summary="上传体检报告并自动分析")
async def upload_report(
    user_id: int,
    file: UploadFile = File(..., description="体检报告：图片 / PDF / Word / TXT"),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    上传体检报告 → 本地 OCR / PDF 文本抽取 → 规则提取指标（大模型可选兜底）
    → 自动写入一份新的体检记录 → 立即返回规则引擎分析结果。

    隐私说明：文件内容只在内存中处理，不保存原始文件到磁盘；
    识别出的指标照常存进数据库（和手动录入一样），方便历史对比。
    """
    filename = (file.filename or "").strip()
    ext = Path(filename).suffix.lower()
    if ext not in report_parser.SUPPORTED_EXTS:
        return fail("不支持的文件类型，请上传 PDF、图片（png/jpg/webp/bmp）、Word(docx) 或 TXT")

    content = await file.read()
    if not content:
        return fail("文件内容为空，请重新选择文件")
    if len(content) > MAX_UPLOAD_BYTES:
        return fail("文件过大（超过 10MB），请压缩后重试")

    # OCR / PDF 解析是同步阻塞操作，丢到线程池里执行，避免卡住整个事件循环
    try:
        text, method = await run_in_threadpool(report_parser.extract_text, filename, content)
    except ValueError as e:
        return fail(str(e))
    except Exception as e:
        return fail(f"文件解析失败：{str(e)[:120]}")

    found = report_parser.parse_indicators(text)
    warnings: list[str] = []
    used_llm = False

    # ---- 大模型兜底（仅配置了 Key 时）----
    if settings.llm_enabled:
        try:
            if len(found) < 5 and text.strip():
                llm_vals = await report_parser.llm_extract_from_text(text)
                before = len(found)
                report_parser.merge_llm_values(found, llm_vals)
                if len(found) > before:
                    used_llm = True
            # 图片 + 本地 OCR 一个指标都没认出来：让视觉模型直接看图
            if not found and ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                mime = file.content_type or f"image/{'jpeg' if ext in ('.jpg', '.jpeg') else ext[1:]}"
                llm_vals = await report_parser.llm_extract_from_image(content, mime)
                report_parser.merge_llm_values(found, llm_vals)
                if found:
                    used_llm = True
                    method = "llm_vision"
        except LLMError as e:
            warnings.append("大模型辅助识别失败，已使用本地规则：" + settings_manager.sanitize_text(str(e))[:120])

    if not found:
        hint = (
            "未能从报告中识别出体检指标。请上传更清晰的报告图片或文字版 PDF 后重试"
            if settings.llm_enabled
            else "未能从报告中识别出体检指标。当前为规则引擎模式（本地 OCR），请上传更清晰的报告图片或文字版 PDF，或在左下角「设置」中配置 API Key 以启用大模型增强识别"
        )
        return fail(hint, code=422)

    if used_llm and method != "llm_vision":
        method = "pdf_text" if method in ("pdf_text", "pdf_ocr") else method

    # ---- 组装并写入一份新的体检报告 ----
    report_name = (Path(filename).stem or "上传的体检报告")[:100]
    if report_name.lower() in {"img", "image", "scan", "document"}:
        report_name = f"{datetime.now().strftime('%Y-%m-%d')} 上传体检报告"
    method_label = report_parser.METHOD_LABELS.get(method, "自动识别")
    notes = f"来源：上传文件《{filename}》（{method_label}）"

    report = HealthReport(user_id=user_id, report_name=report_name, notes=notes, **found)
    db.add(report)
    db.commit()
    db.refresh(report)

    analysis = _build_analysis(report, user)

    # 每个识别出的指标带上等级，前端直接按红/黄/绿展示
    flag_levels: dict[str, str] = {}
    for f in analysis.get("risk_flags") or []:
        flag_levels[f.get("key")] = f.get("level", "normal")
    recognized = []
    for key in found:
        meta = report_parser.FIELD_META[key]
        flag_key = _FIELD_TO_FLAG.get(key, key)
        recognized.append({
            "key": key,
            "label": meta["label"],
            "value": found[key],
            "unit": meta["unit"],
            "level": flag_levels.get(flag_key, "normal"),
        })

    return ok({
        "report": HealthReportOut.model_validate(report).model_dump(),
        "analysis": analysis,
        "recognized": recognized,
        "recognized_count": len(recognized),
        "parse_method": method,
        "parse_method_label": method_label,
        "warnings": warnings,
        "text_preview": (text or "").strip()[:400],
    }, message=f"已识别 {len(recognized)} 项指标并完成分析")
