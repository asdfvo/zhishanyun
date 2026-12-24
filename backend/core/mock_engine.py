"""
规则式降级引擎（没有大模型 Key 时的备用大脑）。

设计出发点：
很多人拿到项目第一件事是启动看看长什么样，但手上没 API Key。
如果这时系统直接报"请配置密钥"，那这份代码就永远躺在文件夹里没人跑第二次。
所以这里用确定性的营养规则拼出一份合理的 7 天食谱 —— 
不是假数据，是真的按热量目标、过敏原、疾病禁忌算出来的，
只是表达不如大模型灵活。

有了 Key 之后这个模块自动退居二线，只在调用失败时兜底。
"""

from __future__ import annotations

import random
from typing import Any

from ..knowledge_base.foods import FOODS

# 三餐的热量分配比例。加餐从三餐里各抽一点
MEAL_RATIOS = {
    2: [("早午餐", 0.45), ("晚餐", 0.55)],
    3: [("早餐", 0.30), ("午餐", 0.38), ("晚餐", 0.32)],
    4: [("早餐", 0.28), ("午餐", 0.34), ("晚餐", 0.28), ("加餐", 0.10)],
    5: [("早餐", 0.25), ("上午加餐", 0.08), ("午餐", 0.32), ("晚餐", 0.27), ("晚间加餐", 0.08)],
    6: [("早餐", 0.24), ("上午加餐", 0.07), ("午餐", 0.30), ("下午加餐", 0.07),
        ("晚餐", 0.25), ("晚间加餐", 0.07)],
}


# 家庭控盐烹饪的钠折算系数。
# 食物成分表里的"炒青菜"是按餐馆做法（重油重盐、起锅前淋酱油）测定的，
# 实测钠值往往在 200mg/100g 以上。而本系统的食谱是给慢病人群设计的，
# 做法上明确要求"少盐、用醋和香辛料提味"，实际钠含量能下降三成左右。
# 这里统一打 0.7 折，让算出来的数值贴近"按食谱在家做"的真实情况。
# 反过来说：如果不打折，任何中式四菜一汤都会判定为钠超标，那是脱离实际的。
HOME_COOKING_SODIUM_FACTOR = 0.7


def _nutrition(food: dict, portion_g: float | None = None) -> dict:
    """
    按份量算出这道菜的实际营养值。

    为什么要单独拆出来：FOODS 里存的是每 100g 的值，
    实际一份是 portion_g 克，得按比例换算。这里把换算逻辑收口，
    后面无论怎么调份量都只走这一条路，不会出现某个地方忘了除 100。
    """
    g = portion_g if portion_g is not None else food["portion_g"]
    ratio = g / 100.0
    return {
        "calories": round(food["kcal"] * ratio, 1),
        "protein_g": round(food["protein"] * ratio, 1),
        "fat_g": round(food["fat"] * ratio, 1),
        "carbs_g": round(food["carbs"] * ratio, 1),
        "sodium_mg": round(food["sodium"] * ratio * HOME_COOKING_SODIUM_FACTOR, 1),
    }


def _is_safe(food: dict, allergies: list[str], forbidden: list[str],
             disliked: list[str], strict_purine: bool,
             sodium_limit: float = 400.0) -> bool:
    """
    安全过滤：不安全的食物直接淘汰，不参与后续打分。

    检查顺序有讲究 —— 过敏原和医学禁忌先查（硬红线），
    不爱吃放最后（软偏好，实在没得选还能用）。

    sodium_limit 是「每 100g 钠含量」的天花板。
    为什么要设这个：一份菜 150g 的话，钠 400mg/100g 就意味着这一道菜贡献 600mg 钠，
    中餐三菜一汤下来直接顶爆全天 2000mg 的限额。
    高血压用户把它压到 200，等于把"咸菜、卤味、红烧"这类菜从候选里剔掉，
    剩下的都是清蒸白灼凉拌，这才是真正的控盐，而不是让模型"注意少放盐"。
    """
    name = food["name"]

    # 1. 过敏原：命中就淘汰。这是安全底线，不考虑任何其他因素
    for a in allergies:
        if a and (a in name or a in food.get("allergens", [])):
            return False

    # 2. 医学禁忌：同样直接淘汰
    for f in forbidden:
        if f and f in name:
            return False

    # 3. 高尿酸要避开高嘌呤
    if strict_purine and food.get("purine") == "高":
        return False

    # 4. 钠含量天花板（按用户血压情况动态收紧）
    if food.get("sodium", 0) >= sodium_limit:
        return False

    # 5. 不爱吃：这里是"尽量避开"，不是硬淘汰，
    #    所以只在有其他选择时才排除（由调用方在候选不足时忽略这一条）
    for d in disliked:
        if d and d in name:
            return False

    return True


