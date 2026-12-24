"""
营养与体检规则引擎（确定性逻辑，不依赖大模型）。

为什么这部分坚决不用 LLM：
大模型对数字的判断是"编"出来的 —— 你问它"空腹血糖 7.2 算不算高"，
它可能对，也可能给你一个自信但错误的阈值。
但血糖 7.0 就是糖尿病诊断切点、尿酸 420 就是高尿酸界线，这些是写进指南的硬标准。
所以本项目的分工是：
    规则引擎负责「判定」（对错问题）
    大模型负责「表达」（怎么说得像人话的问题）
这样既不会出医疗事故，又能保证输出自然。

参考标准（中国成人）：
- 《中国2型糖尿病防治指南》血糖切点
- 《中国成人血脂异常防治指南》血脂分层
- 《中国高血压防治指南》血压分级
- 《中国高尿酸血症与痛风诊疗指南》尿酸切点
- BMI 用中国标准（不是 WHO 标准，中国标准更严）
"""

from __future__ import annotations

from typing import Any

from .allergens import expand_for_prompt, is_recognized, match_allergens

# ============================================================
# 一、BMI 与热量计算
# ============================================================

def calc_bmi(height_cm: float | None, weight_kg: float | None) -> float | None:
    """BMI = 体重(kg) / 身高(m)²。数据不全就返回 None，绝不瞎猜。"""
    if not height_cm or not weight_kg:
        return None
    h = height_cm / 100
    return round(weight_kg / (h ** 2), 1)


def bmi_level(bmi: float | None) -> str:
    """
    BMI 分级（中国成人标准，和 WHO 国际标准不同）：
    < 18.5 偏瘦 / 18.5~23.9 正常 / 24~27.9 超重 / >= 28 肥胖
    注意中国把超重线定在 24（WHO 是 25），因为亚洲人在同样 BMI 下体脂更高。
    """
    if bmi is None:
        return "未知"
    if bmi < 18.5:
        return "偏瘦"
    if bmi < 24:
        return "正常"
    if bmi < 28:
        return "超重"
    return "肥胖"


def calc_bmr(gender: str | None, weight_kg: float | None,
             height_cm: float | None, age: int | None) -> float | None:
    """
    基础代谢率 BMR，用 Mifflin-St Jeor 公式（目前临床公认最准的估算式）：
        男：10×体重 + 6.25×身高 - 5×年龄 + 5
        女：10×体重 + 6.25×身高 - 5×年龄 - 161
    BMR 的含义是"躺着一天不动也要烧掉的热量"，主要给内脏和大脑供能。
    """
    if not (weight_kg and height_cm and age):
        return None
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    if gender == "female":
        return round(base - 161, 1)
    # 男性或未填性别都按男性公式（偏保守，不会低估热量需求）
    return round(base + 5, 1)


def calc_tdee(bmr: float | None, activity_factor: float = 1.375) -> float | None:
    """
    每日总消耗 TDEE = BMR × 活动系数。
    1.2 久坐 / 1.375 轻度活动（每周 1-3 次运动）/ 1.55 中度 / 1.725 高强度。
    这里默认 1.375，因为大部分上班族属于这一档。
    """
    if not bmr:
        return None
    return round(bmr * activity_factor, 1)


# ============================================================
# 二、体检指标判定
# ============================================================

# 每条规则的结构：(指标字段, 中文名, 判定函数, 正常范围描述, 触发的饮食建议)
# 判定函数返回 (等级, 说明)；等级用 normal / warn / danger 三档，
# 后面聚合成 overall risk_level（low / medium / high）

def _check_fasting_glucose(v: float):
    """空腹血糖（正常 3.9~6.1 mmol/L）。"""
    if v < 3.9:
        return "warn", f"偏低（{v}），注意规律进餐避免低血糖"
    if v < 6.1:
        return "normal", f"正常（{v}）"
    if v < 7.0:
        # 6.1~7.0 叫"空腹血糖受损"，是糖尿病的预警区，还能靠饮食逆转
        return "warn", f"空腹血糖受损（{v}，≥6.1），属糖尿病前期"
    return "danger", f"偏高（{v}，≥7.0 达糖尿病诊断切点）"


def _check_postprandial(v: float):
    """餐后2小时血糖（正常 <7.8 mmol/L）。"""
    if v < 7.8:
        return "normal", f"正常（{v}）"
    if v < 11.1:
        return "warn", f"糖耐量受损（{v}，7.8~11.1）"
    return "danger", f"明显偏高（{v}，≥11.1）"


