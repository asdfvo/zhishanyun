"""
RAG 编排层：把「检索」和「提示词组装」这两件事收在一处。

职责边界很清楚：
    vector_store 只管"怎么存怎么找"
    rag           管"找什么、找到后怎么塞进提示词"
    nodes         管"什么时候调它"

这样分层的好处是：将来想换检索策略（混合检索、重排序），只改 vector_store；
想改提示词风格，只改这个文件，不会牵连 Agent 流程。
"""

from __future__ import annotations

import json
from typing import Any

from .config import settings
from .vector_store import build_retrieval_queries, vector_store


# ============================================================
# 系统提示词
# ============================================================

SYSTEM_PROMPT = """你是一位持有注册营养师资质、有十年临床营养科经验的「智膳云」AI 营养师。

你的工作原则：
1. 一切建议必须有循证营养学依据，引用的时候说清依据来源（如《中国居民膳食指南2022》）
2. 针对用户的具体异常指标给出对应调整，不做泛泛而谈的"多喝水多吃菜"
3. 严格遵守用户的过敏原和疾病禁忌，这是不可逾越的红线
4. 食谱必须可落地：用中国家庭常见食材、常见做法，不写"低温慢煮72小时"这种做不出来的东西
5. 你不是医生。遇到需要药物或明确诊断的问题，必须建议就医，只提供饮食辅助建议
6. 不要编造具体的文献数据和研究结论。不确定的就说"通常建议"，不要假装精确

表达要求：
- 中文，口语化，像一个耐心的营养师在跟用户聊天，不要写成分点罗列的说明书
- 涉及数字（热量、克数）时给区间和直观参照（"约一小碗"），不要假精确
- 不要说"根据您提供的数据"这类机械开场，直接说结论

安全边界：
- 不得推荐任何减肥药、保健品替代治疗
- 不得对用户做出疾病诊断结论
- 严重异常指标（如空腹血糖≥11.1、血压≥180/110）必须明确建议尽快就医"""


# ============================================================
# 检索编排
# ============================================================