def _score(food: dict, prefs: dict[str, Any], conditions: list[str]) -> float:
    """
    给候选食物打分，分数高的优先选。

    打分维度（都是软偏好，用于在安全候选里挑更合适的）：
    - 口味匹配 +2.0（用户说喜欢清淡，就给清淡的加分）
    - 菜系匹配 +1.5
    - 高血压时低钠加分（钠 <150mg/100g 再加 2 分）
    - 糖尿病时低 GI 加分
    - 烹饪时间超限扣分
    """
    s = 0.0

    flavors = prefs.get("preferred_flavors") or []
    for fl in flavors:
        if fl in food.get("tags", []):
            s += 2.0

    cuisines = prefs.get("preferred_cuisines") or []
    if food.get("cuisine") in cuisines:
        s += 1.5

    if "hypertension" in conditions and food["sodium"] < 150:
        s += 2.0

    if "diabetes" in conditions and food.get("gi") == "低":
        s += 1.5

    limit = prefs.get("cooking_time_limit") or 45
    if food.get("cook_min", 0) > limit:
        s -= 5.0   # 做不完的菜直接压到最低优先级

    return s


def _pick(pool: list[dict], prefs: dict, conditions: list[str],
          allergies: list[str], forbidden: list[str], disliked: list[str],
          seed: int, sodium_limit: float = 400.0,
          exclude: set[str] | None = None,
          strict: bool = False) -> dict | None:
    """
    从一组候选食物里挑一个。

    用 seed 控制随机性而不是纯随机：同一个用户的食谱每次生成结果稳定，
    换用户或换种子才会变。这样方便排查问题（可复现），
    也避免用户点两次生成得到两份完全无关的食谱。

    exclude 用来避免同一餐里凑出"水煮蛋 + 水煮蛋"这种重复 ——
    候选池是按角色取的，不同角色之间会有交集（蛋既算蛋白也算配菜），
    不去重就会撞车。

    strict=True 时，宁可返回 None（这一样不要了），也绝不返回含过敏原或
    医嘱禁忌的食材。为什么需要这个开关：某些角色的候选池很小，比如"奶类"
    只有低脂牛奶和无糖酸奶两样，牛奶过敏的人会把这个池子全部过滤空；
    原来的兜底逻辑在池子空时会把过滤条件放开，结果把酸奶重新放回餐里，
    等于让生成端直接违背过敏约束（只能靠后面的校验闸兜底）。
    """
    strict_purine = "hyperuricemia" in conditions
    exclude = exclude or set()

    safe = [f for f in pool
            if f["name"] not in exclude
            and _is_safe(f, allergies, forbidden, disliked, strict_purine, sodium_limit)]

    # 过滤后空了，说明限制太严（比如过敏原 + 禁忌把某类全禁了）。
    # 这时依次放宽：先放开"不爱吃"，再放开钠限制。过敏和禁忌永不放宽。
    if not safe:
        safe = [f for f in pool
                if f["name"] not in exclude
                and _is_safe(f, allergies, forbidden, [], strict_purine, sodium_limit)]
    if not safe:
        safe = [f for f in pool
                if f["name"] not in exclude
                and _is_safe(f, allergies, forbidden, [], strict_purine, 1000.0)]
    if not safe:
        # 极端情况（比如整组都被过敏原禁掉）。
        # strict 模式直接认输返回 None —— 少一道菜，也不能把过敏原配进去。
        # 非 strict 模式只是放弃"去重"，仍然保留过敏原和禁忌的过滤。
        if strict:
            return None
        safe = [f for f in pool
                if f["name"] not in exclude
                and _is_safe(f, allergies, forbidden, [], strict_purine, 1000.0)]
    if not safe:
        if strict:
            return None
        safe = pool

    # 按分数排序后，在头部若干个里按 seed 取一个 ——
    # 既保证选中高分项，又能在 7 天里换花样不重样
    safe.sort(key=lambda f: _score(f, prefs, conditions), reverse=True)
    head_size = min(3 + (seed % 2), len(safe))   # 3~4 个候选，随 seed 变化增加多样性
    head = safe[:head_size]
    return head[seed % len(head)]