def _check_total_chol(v: float):
    """总胆固醇 TC（合适 <5.2 mmol/L）。"""
    if v < 5.2:
        return "normal", f"合适（{v}）"
    if v < 6.2:
        return "warn", f"边缘升高（{v}，5.2~6.2）"
    return "danger", f"升高（{v}，≥6.2）"


def _check_triglycerides(v: float):
    """甘油三酯 TG（合适 <1.7 mmol/L）。TG 对饮食最敏感，控糖控酒降得最快。"""
    if v < 1.7:
        return "normal", f"合适（{v}）"
    if v < 2.3:
        return "warn", f"边缘升高（{v}，1.7~2.3）"
    return "danger", f"升高（{v}，≥2.3）"


def _check_hdl(v: float):
    """
    高密度脂蛋白 HDL（俗称"好胆固醇"，越高越好）。
    注意方向：这个是低了才有问题，和其他血脂指标相反。
    """
    if v >= 1.0:
        return "normal", f"正常（{v}）"
    return "warn", f"偏低（{v}，<1.0），好胆固醇不足"


def _check_ldl(v: float):
    """低密度脂蛋白 LDL（"坏胆固醇"，合适 <3.4 mmol/L）。"""
    if v < 3.4:
        return "normal", f"合适（{v}）"
    if v < 4.1:
        return "warn", f"边缘升高（{v}，3.4~4.1）"
    return "danger", f"升高（{v}，≥4.1）"


def _check_bp(systolic: int | None, diastolic: int | None):
    """
    血压分级（收缩压/舒张压任一超标就按高的算，取两者中更严重的等级）。
    <120/80 正常；120~139/80~89 正常高值；>=140/90 高血压。
    """
    if not systolic or not diastolic:
        return "normal", "未录入"
    if systolic >= 140 or diastolic >= 90:
        return "danger", f"高血压范围（{systolic}/{diastolic}）"
    if systolic >= 120 or diastolic >= 80:
        return "warn", f"正常高值（{systolic}/{diastolic}）"
    return "normal", f"正常（{systolic}/{diastolic}）"


def _check_uric_acid(v: float, gender: str | None):
    """尿酸（男 <420，女 <360 μmol/L）。性别不同切点不同，因为雌激素促尿酸排泄。"""
    limit = 360 if gender == "female" else 420
    if v < limit:
        return "normal", f"正常（{v}）"
    if v < limit + 80:
        return "warn", f"轻度升高（{v}，>={limit}）"
    return "danger", f"明显升高（{v}）"


def _check_liver(alt: float | None, ast: float | None):
    """肝功（ALT/AST 正常 <40 U/L）。脂肪肝和酒精性肝损伤最早从这里反映出来。"""
    vals = [v for v in (alt, ast) if v is not None]
    if not vals:
        return "normal", "未录入"
    if max(vals) > 120:
        return "danger", f"明显升高（ALT {alt} / AST {ast}）"
    if max(vals) > 40:
        return "warn", f"轻度升高（ALT {alt} / AST {ast}）"
    return "normal", f"正常（ALT {alt} / AST {ast}）"


def _check_hemoglobin(v: float, gender: str | None):
    """血红蛋白（男 130~175，女 115~150 g/L）。低了是贫血，饮食要补铁。"""
    low = 115 if gender == "female" else 130
    if v < low:
        return "warn", f"偏低（{v}），提示贫血可能"
    return "normal", f"正常（{v}）"


# ============================================================
# 三、医学禁忌食物（属于"绝对不能给"，比口味偏好优先级更高）
# ============================================================

# 这些不是"建议少吃"，而是针对特定指标的硬红线。
# 一旦命中，Agent 的校验节点会直接判定食谱不合格，逼它重做。
MEDICAL_FORBIDDEN: dict[str, list[str]] = {
    "hyperuricemia": [   # 高尿酸/痛风
        "动物内脏", "猪肝", "鸡肝", "腰花", "沙丁鱼", "凤尾鱼", "浓肉汤",
        "老火汤", "火锅汤", "啤酒", "贝类", "生蚝", "虾皮", "干香菇",
    ],
    "hypertension": [    # 高血压
        "咸菜", "腌肉", "腊肉", "火腿", "香肠", "方便面", "泡菜", "腐乳", "咸鱼",
    ],
    "diabetes": [        # 糖尿病/糖耐量异常
        "含糖饮料", "可乐", "糖果", "蜜饯", "蛋糕", "奶油", "白粥", "糯米",
    ],
    "hyperlipidemia": [  # 高血脂
        "肥肉", "五花肉", "动物油", "猪油", "油炸", "炸鸡", "薯条", "奶油", "黄油", "蛋黄酥",
    ],
    "fatty_liver": [     # 脂肪肝
        "酒精", "肥肉", "油炸", "动物内脏", "含糖饮料",
    ],
}

