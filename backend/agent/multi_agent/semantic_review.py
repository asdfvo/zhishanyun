"""
营养方案的语义复核（LLM 层审查）。

它在整个安全体系里的位置
------------------------
审查分两层，职责严格分开：

    第一层（规则，nutrition_rules._check_safety）
        管「能不能证明安全」——数值加总、过敏原同义词、成分表反查、未知菜品拦截。
        结论是确定性的，同一份输入永远同一个结果，可以写进报告、可以审计。

    第二层（本模块，LLM）
        管「规则证明不了的部分」——复合菜名的隐含成分、烹饪方式带来的额外风险、
        地域叫法差异（车厘子=樱桃、凤梨=菠萝）、以及营养搭配层面的失衡。

为什么必须有第二层
------------------
规则能写「宫保 → 花生」「芝士 → 牛奶」这种词表，但写不出「赛螃蟹其实是鸡蛋做的」
「素鸡是豆制品」「西式浓汤基本都放奶油」——这类知识是开放的，穷举不完。
你问「规则要写到什么时候去」，答案就是：写不完。所以规则只负责守住已知的，
剩下的交给模型去扫，扫出来再回到规则去确认。

为什么不能让模型说了算
----------------------
这一层有一个非对称设计，是整个安全体系最关键的一条：

    模型有「喊停权」，没有「放行权」。

具体做法：
    - 模型只能往问题清单里「加」条目，不能删改规则已经判定的结果
    - 模型报的每一条，只要菜名能在食物库查到，就回去用规则复核一遍，
      核不上的直接丢弃（模型幻觉）
    - 模型报的营养搭配类意见，只记为「建议」，不参与「是否通过」的判定
      —— 否则模型的主观审美会绑架通过率，同一份食谱今天过明天不过

没有这三条，接一个 LLM 进来只会让审查看起来更聪明、实际上更不可靠。
"""

from __future__ import annotations

import json
from typing import Any

from ...core.allergens import normalize_allergen
from ...core.config import settings
from ...core.llm import LLMError, llm_client

SEMANTIC_REVIEW_PROMPT = """你是营养方案的安全语义复核员。数值核算已经由规则引擎完成，你不必重算热量和钠。

你只负责规则引擎算不到的部分，共三类：

一、隐含过敏原（最高优先级）
   菜名里不出现过敏原的名字，但做法或食材本身含有：
   - 宫保鸡丁含花生、赛螃蟹含鸡蛋、素鸡/千页豆腐是豆制品、西式浓汤含奶油
   - 麻酱/麻油含芝麻、蚝油含贝类与小麦、酱油含小麦、味噌含大豆
   - 鱼香/糖醋/红烧里通常不含鱼，不要误报

二、烹饪方式带来的风险
   - 腌/酱/腊/咸 类含盐极高（每 100g 常在 1500mg 以上）
   - 糖醋/拔丝/蜜汁 类含糖很高
   - 裹粉油炸/天妇罗/炸鸡 类含麸质

三、营养搭配失衡（只作为建议，不要当成硬错误）
   - 同一餐两道精制主食、全天蔬菜只有一种、七日里蛋白质来源单一
   - 三餐时间分配明显不合理

严格禁止：
- 不许因为「量不大」「应该不会严重」而放过已知风险，你的职责是提出而不是权衡
- 不许修改或推翻规则引擎已经给出的结论
- 不许评价好不好吃、像不像家常菜
- 不许编造菜名里没有的东西。你不确定就不要报。

输出格式：只输出 JSON 数组，不要任何解释文字。没有问题就输出 []。
数组每一项是一个对象，字段如下：
  day      整数，第几天
  meal     字符串，早/午/晚餐
  dish     字符串，具体菜名。这一项必须来自用户给你的菜单，不许自创
  issue    字符串，一句话说清问题
  reason   字符串，你的判断依据，要具体
  type     字符串，只能取：隐含过敏原 / 烹饪风险 / 搭配建议

示例：
[{"day":2,"meal":"午餐","dish":"宫保鸡丁","issue":"含花生","reason":"宫保做法以花生米为辅料","type":"隐含过敏原"}]
"""

