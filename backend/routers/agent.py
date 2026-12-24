"""
智膳云 AI 营养师对话接口。

对话链路：
    用户问题 → 取用户画像（体检+偏好）→ 规则引擎判病症 → RAG 检索相关知识
    → 拼历史上下文 → 调大模型 → 存库 → 返回

为什么每轮都重新做一次"判病症 + 检索"，而不是开个会话缓存起来：
用户的体检数据可能随时更新，检索词也可能因为问题不同而不同
（问"高血压吃什么"和问"减肥怎么吃"该检索的知识完全不同）。
每轮重算的成本很低（规则引擎毫秒级、关键词检索毫秒级），
换来的是永远基于最新数据回答，这个取舍很划算。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..core import mock_engine
from ..core.config import settings
from ..core.database import get_db
from ..core.llm import LLMError, llm_client
from ..core.models import ChatMessage, HealthReport, TastePreference, User
from ..core.nutrition_rules import analyze_health
from ..core.rag import build_chat_prompt, build_context, retrieve_knowledge
from ..core.schemas import ChatMessageOut, ChatReq, ChatResp
from .deps import ok, require_user

router = APIRouter(prefix="/api/agent", tags=["智膳云 · AI 营养师"])


def _load_context(user: User, db: Session) -> tuple[dict, dict, dict]:
    """
    一次性取出对话需要三样东西：用户资料、最新体检、口味偏好。

    抽成函数是因为"对话"和"生成分析报告"两个接口都要用，
    复制两遍的话将来加字段容易只改一处。
    """
    report = (
        db.query(HealthReport)
        .filter(HealthReport.user_id == user.id)
        .order_by(HealthReport.created_at.desc())
        .first()
    )
    pref = db.query(TastePreference).filter(TastePreference.user_id == user.id).first()

    user_dict = {
        "gender": user.gender,
        "age": user.age,
        "height_cm": user.height_cm,
        "weight_kg": user.weight_kg,
        "bmi": user.bmi,
        "health_goals": user.health_goals or [],
    }
    report_dict = {}
    if report:
        report_dict = {
            c.name: getattr(report, c.name)
            for c in report.__table__.columns
            if c.name not in ("id", "user_id", "created_at")
        }
    pref_dict = {
        "preferred_flavors": (pref.preferred_flavors if pref else []) or [],
        "disliked_foods": (pref.disliked_foods if pref else []) or [],
        "allergies": (pref.allergies if pref else []) or [],
        "preferred_cuisines": (pref.preferred_cuisines if pref else []) or [],
        "meal_count": (pref.meal_count if pref else 3) or 3,
    }
    return user_dict, report_dict, pref_dict


@router.post("/chat/{user_id}", summary="与智膳云 AI 营养师对话")
async def chat(
    user_id: int,
    payload: ChatReq,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    多轮对话。

    历史消息从数据库读，而不是让前端每次都把整段对话传上来 ——
    前端传容易被篡改（用户可以伪造一条"assistant 说可以随便吃"塞进来影响模型），
    而且长对话会让请求体膨胀。以服务端为准更安全也更省流量。
    """
    user_dict, report_dict, pref_dict = _load_context(user, db)

    # 规则引擎先判病症，让检索和提示词都有的放矢
    analysis = analyze_health(report_dict, user_dict)
    conditions = analysis.get("conditions", [])

    # 检索：病症主题 + 用户原话一起作为检索词。
    # 用户原话能补上"我最近老是胃胀"这种体检数据里没有的信息
    docs = await retrieve_knowledge(conditions, extra_query=payload.message, top_k=4)
    context = build_context(docs)

    # 取最近 N 轮历史。顺序是正序（早的在前），保持对话时间线
    history_rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.user_id == user_id, ChatMessage.session_id == payload.session_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(settings.MAX_CHAT_HISTORY)
        .all()
    )
    history = [{"role": r.role, "content": r.content} for r in reversed(history_rows)]

    profile_for_prompt = {
        "gender": user_dict.get("gender"),
        "age": user_dict.get("age"),
        "bmi": analysis.get("bmi"),
        "conditions": conditions,
        "allergies": pref_dict.get("allergies"),
    }

    citations = [
        {"title": d["title"], "category": d["category"], "score": d["score"]}
        for d in docs
    ]

    # ---- 生成回答 ----
    if settings.llm_enabled:
        try:
            messages = build_chat_prompt(payload.message, context, history, profile_for_prompt)
            answer = await llm_client.chat(messages, temperature=0.7)
        except LLMError as e:
            # 模型挂了也要给用户一个有用的回答，而不是 500
            answer = mock_engine.chat_answer(payload.message, analysis, pref_dict, docs)
            answer += f"\n\n（注：大模型调用失败已切换离线模式：{str(e)[:60]}）"
    else:
        answer = mock_engine.chat_answer(payload.message, analysis, pref_dict, docs)

    # ---- 双写：用户问题 + 助手回答 ----
    # 一次请求存两条，保证下次读取时对话是完整的一问一答
    db.add(ChatMessage(
        user_id=user_id, session_id=payload.session_id,
        role="user", content=payload.message,
    ))
    db.add(ChatMessage(
        user_id=user_id, session_id=payload.session_id,
        role="assistant", content=answer, citations=citations,
    ))
    db.commit()

    return ok(ChatResp(
        answer=answer, citations=citations, session_id=payload.session_id,
    ).model_dump())