# 各病症对应的营养策略（会作为 prompt 的硬约束喂给大模型）
NUTRITION_STRATEGY: dict[str, str] = {
    "diabetes": "控制总碳水在 45%~50% 热量，选低 GI 主食（燕麦、糙米、荞麦），粗细搭配，避免粥类和精制糖；三餐定时定量，可少量多餐。",
    "hypertension": "严格限钠 <1500mg/日（约 4g 盐），多用醋、柠檬、香辛料替代咸味；增加钾摄入（菠菜、土豆、香蕉、豆类）；DASH 饮食模式。",
    "hyperlipidemia": "饱和脂肪 <7% 热量，拒绝反式脂肪；每日膳食纤维 25~30g（燕麦β-葡聚糖、豆类）；用深海鱼、坚果替代红肉脂肪。",
    "hyperuricemia": "严格限制高嘌呤（动物内脏、浓汤、贝类、啤酒）；每日饮水 2000~3000ml 促排泄；可适量吃低脂奶制品和鸡蛋（低嘌呤优质蛋白）。",
    "fatty_liver": "控制总热量，戒酒，减少果糖（含糖饮料、蜂蜜）；蛋白质充足（1.2g/kg）帮助肝细胞修复；增加膳食纤维。",
    "obesity": "每日热量缺口 300~500kcal，蛋白质提高到 1.2~1.5g/kg 保肌肉，优先高饱腹感食物（蔬菜、菌菇、粗粮）。",
    "anemia": "增加血红素铁（瘦红肉、动物血、肝脏），搭配维生素 C 促吸收；避免餐后立刻喝浓茶咖啡（鞣酸抑铁）。",
}