# 只有这两类能让方案「不通过」。搭配建议不进硬判定，
# 否则模型的审美偏好会直接决定重试次数。
HARD_TYPES = {"隐含过敏原"}


def _fmt_menu(days: list[dict], limit_days: int = 7) -> str:
    """把菜单压缩成给模型看的紧凑文本。不传完整 JSON，省 token 也更聚焦。"""
    lines: list[str] = []
    for d in days[:limit_days]:
        day_no = d.get("day", "?")
        for m in (d.get("meals") or []):
            dishes = "、".join(str(x) for x in (m.get("dishes") or []))
            lines.append(f"第{day_no}天 {m.get('name', '')}：{dishes}")
    return "\n".join(lines)


def _parse_findings(raw: str) -> list[dict]:
    """
    从模型输出里取出 JSON 数组。

    比 extract_json 多一层容错：模型有时候会把数组包在对象里
    （{"findings": [...]}），有时候会在前后加解释文字，都要能救回来。
    """
    text = (raw or "").strip()
    if not text:
        return []

    # 去掉 markdown 代码围栏
    if "```" in text:
        parts = text.split("```")
        for p in parts:
            q = p.strip()
            if q.startswith("json"):
                q = q[4:].strip()
            if q.startswith("["):
                text = q
                break

    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
        except json.JSONDecodeError:
            pass

    # 退化：模型返回了 {"findings": [...]}
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            for key in ("findings", "issues", "results", "data"):
                v = data.get(key)
                if isinstance(v, list):
                    return [x for x in v if isinstance(x, dict)]
        except json.JSONDecodeError:
            pass
    return []


def _food_index() -> dict[str, set[str]]:
    """菜名 → 致敏类别。用于复核模型报的隐含过敏原。"""
    from ...knowledge_base.foods import FOODS

    return {
        f["name"]: set(f.get("allergens") or [])
        for items in FOODS.values()
        for f in items
    }


_COVERS: dict[str, set[str]] = {
    "海鲜": {"鱼", "虾", "蟹", "贝类"},
    "坚果": {"坚果", "花生", "芝麻"},
}


def verify_finding(finding: dict, allergies: list[str]) -> tuple[str, str]:
    """
    用确定性数据复核一条模型发现，返回 (结论, 说明)。

    结论三种：
        confirmed  食物库里查得到这道菜，且成分标记确实包含用户过敏原
        rejected   食物库里查得到，但成分标记里根本没有这个过敏原 —— 模型报错了
        unverified 食物库里查不到这道菜，规则无法确认，只能按「存疑」处理

    这一步的意义：模型最容易犯的错是「看起来像就报」。把它的结论拉回
    成分表对一遍，能挡掉大部分幻觉，而挡不掉的那部分仍然按存疑处理 ——
    在过敏原这件事上，存疑就应该拦，而不是放。
    """
    dish = str(finding.get("dish") or "")
    idx = _food_index()

    if not allergies:
        return "unverified", "用户未填写过敏原，无法核对"

    tags = idx.get(dish)
    if tags is None:
        return "unverified", f"「{dish}」不在食物成分库，无法用成分表核对"

    for raw in allergies:
        std, _ = normalize_allergen(raw)
        covered = _COVERS.get(std, {std}) | {std}
        if tags & covered:
            return "confirmed", f"成分表确认「{dish}」含 {'/'.join(sorted(tags & covered))}"
    return "rejected", f"成分表显示「{dish}」不含 {'、'.join(allergies)}，此条为误报"


def _skipped(reason: str, ok: bool = True) -> dict[str, Any]:
    """
    统一的「这一层没跑」返回格式。

    字段名必须固定成 skipped_reason，因为前端和落库都按这个名字读。
    早期版本这里用的是 reason，直接把整个 dict 存进 state，
    结果详情页显示「未执行」而不是真实原因 —— 一个字段名不一致，
    排查了半天。这类问题不会报错，只会让界面显示得很含糊。
    """
    return {
        "ok": ok,
        "skipped": True,
        "skipped_reason": reason,
        "reason": reason,  # 保留旧字段名，兼容已有调用方
        "findings": [],
    }