@router.post("/analyze/{user_id}", summary="生成健康分析报告")
async def analyze(
    user_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """
    生成一份「体检解读 + 饮食建议」的文字报告。

    这个接口和 /api/health/{id}/analysis 的区别：
    那个返回的是结构化数据（给图表用），这个返回的是人话（给用户读）。
    前者是机器的语言，后者是人的语言，两个都需要。
    """
    user_dict, report_dict, pref_dict = _load_context(user, db)
    analysis = analyze_health(report_dict, user_dict)
    conditions = analysis.get("conditions", [])

    docs = await retrieve_knowledge(conditions, top_k=5)
    context = build_context(docs)

    abnormal = [f for f in analysis["risk_flags"] if f["level"] != "normal"]

    if settings.llm_enabled:
        prompt = f"""请根据以下体检数据，写一份给用户本人看的健康分析报告。

用户情况：{user_dict.get('gender') or '未知性别'}，{user_dict.get('age') or '?'}岁，
身高 {user_dict.get('height_cm') or '?'}cm，体重 {user_dict.get('weight_kg') or '?'}kg，
BMI {analysis.get('bmi')}（{analysis.get('bmi_level')}）

异常指标：
{chr(10).join(f"- {f['label']}：{f['desc']}" for f in abnormal) or '无明显异常'}

建议每日摄入：热量 {analysis['nutrition_targets'].get('calories')}kcal，
蛋白质 {analysis['nutrition_targets'].get('protein_g')}g，
钠 {analysis['nutrition_targets'].get('sodium_mg')}mg

参考资料：
{context}

要求：
1. 分三部分写：整体评估 / 需要重点关注的问题 / 具体怎么吃
2. 语气像医生跟病人解释，不要说教，不要堆专业术语
3. 每个问题给出"为什么"和"怎么做"两层，不要只喊口号
4. 如果指标需要就医，明确说出来
5. 纯文本，不要用 markdown 标题符号，用小标题加冒号即可
"""
        try:
            text = await llm_client.chat(
                [{"role": "system", "content": "你是一位经验丰富的临床营养师。"},
                 {"role": "user", "content": prompt}],
                temperature=0.6,
            )
        except LLMError:
            text = _fallback_report(analysis, abnormal)
    else:
        text = _fallback_report(analysis, abnormal)

    return ok({
        "report_text": text,
        "analysis": {k: v for k, v in analysis.items() if k != "strategies"},
        "citations": [{"title": d["title"], "category": d["category"]} for d in docs],
        "model_used": settings.LLM_MODEL if settings.llm_enabled else "rule-engine",
    })


def _fallback_report(analysis: dict, abnormal: list[dict]) -> str:
    """没有大模型时用模板拼一份结构清晰的分析报告。"""
    targets = analysis.get("nutrition_targets", {})
    lines = [
        f"整体评估：",
        f"你的 BMI 是 {analysis.get('bmi')}，属于{analysis.get('bmi_level')}范围。",
        f"本次共发现 {len(abnormal)} 项需要关注的指标，整体风险等级为 {analysis.get('risk_level')}。",
        "",
        "需要重点关注的问题：",
    ]
    if abnormal:
        for f in abnormal:
            lines.append(f"· {f['label']}：{f['desc']}")
            if f.get("advice"):
                lines.append(f"  建议：{f['advice']}")
    else:
        lines.append("· 各项指标基本正常，保持现有饮食习惯即可。")

    lines += [
        "",
        "具体怎么吃：",
        f"· 每日总热量控制在 {targets.get('calories')} kcal 左右",
        f"· 蛋白质约 {targets.get('protein_g')} g，优先鱼虾、蛋、豆制品、瘦肉",
        f"· 钠不超过 {targets.get('sodium_mg')} mg（约 {round((targets.get('sodium_mg') or 2000) / 1000 * 2.5, 1)} g 盐）",
        f"· 膳食纤维 {targets.get('fiber_g')} g 以上，蔬菜每天 300-500g",
    ]
    for s in analysis.get("strategies", []):
        lines.append(f"· {s}")
    if analysis.get("forbidden_foods"):
        lines.append("")
        lines.append("需要避开的食物：" + "、".join(analysis["forbidden_foods"][:10]))
    if analysis.get("need_medical_advice"):
        lines.append("")
        lines.append("⚠️ 你的部分指标已超出饮食可调整的范围，建议尽快到营养科或内分泌科就诊。")

    return "\n".join(lines)


@router.get("/history/{user_id}", summary="对话历史")
def history(
    user_id: int,
    session_id: str = Query(default="default"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    """返回指定会话的历史消息（正序），前端刷新页面时用来恢复对话。"""
    rows = (
        db.query(ChatMessage)
        .filter(ChatMessage.user_id == user_id, ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
        .all()
    )
    return ok([ChatMessageOut.model_validate(r).model_dump() for r in reversed(rows)])


@router.delete("/history/{user_id}", summary="清空对话历史")
def clear_history(
    user_id: int,
    session_id: str = Query(default="default"),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    deleted = (
        db.query(ChatMessage)
        .filter(ChatMessage.user_id == user_id, ChatMessage.session_id == session_id)
        .delete()
    )
    db.commit()
    return ok({"deleted": deleted}, "已清空")