async def retrieve_knowledge(
    conditions: list[str],
    extra_query: str = "",
    top_k: int | None = None,
) -> list[dict]:
    """
    按病症多路检索并去重合并。

    为什么要去重：不同 query 很容易命中同一段知识（比如糖尿病和高血脂都会命中"膳食纤维"那条），
    不去重的话上下文里会出现重复内容，既浪费 token 又可能让模型过度强调某一点。

    排序规则：按分数降序，同时给"病症专属知识"一点加权 —— 
    泛泛的总则类内容排在后面，针对性内容排前面。
    """
    queries = build_retrieval_queries(conditions, extra_query)
    top_k = top_k or settings.TOP_K

    merged: dict[str, dict] = {}
    # 多路各取一半，避免某一路霸占全部名额
    per_query_k = max(2, top_k // max(len(queries), 1) + 1)

    for q in queries:
        # extra_query 是用户原话（对话场景）。它的权重必须比病症主题词高 ——
        # 用户问"做菜怎么控盐"，他要的就是控盐的内容，
        # 不能因为他的体检里还有糖尿病，就把碳水控制的知识顶到前面
        is_extra = bool(extra_query) and q == extra_query
        try:
            hits = await vector_store.search(q, top_k=(top_k if is_extra else per_query_k))
        except Exception:
            # 检索出错不能让整条流程挂掉 —— 没有知识库也能靠通用营养学回答
            hits = []
        for h in hits:
            item = h
            if is_extra:
                # 加固定权值而不是乘法：关键词模式的分数是"相对分"，
                # 乘法会让本来 1.0 的项溢出，加法只是往前挪位置，更好控制
                item = {**h, "score": h["score"] + 0.4, "from_user_query": True}
            key = item["content"][:80]     # 用前 80 字做去重指纹
            if key not in merged or item["score"] > merged[key]["score"]:
                merged[key] = item

    docs = list(merged.values())

    # 针对性内容加权：分类是"总则"或"误区"的降权，病症分类的升权
    def rank(d: dict) -> float:
        bonus = 0.15 if d.get("category") not in ("总则", "误区") else 0.0
        return d["score"] + bonus

    docs.sort(key=rank, reverse=True)
    return docs[:top_k]


def build_context(docs: list[dict]) -> str:
    """
    把检索结果拼成提示词里的"参考资料"段落。

    每条都带上标题和分类，模型引用时能说出"依据是xxx"，
    用户看到的是有出处的答案而不是凭空生成的结论。
    """
    if not docs:
        return "（本次未检索到专门的知识条目，请基于通用营养学常识作答，并说明这是通用建议。）"

    parts = ["以下是从营养学知识库检索到的相关资料，请优先依据这些内容作答：\n"]
    for i, d in enumerate(docs, 1):
        parts.append(f"【资料{i}·{d.get('title', '')}（{d.get('category', '')}）】\n{d['content']}")
    return "\n\n".join(parts)


# ============================================================
# 提示词组装：食谱生成
# ============================================================

# 严格的 JSON schema 说明。为什么要写得这么啰嗦：
# 大模型自由发挥时字段名会飘（一会儿 calories 一会儿 calorie 一会儿 热量），
# 字段名一飘解析就崩。把结构写死 + 给完整示例，是最有效的约束手段。
MEAL_PLAN_SCHEMA = """输出必须是这样的 JSON（不要 markdown 代码块，不要任何解释文字）：
{
  "days": [
    {
      "day": 1,
      "weekday": "周一",
      "meals": [
        {
          "meal_type": "早餐",
          "name": "菜名，简短（10字内）",
          "dishes": ["具体菜品1", "具体菜品2"],
          "calories": 450,
          "protein_g": 20,
          "fat_g": 12,
          "carbs_g": 60,
          "sodium_mg": 500,
          "cooking_minutes": 15,
          "tips": "一句话提示，如'先吃菜再吃饭有助于控糖'"
        }
      ],
      "note": "当天一句提醒"
    }
  ]
}

字段要求：
- days 必须正好 7 个，day 从 1 到 7
- 每天 meals 数量等于用户设定的每日餐数
- calories/protein_g/fat_g/carbs_g/sodium_mg 必须是数字，不能是字符串或带单位
- 每天所有 meals 的 calories 之和要贴近目标热量（误差 15% 以内）
- 每天所有 meals 的 sodium_mg 之和不得超过钠上限
- dishes 里写具体的菜名，不要写"适量蔬菜"这种模糊说法"""


def build_meal_plan_prompt(
    user: dict[str, Any],
    analysis: dict[str, Any],
    prefs: dict[str, Any],
    context: str,
    feedback: list[str] | None = None,
) -> list[dict[str, str]]:
    """
    组装生成食谱的完整对话消息。

    feedback 参数是 LangGraph 里「校验失败重来」的关键：
    校验节点会把上一版不合格的原因传回来，这里拼进提示词，
    让模型知道"上次错在哪"，而不是盲目重试一遍又得到同样的错误。
    这是带环工作流比单次调用强的地方。
    """
    targets = analysis.get("nutrition_targets", {})
    flags = analysis.get("risk_flags", [])
    abnormal = [f for f in flags if f.get("level") != "normal"]

    # ---- 用户基本情况 ----
    profile_lines = [
        f"性别：{user.get('gender') or '未填'}，年龄：{user.get('age') or '未填'}岁",
        f"身高：{user.get('height_cm') or '未填'}cm，体重：{user.get('weight_kg') or '未填'}kg",
        f"BMI：{analysis.get('bmi') or '未知'}（{analysis.get('bmi_level') or '未知'}）",
    ]
    if user.get("health_goals"):
        profile_lines.append(f"健康目标：{'、'.join(user['health_goals'])}")

    # ---- 异常指标 ----
    if abnormal:
        risk_lines = [f"- {f['label']}：{f['desc']}（{f['level']}）" for f in abnormal]
    else:
        risk_lines = ["本次体检未发现明显异常指标"]

    # ---- 硬约束 ----
    constraint_lines = []
    if analysis.get("forbidden_foods"):
        constraint_lines.append(
            "【绝对禁止出现的食物】" + "、".join(analysis["forbidden_foods"])
        )
    if prefs.get("allergies"):
        constraint_lines.append(
            "【用户过敏原，一个都不能出现】" + "、".join(prefs["allergies"])
        )
    if prefs.get("disliked_foods"):
        constraint_lines.append("【用户不爱吃的，尽量避开】" + "、".join(prefs["disliked_foods"]))
    if analysis.get("strategies"):
        constraint_lines.append(
            "【营养策略】\n" + "\n".join(f"- {s}" for s in analysis["strategies"])
        )

    # ---- 偏好 ----
    pref_lines = []
    if prefs.get("preferred_flavors"):
        pref_lines.append(f"口味偏好：{'、'.join(prefs['preferred_flavors'])}")
    if prefs.get("preferred_cuisines"):
        pref_lines.append(f"偏好菜系：{'、'.join(prefs['preferred_cuisines'])}")
    pref_lines.append(f"每日餐数：{prefs.get('meal_count') or 3} 餐")
    pref_lines.append(f"单餐烹饪时间上限：{prefs.get('cooking_time_limit') or 45} 分钟")
    pref_lines.append(f"烹饪难度偏好：{prefs.get('difficulty_preference') or 'medium'}")
    pref_lines.append(f"预算水平：{prefs.get('budget_level') or 'medium'}")

    # ---- 重复生成时的反馈 ----
    feedback_block = ""
    if feedback:
        feedback_block = (
            "\n\n⚠️ 上一版食谱有以下问题被驳回，这一版必须修正：\n"
            + "\n".join(f"- {f}" for f in feedback)
            + "\n注意：只要有一个问题没解决，整份食谱都不合格。"
        )

    user_prompt = f"""请为下面这位用户生成一份 7 天的营养食谱。

===== 用户基本情况 =====
{chr(10).join(profile_lines)}

===== 体检异常指标 =====
{chr(10).join(risk_lines)}

===== 营养目标（每天）=====
- 总热量：{targets.get('calories') or '约1800'} kcal
- 蛋白质：{targets.get('protein_g') or '约70'} g
- 脂肪：{targets.get('fat_g') or '约55'} g
- 碳水：{targets.get('carbs_g') or '约225'} g
- 钠：不超过 {targets.get('sodium_mg') or 2000} mg

===== 硬性约束（违反即不合格）=====
{chr(10).join(constraint_lines) if constraint_lines else '无特殊禁忌'}

===== 口味与烹饪偏好 =====
{chr(10).join(pref_lines)}

===== 可参考的营养知识 =====
{context}
{feedback_block}

===== 输出格式 =====
{MEAL_PLAN_SCHEMA}

现在直接输出 JSON。"""

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


# ============================================================
# 提示词组装：单日食谱（Send 并行扇出时每个分支各用一次）
# ============================================================

# 单日版 schema：外层不再是 days 数组，而是一个 day 对象。
# 为什么单独写一份而不是复用 7 天版：
# 7 天版要求「days 必须正好 7 个」，扇出后每个分支只要一天，
# 硬套那份 schema 只会让模型多输出 6 天，白烧 token 还容易串味。
DAY_SCHEMA = """输出必须是这样的 JSON（不要 markdown 代码块，不要任何解释文字）：
{
  "day": {
    "day": 1,
    "weekday": "周一",
    "meals": [
      {
        "meal_type": "早餐",
        "name": "菜名，简短（10字内）",
        "dishes": ["具体菜品1", "具体菜品2"],
        "calories": 450,
        "protein_g": 20,
        "fat_g": 12,
        "carbs_g": 60,
        "sodium_mg": 500,
        "cooking_minutes": 15,
        "tips": "一句话提示，如'先吃菜再吃饭有助于控糖'"
      }
    ],
    "note": "当天一句提醒"
  }
}

字段要求：
- day 字段必须等于本次要求生成的那一天
- meals 数量等于用户设定的每日餐数
- 所有营养数字必须是数字，不能是字符串或带单位
- 当天所有 meals 的 calories 之和要贴近目标热量（误差 15% 以内）
- 当天所有 meals 的 sodium_mg 之和不得超过钠上限
- dishes 里写具体的菜名，不要写"适量蔬菜"这种模糊说法"""


def build_day_prompt(
    user: dict[str, Any],
    analysis: dict[str, Any],
    prefs: dict[str, Any],
    context: str,
    day: int,
    weekday: str,
    feedback: list[str] | None = None,
    avoid_dishes: list[str] | None = None,
) -> list[dict[str, str]]:
    """
    组装「只生成某一天」的提示词给扇出分支用。

    与 7 天版的区别只有两处：
        1. 输出结构从 days[7] 收窄成单个 day
        2. 多一个 avoid_dishes，用来减少七天之间撞菜

    为什么值得多花这些 token：7 个分支是并行的，彼此看不见对方生成了什么，
    如果不显式告诉它「这些菜已经用过了」，七天很容易出现同一道菜反复上桌。
    这是并行换来的代价，得用 prompt 补回去。
    """
    base = build_meal_plan_prompt(user, analysis, prefs, context, feedback)
    targets = analysis.get("nutrition_targets", {})

    avoid_block = ""
    if avoid_dishes:
        avoid_block = (
            "\n\n===== 已经在其他天出现过的菜（尽量换掉，不要重复）=====\n"
            + "、".join(avoid_dishes[:20])
        )

    tail = f"""

===== 本次只要一天 =====
只生成第 {day} 天（{weekday}），不要输出其他天。
今天的营养目标：热量约 {targets.get('calories') or 1800} kcal，蛋白质约 {targets.get('protein_g') or 70} g，
钠不超过 {targets.get('sodium_mg') or 2000} mg。{avoid_block}

===== 输出格式 =====
{DAY_SCHEMA}

现在直接输出 JSON。"""

    # 直接改写 user 消息的尾部：把「生成 7 天 + 7 天 schema」替换成「生成第 N 天 + 单日 schema」。
    # 这样公共部分（体检、禁忌、偏好、参考资料）只维护一份，不会两条提示词慢慢写歪。
    messages = [dict(m) for m in base]
    messages[-1] = {"role": "user", "content": messages[-1]["content"].replace(
        "请为下面这位用户生成一份 7 天的营养食谱。",
        f"请为下面这位用户生成第 {day} 天的营养食谱。",
    ) + tail}
    return messages


# ============================================================
# 提示词组装：对话
# ============================================================

def build_chat_prompt(
    question: str,
    context: str,
    history: list[dict[str, str]] | None = None,
    user_profile: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """
    组装营养师对话的消息列表。

    history 只带最近 N 轮（settings.MAX_CHAT_HISTORY），
    因为上下文窗口有限，带太多历史会把知识库内容挤掉，反而答得更差。
    """
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # 用户画像作为一条 system 消息注入，让模型始终知道在跟谁说话
    if user_profile:
        bits = []
        if user_profile.get("gender"):
            bits.append(f"性别{user_profile['gender']}")
        if user_profile.get("age"):
            bits.append(f"{user_profile['age']}岁")
        if user_profile.get("bmi"):
            bits.append(f"BMI {user_profile['bmi']}")
        if user_profile.get("conditions"):
            bits.append(f"已知问题：{'、'.join(user_profile['conditions'])}")
        if user_profile.get("allergies"):
            bits.append(f"过敏：{'、'.join(user_profile['allergies'])}")
        if bits:
            messages.append({
                "role": "system",
                "content": "当前用户情况：" + "，".join(bits) + "。回答时结合这些情况给出针对性建议。",
            })

    # 历史对话
    if history:
        messages.extend(history[-settings.MAX_CHAT_HISTORY:])

    # 当前问题 + 检索到的知识
    messages.append({
        "role": "user",
        "content": f"""参考资料：
{context}

用户问题：{question}""",
    })
    return messages


# ============================================================
# 工具函数：从模型输出里抠出 JSON
# ============================================================

def extract_json(text: str) -> dict:
    """
    从大模型返回的文本里取出 JSON 对象。

    三种常见脏数据都要处理：
    1. 包了 markdown 代码块 ```json ... ```
    2. 前面有一段"好的，我来为您生成……"的废话
    3. 结尾多了逗号或注释

    这个函数写不写得稳，直接决定整个流程的成功率 ——
    实际项目里 90% 的"大模型输出解析失败"都出在这一步。
    """
    if not text:
        raise ValueError("模型返回为空")

    s = text.strip()

    # 剥掉 markdown 代码块围栏
    if s.startswith("```"):
        # 去掉第一行的 ```json 和最后的 ```
        lines = s.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()

    # 定位第一个 { 和最后一个 }，把中间的当 JSON
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"未找到 JSON 结构，原文前 200 字：{s[:200]}")

    candidate = s[start:end + 1]

    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        # 常见修复：删掉对象/数组最后一个元素后的多余逗号
        import re
        fixed = re.sub(r",\s*([}\]])", r"\1", candidate)
        try:
            return json.loads(fixed)
        except json.JSONDecodeError as e:
            raise ValueError(f"JSON 解析失败：{e}；片段：{candidate[:200]}") from e