async def semantic_review(
    days: list[dict],
    allergies: list[str],
    rule_issues: list[str] | None = None,
    max_findings: int = 6,
) -> dict[str, Any]:
    """
    跑一轮语义复核。返回结构化结果。

    调用时机很关键：只在规则校验通过（或只剩非安全问题）时才调。
    规则都不过的时候，方案根本进不了下一轮，这时候花钱问模型是浪费。
    """
    if not days:
        return _skipped("没有方案可审")
    if not settings.llm_enabled:
        # 没有模型时不假装审过 —— 明确告诉前端这一层没跑
        return _skipped("未配置大模型，语义复核未执行")

    allergy_text = "、".join(allergies) if allergies else "无"

    try:
        raw = await llm_client.chat(
            [
                {"role": "system", "content": SEMANTIC_REVIEW_PROMPT},
                {"role": "user", "content": (
                    f"用户过敏原：{allergy_text}\n"
                    f"规则引擎已经发现的问题（不必重复，只需补充它漏掉的）：\n"
                    + ("\n".join(f"- {i}" for i in (rule_issues or [])) if rule_issues else "- 无")
                    + f"\n\n需要复核的菜单：\n{_fmt_menu(days)}"
                )},
            ],
            temperature=0.1,
            json_mode=True,
        )
    except LLMError as exc:
        return _skipped(f"模型调用失败：{exc}", ok=False)

    raw_findings = _parse_findings(raw)[:max_findings]

    # 菜单里真实存在的菜名，用来挡掉模型自创的菜
    real_dishes = {
        str(x) for d in days for m in (d.get("meals") or []) for x in (m.get("dishes") or [])
    }

    findings: list[dict] = []
    rejected: list[dict] = []

    for f in raw_findings:
        dish = str(f.get("dish") or "")
        ftype = str(f.get("type") or "")

        # 第一道过滤：菜名必须在菜单里。模型编菜名是最常见的幻觉形态。
        if dish and dish not in real_dishes:
            rejected.append({**f, "reject_reason": "菜名不在本次菜单中，疑似模型自创"})
            continue

        # 第二道过滤：隐含过敏原类必须过成分表复核
        if ftype in HARD_TYPES:
            verdict, why = verify_finding(f, allergies)
            if verdict == "rejected":
                rejected.append({**f, "reject_reason": why})
                continue
            findings.append({**f, "verdict": verdict, "verify_note": why})
        else:
            # 搭配建议类：记下来但不参与通过判定
            findings.append({**f, "verdict": "advisory", "verify_note": "仅建议，不影响是否通过"})

    hard = [f for f in findings if f.get("verdict") in ("confirmed", "unverified")
            and f.get("type") in HARD_TYPES]
    soft = [f for f in findings if f.get("verdict") == "advisory"]

    return {
        "ok": True,
        "skipped": False,
        "findings": findings,
        "rejected": rejected,
        "hard_count": len(hard),
        "soft_count": len(soft),
        "issues": _to_issues(hard),
        "suggestions": [f"{f.get('dish')}：{f.get('issue')}" for f in soft],
        "raw_count": len(raw_findings),
    }


def _to_issues(findings: list[dict]) -> list[str]:
    """把硬发现翻成和规则层同一格式的问题文本，好让 planner 一起读。"""
    out: list[str] = []
    for f in findings:
        day = f.get("day", "?")
        meal = f.get("meal", "")
        dish = f.get("dish", "")
        issue = f.get("issue", "")
        note = f.get("verify_note", "")
        if f.get("verdict") == "unverified":
            out.append(f"⚠️ 待确认（语义复核）：第 {day} 天 {meal}「{dish}」{issue}；{note}")
        else:
            out.append(f"⚠️ 过敏原命中（语义复核）：第 {day} 天 {meal}「{dish}」{issue}；{note}")
    return out