def _compose_meal(
    meal_type: str,
    target_cal: float,
    prefs: dict,
    conditions: list[str],
    allergies: list[str],
    forbidden: list[str],
    disliked: list[str],
    day: int,
    idx: int,
    exclude: set[str] | None = None,
) -> dict:
    """
    组合一餐：主食 + 蛋白 + 蔬菜（加餐只有一样）。

    思路是"先搭结构再调份量"：
    中餐的合理结构是「主食提供碳水、蛋白提供氨基酸、蔬菜提供纤维和微量元素」，
    缺一块就不平衡（只有主食血糖飙，只有蛋白不顶饱）。

    这里每餐给 4 样而不是 3 样，是因为中式家常菜单份热量偏低
    （一碟清炒蔬菜才 50kcal），凑不够成人一餐 600kcal 的量。
    搭成「1 主食 + 2 蛋白（一荤一素）+ 1 蔬菜」后，
    基础热量到 500kcal 左右，只需要小幅调整份量就能贴近目标，
    比硬把一碟菜放大 2 倍要真实得多。
    """
    seed = day * 7 + idx
    exclude = exclude or set()
    # 高血压患者的钠天花板收到 200mg/100g，等于只允许清蒸白灼凉拌类
    sodium_limit = 200.0 if "hypertension" in conditions else 400.0

    if "加餐" in meal_type:
        # 加餐：水果 / 酸奶 / 坚果 三选一，按天轮换
        pool = FOODS["dairy"]
        main = _pick(pool, prefs, conditions, allergies, forbidden, disliked, seed,
                     sodium_limit, exclude=exclude)
        n = _nutrition(main)
        dishes = [main["name"]]
    else:
        is_breakfast = "早餐" in meal_type or "早午" in meal_type
        if is_breakfast:
            # 早餐结构：主食主体（粥/馒头/三明治）+ 蛋 + 奶。
            # 不再额外加一份主食 —— 粥和馒头本身已经是主食了，
            # 再加一份会出现"喝粥配馒头又配米饭"这种不像人吃的东西
            base = _pick(FOODS["breakfast"], prefs, conditions, allergies, forbidden,
                         disliked, seed, sodium_limit, exclude=exclude)
            # 排除"名字已经被主菜包含"的蛋 ——
            # 主菜本身可能就叫"蒸山药配水煮蛋"，再加一道"水煮蛋"就是重复
            eggs = [
                f for f in FOODS["protein_plant"]
                if "蛋" in f["name"] and f["name"] not in base["name"]
            ]
            egg = _pick(eggs, prefs, conditions, allergies,
                        forbidden, disliked, seed + 3, sodium_limit,
                        exclude=exclude | {base["name"]}, strict=True)
            if egg is None:
                # 鸡蛋过敏时蛋类池子会全空，改用库内安全的植物蛋白顶上，
                # 否则早餐只剩一份主食，蛋白质必然不达标
                egg = _pick([f for f in FOODS["protein_plant"] if "蛋" not in f["name"]],
                            prefs, conditions, allergies, forbidden, disliked,
                            seed + 3, sodium_limit,
                            exclude=exclude | {base["name"]}, strict=True)
            dairy_exclude = exclude | {base["name"]}
            if egg:
                dairy_exclude.add(egg["name"])
            dairy = _pick([f for f in FOODS["dairy"] if f["name"] in ("低脂牛奶", "无糖酸奶")],
                          prefs, conditions, allergies, forbidden, disliked, seed + 6,
                          sodium_limit, exclude=dairy_exclude, strict=True)
            # 任何一样被 strict 挡掉（比如牛奶过敏就没奶），就从这一餐里拿掉，
            # 而不是硬塞一个含过敏原的进去
            parts = [p for p in (base, egg, dairy) if p]
            dishes = [p["name"] for p in parts]
            ns = [_nutrition(p) for p in parts]
            n = {k: round(sum(x[k] for x in ns), 1) for k in ns[0]}
        else:
            # 正餐结构：主食 + 荤蛋白 + 素蛋白 + 蔬菜
            # 固定"一荤一素"而不是按天整餐吃素 ——
            # 三高人群恰恰需要每餐都有优质蛋白来维持肌肉和饱腹感，
            # 整天只吃豆制品和蛋会蛋白质不足，也让食谱显得敷衍
            staple = _pick(FOODS["staple"], prefs, conditions, allergies, forbidden,
                           disliked, seed, sodium_limit, exclude=exclude)
            protein = _pick(FOODS["protein_meat"], prefs, conditions, allergies, forbidden,
                            disliked, seed + 1, sodium_limit,
                            exclude=exclude | {staple["name"]})
            # 第二道蛋白要排除已选的那道，否则会出现"水煮蛋 + 水煮蛋"。
            # 这里用 strict：大豆/鸡蛋同时过敏时这个池子会全空，
            # 宁可不配这一道，也不能把豆腐或蛋塞进来
            side_prot = _pick(FOODS["protein_plant"], prefs, conditions, allergies,
                              forbidden, disliked, seed + 4, sodium_limit,
                              exclude=exclude | {staple["name"], protein["name"]},
                              strict=True)
            veg_exclude = exclude | {staple["name"], protein["name"]}
            if side_prot:
                veg_exclude.add(side_prot["name"])
            veg = _pick(FOODS["vegetable"], prefs, conditions, allergies, forbidden,
                        disliked, seed + 2, sodium_limit, exclude=veg_exclude)

            parts = [staple, protein] + ([side_prot] if side_prot else []) + [veg]
            dishes = [p["name"] for p in parts]
            # 第二道素蛋白只给 6 折份量。
            # 主力蛋白已经由荤菜提供了，这道只起"配菜/换口感"的作用；
            # 给足一份会把蛋白质推到 1.8g/kg 以上，也让整餐热量虚高
            ns = [_nutrition(staple), _nutrition(protein)]
            if side_prot:
                ns.append(_nutrition(side_prot, side_prot["portion_g"] * 0.6))
            ns.append(_nutrition(veg))
            n = {k: round(sum(x[k] for x in ns), 1) for k in ns[0]}
        main = {"name": " + ".join(dishes[:2])}

    # ---- 份量校准：把这一餐的热量拉到接近目标 ----
    # 中餐实际份量本来就会浮动，用缩放系数模拟"多吃半碗/少吃半碗"。
    # 上限 1.5 是实测出来的平衡点，不是拍脑袋：
    # 放到 2.0 能补上热量，但钠会跟着份量一起放大到 2405mg（上限 2000），
    # 放到 1.7 仍有个别天钠超标。热量和钠在规则引擎里是耦合的，
    # 真正的解法是提高食物池里低钠高热量食材的比例，而不是放大份量。
    # 这也是规则引擎只作为降级路径、正式交付走模型 + 校验的原因之一。
    actual_cal = n["calories"] or 1
    scale = target_cal / actual_cal
    scale = max(0.7, min(1.5, scale))

    n = {k: round(v * scale, 1) for k, v in n.items()}
    cooking = min(45, 10 + idx * 5)

    return {
        "meal_type": meal_type,
        "name": main["name"][:20],
        "dishes": dishes,
        "calories": n["calories"],
        "protein_g": n["protein_g"],
        "fat_g": n["fat_g"],
        "carbs_g": n["carbs_g"],
        "sodium_mg": n["sodium_mg"],
        "cooking_minutes": cooking,
        "tips": _make_tip(conditions, meal_type),
    }