def analyze_health(report: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """
    核心入口：把一份体检报告 + 用户资料，变成结构化的健康分析结果。

    处理流程：
    1. 逐项跑指标判定，收集 risk_flags（每条含指标、数值、等级、说明）
    2. 按最严重的那一项决定 overall risk_level
    3. 计算 BMI / BMR / TDEE / 目标热量
    4. 根据命中的病症，汇总禁忌食物清单和营养目标
    5. 判断是否需要建议就医（danger 项 >= 2 或关键指标严重超标）

    返回的 dict 会被塞进 LangGraph 的 state，后续节点全都依赖它。
    """
    gender = user.get("gender")
    age = user.get("age")
    height = user.get("height_cm")
    weight = user.get("weight_kg")

    flags: list[dict] = []
    conditions: list[str] = []      # 命中的病症 key，用来查禁忌和策略

    def add(key: str, label: str, value, level: str, desc: str, advice: str = ""):
        """内部小工具：把一条判定结果统一收进 flags。"""
        flags.append({
            "key": key, "label": label, "value": value,
            "level": level, "desc": desc, "advice": advice,
        })

    # ---------- 血糖 ----------
    if report.get("fasting_glucose") is not None:
        v = report["fasting_glucose"]
        lv, desc = _check_fasting_glucose(v)
        add("fasting_glucose", "空腹血糖", v, lv, desc,
            "控制精制碳水，主食换粗粮，餐后散步 15 分钟" if lv != "normal" else "")
        if lv != "normal":
            conditions.append("diabetes")

    if report.get("postprandial_glucose") is not None:
        v = report["postprandial_glucose"]
        lv, desc = _check_postprandial(v)
        add("postprandial_glucose", "餐后血糖", v, lv, desc)
        if lv != "normal" and "diabetes" not in conditions:
            conditions.append("diabetes")

    # ---------- 血脂 ----------
    if report.get("total_cholesterol") is not None:
        v = report["total_cholesterol"]
        lv, desc = _check_total_chol(v)
        add("total_cholesterol", "总胆固醇", v, lv, desc)
        if lv != "normal":
            conditions.append("hyperlipidemia")

    if report.get("triglycerides") is not None:
        v = report["triglycerides"]
        lv, desc = _check_triglycerides(v)
        add("triglycerides", "甘油三酯", v, lv, desc,
            "严格控酒控糖，甘油三酯对酒精和糖最敏感" if lv != "normal" else "")
        if lv != "normal" and "hyperlipidemia" not in conditions:
            conditions.append("hyperlipidemia")

    if report.get("ldl_cholesterol") is not None:
        v = report["ldl_cholesterol"]
        lv, desc = _check_ldl(v)
        add("ldl_cholesterol", "低密度脂蛋白", v, lv, desc)
        if lv != "normal" and "hyperlipidemia" not in conditions:
            conditions.append("hyperlipidemia")

    if report.get("hdl_cholesterol") is not None:
        v = report["hdl_cholesterol"]
        lv, desc = _check_hdl(v)
        # HDL 偏低不单列为病症，但会体现在建议里
        add("hdl_cholesterol", "高密度脂蛋白", v, lv, desc, "增加有氧运动和深海鱼摄入")

    # ---------- 血压 ----------
    sbp, dbp = report.get("systolic_bp"), report.get("diastolic_bp")
    if sbp or dbp:
        lv, desc = _check_bp(sbp, dbp)
        add("blood_pressure", "血压", f"{sbp or '-'}/{dbp or '-'}", lv, desc,
            "限盐 <5g/日，增加富钾食物，控制体重" if lv != "normal" else "")
        if lv != "normal":
            conditions.append("hypertension")

    # ---------- 尿酸 ----------
    if report.get("uric_acid") is not None:
        v = report["uric_acid"]
        lv, desc = _check_uric_acid(v, gender)
        add("uric_acid", "尿酸", v, lv, desc,
            "限制高嘌呤食物，每日饮水 2000ml 以上" if lv != "normal" else "")
        if lv != "normal":
            conditions.append("hyperuricemia")

    # ---------- 肝功 ----------
    if report.get("alt") is not None or report.get("ast") is not None:
        lv, desc = _check_liver(report.get("alt"), report.get("ast"))
        add("liver", "肝功能", f"ALT {report.get('alt') or '-'} / AST {report.get('ast') or '-'}",
            lv, desc, "戒酒，控制体重，减少油腻" if lv != "normal" else "")
        if lv != "normal":
            conditions.append("fatty_liver")

    # ---------- 血红蛋白 ----------
    if report.get("hemoglobin") is not None:
        v = report["hemoglobin"]
        lv, desc = _check_hemoglobin(v, gender)
        add("hemoglobin", "血红蛋白", v, lv, desc,
            "补充含铁食物并搭配维生素C" if lv != "normal" else "")
        if lv != "normal":
            conditions.append("anemia")

    # ---------- 体重 ----------
    bmi = calc_bmi(height, weight)
    bmi_lv = bmi_level(bmi)
    if bmi is not None:
        # BMI 不参与 overall 风险等级的"危险"判定，只做提醒
        lv = "normal" if 18.5 <= bmi < 24 else "warn"
        add("bmi", "BMI", bmi, lv, f"{bmi}（{bmi_lv}）",
            "控制总热量并增加运动" if lv != "normal" else "")
        if bmi >= 24:
            conditions.append("obesity")

    # ---------- 汇总整体风险 ----------
    # 规则：有任一 danger => high；有 2 个及以上 warn => medium；否则 low
    levels = [f["level"] for f in flags]
    danger_count = levels.count("danger")
    warn_count = levels.count("warn")
    if danger_count >= 1:
        risk_level = "high"
    elif warn_count >= 2:
        risk_level = "medium"
    else:
        risk_level = "low"

    # ---------- 热量目标 ----------
    bmr = calc_bmr(gender, weight, height, age)
    tdee = calc_tdee(bmr)

    target_calories = None
    if tdee:
        # 目标调整：肥胖减 400（安全的减重缺口），偏瘦加 300，其余维持
        if bmi and bmi >= 24:
            target_calories = round(tdee - 400)
        elif bmi and bmi < 18.5:
            target_calories = round(tdee + 300)
        else:
            target_calories = round(tdee)
        # 兜底：成人不建议低于 1200kcal，太低会导致基础代谢下降和营养缺乏
        target_calories = max(target_calories, 1200)

    # ---------- 营养目标 ----------
    nutrition_targets: dict[str, Any] = {"calories": target_calories}
    if weight:
        # 蛋白质：一般 1.0g/kg；有肾病风险时下调；减重期上调保肌肉
        protein_per_kg = 1.0
        if "obesity" in conditions:
            protein_per_kg = 1.2
        if report.get("creatinine") and report["creatinine"] > 110:
            protein_per_kg = 0.8   # 肌酐偏高提示肾功能受损，必须限蛋白
        nutrition_targets["protein_g"] = round(weight * protein_per_kg)
        nutrition_targets["fat_g"] = round((target_calories or 1800) * 0.27 / 9)  # 脂肪占 27% 热量，1g=9kcal
        nutrition_targets["carbs_g"] = round((target_calories or 1800) * 0.50 / 4)  # 碳水占 50%，1g=4kcal

    # 钠：高血压严控 1500，其他 2000
    nutrition_targets["sodium_mg"] = 1500 if "hypertension" in conditions else 2000
    nutrition_targets["fiber_g"] = 25
    if "hyperuricemia" in conditions:
        nutrition_targets["water_ml"] = 2500   # 多喝水促尿酸排泄

    # ---------- 禁忌食物（去重合并） ----------
    forbidden: list[str] = []
    for cond in conditions:
        for food in MEDICAL_FORBIDDEN.get(cond, []):
            if food not in forbidden:
                forbidden.append(food)

    # ---------- 营养策略（喂给大模型的硬约束） ----------
    strategies = [NUTRITION_STRATEGY[c] for c in conditions if c in NUTRITION_STRATEGY]

    return {
        "bmi": bmi,
        "bmi_level": bmi_lv,
        "bmr": bmr,
        "tdee": tdee,
        "target_calories": target_calories,
        "risk_level": risk_level,
        "risk_flags": flags,
        "conditions": conditions,              # 内部用，方便后续节点判断
        "nutrition_targets": nutrition_targets,
        "forbidden_foods": forbidden,
        "strategies": strategies,
        # danger 项达到 2 个，说明多系统异常，必须提示就医
        "need_medical_advice": danger_count >= 2 or (
            report.get("fasting_glucose", 0) and report["fasting_glucose"] >= 11.1
        ),
    }


# ============================================================
# 四、食谱校验（LangGraph 里 critic 节点的判据）
# ============================================================

def fill_day_totals(day: dict) -> dict:
    """
    补全一天的热量合计。

    为什么需要：prompt 里虽然要求模型给 total_calories，但真实模型经常只给
    每餐的 calories，漏掉这一天的小计。校验逻辑是按每餐累加的所以能通过，
    但前端展示和汇总摘要读的是 total_calories，漏了就会显示 0 kcal。
    这里按每餐热量兜底累加一次，保证两条链路拿到的数据一致。
    """
    meals = day.get("meals") or []
    if not day.get("total_calories"):
        day["total_calories"] = round(
            sum(float(m.get("calories") or 0) for m in meals), 1
        )
    return day


def validate_meal_plan(
    days: list[dict],
    analysis: dict,
    allergies: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """
    校验一份生成的食谱是否合格。返回 (是否通过, 问题列表)。

    为什么必须有这一步：
    大模型生成 JSON 时经常会「嘴上答应、实际照旧」——
    prompt 里写了"少盐"，它照样给你一份咸菜炒腊肉。
    所以不能信任它的自我声明，必须拿生成结果去和硬指标对账。

    五类检查：
    1. 结构完整性 —— 是不是真有 7 天、每天有没有餐
    2. 热量区间 —— 每天总热量偏离目标不能超过 20%
    3. 蛋白质下限 —— 低于 0.7g/kg 会导致肌肉流失
    4. 钠上限 —— 超过目标 20% 就等于没控盐
    5. 安全红线 —— 过敏原 / 医学禁忌食物一个都不许出现（这是最高优先级）
    """
    issues: list[str] = []
    allergy_list = [a for a in (allergies or []) if a]
    forbidden = analysis.get("forbidden_foods", [])
    targets = analysis.get("nutrition_targets", {})
    target_cal = targets.get("calories")

    # ---- 1. 结构 ----
    if not days or len(days) != 7:
        issues.append(f"天数不对：要求 7 天，实际 {len(days) if days else 0} 天")
        # 结构都不对就不用往下查了，直接返回
        return False, issues

    for d in days:
        if not d.get("meals"):
            issues.append(f"第 {d.get('day', '?')} 天没有任何餐次")

    # ---- 2~4. 数值检查 ----
    total_cal_excess_days = 0
    for d in days:
        meals = d.get("meals") or []
        day_cal = sum(float(m.get("calories") or 0) for m in meals)
        day_protein = sum(float(m.get("protein_g") or 0) for m in meals)
        day_sodium = sum(float(m.get("sodium_mg") or 0) for m in meals)

        if target_cal:
            # 允许 ±20% 浮动：真实食谱不可能每天精确到卡
            low, high = target_cal * 0.8, target_cal * 1.2
            if day_cal < low or day_cal > high:
                total_cal_excess_days += 1
                issues.append(
                    f"第 {d.get('day')} 天热量 {round(day_cal)}kcal 超出合理区间 "
                    f"{round(low)}~{round(high)}"
                )

        # 蛋白质按体重算下限（这里用目标的 80% 作为容忍线）
        if targets.get("protein_g") and day_protein < targets["protein_g"] * 0.8:
            issues.append(
                f"第 {d.get('day')} 天蛋白质仅 {round(day_protein)}g，"
                f"低于建议的 {targets['protein_g']}g"
            )

        if targets.get("sodium_mg") and day_sodium > targets["sodium_mg"] * 1.2:
            issues.append(
                f"第 {d.get('day')} 天钠 {round(day_sodium)}mg 超标"
                f"（上限 {targets['sodium_mg']}mg）"
            )

    # ---- 5. 安全红线（最高优先级）----
    # 这里曾经是一行 `if a in text` 的字面匹配，实测 9 个用例漏放 7 个
    # ——「番茄炒蛋」拦不住「鸡蛋过敏」，因为菜名里写的是「蛋」不是「鸡蛋」。
    # 现在改由 allergens 模块做同义词展开 + 误报排除 + 双通道反查，见 _check_safety。
    safety_issues, _hits, _unknown = _check_safety(days, allergy_list, forbidden)
    issues.extend(safety_issues)

    # 问题太多说明这次生成整体质量差，合并成一条免得 prompt 太长
    # （只保留前 8 条，剩下的用汇总代替 —— 否则反馈信息会撑爆上下文）
    if len(issues) > 8:
        # 截断时必须优先保住安全类问题。
        # 这里踩过一个真坑：安全类问题原本追加在列表末尾，七天热量/蛋白/钠
        # 各报一遍就有 21 条，把末尾那条「过敏原命中」直接挤掉了 ——
        # 结果是「校验报告里没有过敏原，但食谱里确实有」。
        # 数值不达标可以重做，过敏原放过去是事故，两者不能同等对待。
        safety = [i for i in issues if i.startswith("⚠️")]
        others = [i for i in issues if not i.startswith("⚠️")]
        budget = 7  # 留 1 条位置给汇总行
        kept = safety[:budget]
        kept += others[: budget - len(kept)]
        issues = kept + [f"...另有 {len(issues) - len(kept)} 项问题"]

    return len(issues) == 0, issues


# ============================================================
# 六、安全红线的细节检查（过敏原 / 医学禁忌 / 未知菜品）
# ============================================================
# 这段单独拆出来，是因为它需要返回「结构化命中」而不只是问题文本：
# 详情页要显示「第 2 天午餐命中了花生的『宫保』」，光有一句话不够用。

# 一个过敏原类别可以覆盖食物库里的多个标记。
# 食物库的 allergens 字段是按「致敏蛋白类型」标的，用户填的是口语类别，两边要对上。
_ALLERGEN_COVERS: dict[str, set[str]] = {
    "海鲜": {"鱼", "虾", "蟹", "贝类"},
    "坚果": {"坚果", "花生", "芝麻"},
}


def _food_allergen_index() -> dict[str, set[str]]:
    """
    菜名 → 该菜含有的致敏类别。延迟导入 foods，避免模块级循环依赖。
    """
    from ..knowledge_base.foods import FOODS

    return {
        f["name"]: set(f.get("allergens") or [])
        for items in FOODS.values()
        for f in items
    }


def _strip_note(name: str) -> str:
    """去掉菜名里的做法备注，如「番茄炒蛋（少油）」→「番茄炒蛋」。"""
    import re as _re

    return _re.sub(r"[（(][^）)]*[)）]", "", name or "").strip()


def _resolve_dish(dish: str, index: dict[str, set[str]]) -> set[str] | None:
    """
    把菜单里的菜名解析到食物库的成分标记。查不到返回 None。

    为什么要做模糊解析：模型不会老老实实照抄库里的名字。
    库里写「番茄炒蛋（少油）」，它可能写「番茄炒蛋」「西红柿炒鸡蛋」；
    库里写「蒜蓉西兰花」，它可能写「清炒西兰花」。
    如果只做精确匹配，这些正常菜全部会被判成「无法确认成分」，
    结果是每份模型生成的方案都过不了校验，重试三次后带着一堆假问题交付。

    解析顺序（从严到宽）：
        1. 完全一致
        2. 去掉括号备注后一致
        3. 一方包含另一方（「番茄炒蛋」⊂「番茄炒蛋（少油）」）

    注意返回空 set 和返回 None 是两件不同的事：
        空 set  = 这道菜在库里，但不含任何致敏成分 → 安全
        None    = 库里没有这道菜，成分未知 → 交给未知拦截处理
    把这两者混起来，安全判断就失效了。
    """
    if not dish:
        return None
    if dish in index:
        return index[dish]

    base = _strip_note(dish)
    if base in index:
        return index[base]

    # 最短长度限制，避免「粥」「饭」这种单字把一堆菜误匹配上
    if len(base) < 3:
        return None

    for name, tags in index.items():
        nb = _strip_note(name)
        if len(nb) < 3:
            continue
        if nb in base or base in nb:
            return tags
    return None


def _check_safety(
    days: list[dict],
    allergies: list[str],
    forbidden: list[str],
) -> tuple[list[str], list[dict], list[str]]:
    """
    三道检查，返回 (问题列表, 结构化命中, 无法确认成分的菜品)

    通道 A —— 菜名文本匹配：同义词展开，覆盖「番茄炒蛋」这种改写的写法
    通道 B —— 食物库反查：查库拿 allergens 字段，覆盖「菜名里根本不提但实际含有」
    通道 C —— 未知即拦截：查不到库的菜，无法确认成分，按不放行处理

    通道 C 是这套设计里最关键的一条。规则表永远写不完，但可以换个方向：
    不去追求「穷举所有危险食物」，而是「只要不能确认安全，就不放行」。
    这样规则覆盖率不足时，系统会倾向于拒绝而不是放行 —— 错在保守，不在伤人。
    """
    issues: list[str] = []
    hits: list[dict] = []
    index = _food_allergen_index()

    # 用户填的过敏原里面，哪些是系统没见过的。没见过不代表没问题，
    # 只是说明只能按字面 + 常见衍生词排除，覆盖面会打折，必须提示人工复核。
    unrecognized = [a for a in allergies if a and not is_recognized(a)]

    # 聚合容器：key → {days: set, ...}
    #
    # 为什么要聚合：七天都出现同一道「番茄炒蛋」时，逐天报会产生 7 条一模一样的
    # 问题，把 issues 列表撑爆（上限 8 条），结果真正的安全问题反而被截断吃掉。
    # 聚合后是「第 1、2、3…7 天的午餐都含鸡蛋」一条，既省位置又更清楚。
    agg: dict[tuple, dict] = {}

    for d in days:
        day_no = d.get("day", "?")
        for m in (d.get("meals") or []):
            meal_name = str(m.get("name") or "")
            dishes = [str(x) for x in (m.get("dishes") or [])]
            # 故意不拼 tips：tips 是营养建议文本，里面会出现「蛋白质」「少油少盐」
            # 这类词，混进来会造成「蛋白质含量」被当成「含蛋」的误杀。
            text = " ".join([meal_name] + dishes)

            # ---- 通道 A：菜名文本匹配 ----
            # 聚合键用 (过敏原, 餐次)，不区分通道 —— 同一餐里同一个过敏原
            # 被通道 A 和通道 B 同时命中的情况很常见（比如「番茄炒蛋」既是
            # 菜名里有「炒蛋」，成分表里也标了「鸡蛋」），分开报会给规划师
            # 两条意思相同的修改指令，白占 feedback 位置。
            for raw, word in match_allergens(text, allergies):
                key = ("allergen", raw, meal_name)
                slot = agg.setdefault(key, {
                    "days": set(), "allergen": raw, "meal": meal_name,
                    "word": word, "dish": text, "channel": "菜名匹配",
                })
                slot["days"].add(day_no)

            # ---- 通道 B：食物库反查 ----
            # 成分反查的证据比菜名匹配更硬（菜名是文字，成分是数据），
            # 所以命中时覆盖掉通道 A 的描述。
            for dish in dishes:
                tags = _resolve_dish(dish, index)
                if tags is None:
                    continue  # 交给通道 C
                for raw in allergies:
                    if not raw:
                        continue
                    std, _words = _normalize_for_cover(raw)
                    covered = _ALLERGEN_COVERS.get(std, {std}) | {std}
                    matched = tags & covered
                    if matched:
                        key = ("allergen", raw, meal_name)
                        slot = agg.setdefault(key, {
                            "days": set(), "allergen": raw, "meal": meal_name,
                            "word": "/".join(sorted(matched)), "dish": dish,
                            "channel": "成分反查",
                        })
                        # 已被通道 A 记过时，升级为成分反查的表述
                        if slot["channel"] == "菜名匹配":
                            slot.update({
                                "channel": "成分反查", "dish": dish,
                                "word": "/".join(sorted(matched)),
                            })
                        slot["days"].add(day_no)

            # ---- 通道 C：未知菜品 ----
            for dish in dishes:
                if _resolve_dish(dish, index) is None:
                    key = ("C", dish)
                    slot = agg.setdefault(key, {
                        "days": set(), "allergen": None, "meal": meal_name,
                        "word": dish, "dish": dish, "channel": "未知成分",
                    })
                    slot["days"].add(day_no)

    for f in forbidden:
        if not f:
            continue
        for d in days:
            day_no = d.get("day", "?")
            for m in (d.get("meals") or []):
                text = " ".join([str(m.get("name") or "")] + [str(x) for x in (m.get("dishes") or [])])
                if f in text:
                    key = ("D", f, m.get("name"))
                    slot = agg.setdefault(key, {
                        "days": set(), "allergen": None, "meal": str(m.get("name") or ""),
                        "word": f, "dish": text, "channel": "医学禁忌",
                    })
                    slot["days"].add(day_no)

    # 把聚合结果翻成人话
    for slot in agg.values():
        day_list = _fmt_days(slot["days"])
        channel = slot["channel"]
        if channel == "未知成分":
            issues.append(
                f"⚠️ 无法确认成分：{day_list} 出现「{slot['dish']}」，该菜不在食物成分库中，"
                f"无法排除过敏原与禁忌，需改用库内食材或人工确认"
            )
        elif channel == "医学禁忌":
            issues.append(f"⚠️ 医学禁忌命中：{day_list}「{slot['meal']}」含 {slot['word']}")
        elif channel == "成分反查":
            issues.append(
                f"⚠️ 过敏原命中：{day_list}「{slot['meal']}」的「{slot['dish']}」含 {slot['allergen']}"
                f"（成分标记：{slot['word']}）"
            )
        else:
            issues.append(
                f"⚠️ 过敏原命中：{day_list}「{slot['meal']}」含 {slot['allergen']}"
                f"（菜名中写作「{slot['word']}」）"
            )
        hits.append({
            "days": sorted(slot["days"]),
            "meal": slot["meal"],
            "allergen": slot["allergen"],
            "word": slot["word"],
            "dish": slot["dish"],
            "channel": channel,
        })

    if unrecognized:
        issues.append(
            f"⚠️ 过敏原无法完全校验：{'、'.join(unrecognized)} 不在系统识别的过敏原类别中，"
            f"仅按字面与常见加工形态排除，建议人工复核"
        )

    unknown = [slot["dish"] for slot in agg.values() if slot["channel"] == "未知成分"]
    return issues, hits, unknown


def _fmt_days(days: set) -> str:
    """
    把 {1,2,3,7} 格式化成「第 1、2、3、7 天」，连续段压成「第 1–3 天」。
    纯为可读性，不参与任何判断。
    """
    nums = sorted(x for x in days if isinstance(x, int))
    parts: list[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        if j - i >= 2:
            parts.append(f"{nums[i]}–{nums[j]}")
        else:
            parts.extend(str(n) for n in nums[i:j + 1])
        i = j + 1
    other = [x for x in days if not isinstance(x, int)]
    parts.extend(str(x) for x in other)
    return f"第 {'、'.join(parts)} 天" if parts else "某几天"


def _normalize_for_cover(raw: str) -> tuple[str, list[str]]:
    """把过敏原归一化到标准类别，用于和食物库的标记比对。"""
    from .allergens import normalize_allergen

    return normalize_allergen(raw)


def validate_plan_detailed(
    days: list[dict],
    analysis: dict,
    allergies: list[str] | None = None,
) -> dict[str, Any]:
    """
    validate_meal_plan 的加强版，额外返回结构化明细，给质检员和前端用。

    为什么不直接改 validate_meal_plan 的返回值：
    那个函数是公开的基础校验接口，改返回类型会让现有调用方同时炸。
    这里做加法不做修改，老调用方保持 tuple 解包不变。
    """
    allergy_list = [a for a in (allergies or []) if a]
    forbidden = analysis.get("forbidden_foods", [])

    passed, issues = validate_meal_plan(days, analysis, allergies)
    safety_issues, allergen_hits, unknown = _check_safety(days, allergy_list, forbidden)

    return {
        "passed": passed,
        "issues": issues,
        "allergen_hits": allergen_hits,
        "unknown_dishes": unknown,
        "unrecognized_allergens": [a for a in allergy_list if not is_recognized(a)],
        "safety_issue_count": len(safety_issues),
        "allergen_rule": expand_for_prompt(allergy_list),
    }