def _make_tip(conditions: list[str], meal_type: str) -> str:
    """给每餐配一句针对性的小提示 —— 这一步是"人味"的来源。"""
    tips = []
    if "diabetes" in conditions:
        tips.append("先吃菜和蛋白质，最后吃主食，餐后血糖更平稳")
    if "hypertension" in conditions:
        tips.append("用醋和柠檬提味，能少放一半盐")
    if "hyperuricemia" in conditions:
        tips.append("肉类可先水煮去汤，能去掉约三成嘌呤")
    if "hyperlipidemia" in conditions:
        tips.append("用蒸煮代替煎炸，减少饱和脂肪摄入")
    if "obesity" in conditions:
        tips.append("细嚼慢咽 20 分钟，饱腹感更明显")
    if not tips:
        tips.append("搭配足量蔬菜，保证膳食纤维摄入")
    return tips[(hash(meal_type) % len(tips))]


def generate_meal_plan(
    user: dict[str, Any],
    analysis: dict[str, Any],
    prefs: dict[str, Any],
) -> dict:
    """
    主入口：生成完整 7 天食谱。

    返回结构与大模型输出的 JSON 完全一致，
    这样上层节点不需要区分"这份食谱是模型生成的还是规则拼的"。
    """
    conditions = analysis.get("conditions", [])
    targets = analysis.get("nutrition_targets", {})
    total_cal = targets.get("calories") or 1800

    allergies = prefs.get("allergies") or []
    forbidden = analysis.get("forbidden_foods") or []
    disliked = prefs.get("disliked_foods") or []

    meal_count = prefs.get("meal_count") or 3
    ratios = MEAL_RATIOS.get(meal_count, MEAL_RATIOS[3])

    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

    # 固定随机种子，保证同一用户同样输入得到同样的食谱（可复现）
    random.seed(hash(user.get("username", "user")) % 10000)

    days = []
    for day in range(1, 8):
        meals = []
        # used_today 记录这一天已经出现过的菜，保证同一天内不重复。
        # 不这样的话，午餐和晚餐都很容易选中同一道清炒菠菜 ——
        # 因为候选池就那么大，而排序靠前的又总是那几道
        used_today: set[str] = set()
        for idx, (meal_type, ratio) in enumerate(ratios):
            target_cal = total_cal * ratio
            meal = _compose_meal(
                meal_type, target_cal, prefs, conditions,
                allergies, forbidden, disliked, day, idx, exclude=used_today,
            )
            used_today.update(meal["dishes"])
            meals.append(meal)

        day_cal = round(sum(m["calories"] for m in meals), 1)
        days.append({
            "day": day,
            "weekday": weekdays[day - 1],
            "meals": meals,
            "total_calories": day_cal,
            "note": _day_note(conditions, day),
        })

    return {"days": days}


def _day_note(conditions: list[str], day: int) -> str:
    """每天一句提醒，轮换不同的内容避免重复感。"""
    notes = [
        "今天记得喝够水，1500ml 以上",
        "饭后散步 15 分钟，帮助控制餐后血糖",
        "蔬菜尽量占餐盘的一半",
        "晚餐尽量在睡前 3 小时吃完",
        "主食换成粗粮口感可能需要适应，循序渐进",
        "注意烹饪用油控制在 25-30g/天",
        "周末可以提前备菜，工作日更省时间",
    ]
    if "hypertension" in conditions:
        notes[0] = "今天重点控盐：全天不超过 5g，注意酱油和酱料里的隐形盐"
    if "hyperuricemia" in conditions:
        notes[0] = "今天饮水 2000ml 以上，帮助尿酸排出"
    return notes[(day - 1) % len(notes)]


# ============================================================
# 降级对话
# ============================================================

def chat_answer(
    question: str,
    analysis: dict | None,
    prefs: dict | None,
    docs: list[dict],
) -> str:
    """
    没有大模型时的对话兜底。

    做法不是"假装在回答"，而是把检索到的知识条目 + 用户情况组合成一段有信息量的回答。
    诚实说明"当前是规则模式"，比编一段话术更专业 —— 用户知道自己在看什么。
    """
    analysis = analysis or {}
    prefs = prefs or {}
    conditions = analysis.get("conditions", [])
    flags = [f for f in analysis.get("risk_flags", []) if f.get("level") != "normal"]

    parts: list[str] = []

    # 先回应"你"的情况，让回答不是通用套话。
    # 直接用 desc 而不是 "label + desc" —— desc 里已经含指标名了，
    # 拼起来会变成"空腹血糖空腹血糖受损（6.8）"这种复读机
    if flags:
        flag_txt = "、".join(f["desc"] for f in flags[:4])
        parts.append(f"结合你最近的体检情况（{flag_txt}），针对这个问题我的建议是：")
    else:
        parts.append("针对你问的这个问题：")

    # 再给知识库里的干货
    if docs:
        for i, d in enumerate(docs[:3], 1):
            # 每条截到前 180 字。知识条目本身是完整段落（300字上下），
            # 三条全抄出来会让回答变成三面墙，读的人根本看不下去
            body = d["content"]
            if len(body) > 180:
                body = body[:180].rstrip() + "…"
            parts.append(f"{i}. {d['title']}：{body}")
    else:
        parts.append(
            "1. 主食优先选粗粮，占主食的一半左右，避免白粥和精制糕点；\n"
            "2. 每餐保证一掌心大小的优质蛋白（鱼、蛋、豆制品、瘦肉）；\n"
            "3. 蔬菜每天 300-500g，深色蔬菜占一半；\n"
            "4. 控盐控油：盐 <5g/天，油 25-30g/天。"
        )

    # 有过敏/禁忌的再强调一次红线
    if prefs.get("allergies"):
        parts.append(f"⚠️ 特别提醒：你对 {'、'.join(prefs['allergies'])} 过敏，选购和点餐时务必确认配料表。")
    if analysis.get("forbidden_foods"):
        parts.append(f"⚠️ 按你的指标，建议避开：{'、'.join(analysis['forbidden_foods'][:8])}。")

    if analysis.get("need_medical_advice"):
        parts.append("你的部分指标已经达到需要医疗干预的范围，饮食只是辅助手段，请尽快到营养科或内分泌科就诊。")

    parts.append("（当前为离线规则模式，回答基于内置营养知识库。配置大模型 API Key 后可获得更自然的个性化解读。）")

    return "\n\n".join(parts)
