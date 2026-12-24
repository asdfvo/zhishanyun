"""
食物营养数据库。

用途有两个：
1. 无 API Key 降级模式下，靠它按规则拼出营养合理的 7 天食谱
2. 校验节点计算热量/蛋白/钠时，需要知道"这道菜大概含多少营养"

字段说明（营养值统一为「每 100g」的数值，份量由 portion_g 决定）：
    name        食物/菜名
    portion_g   一份大概多少克（一个人一餐的常规量）
    kcal        热量 kcal/100g
    protein     蛋白质 g/100g
    fat         脂肪 g/100g
    carbs       碳水 g/100g
    sodium      钠 mg/100g（炒菜类因为酱油盐会明显偏高）
    purine      嘌呤等级：低 / 中 / 高（高尿酸人群的硬约束）
    allergens   可能含的过敏原（牛奶/鸡蛋/大豆/鱼/虾/坚果/花生/麸质）
    tags        口味标签，用来匹配用户偏好
    cook_min    大致烹饪分钟数
    cuisine     菜系

数据来源为国家食物成分表的常见值，取整到易读的精度。
"""

# 每 100g 营养值
FOODS: dict[str, list[dict]] = {

    # ==================== 主食 ====================
    "staple": [
        {"name": "糙米饭", "portion_g": 150, "kcal": 112, "protein": 2.6, "fat": 0.9, "carbs": 23.0,
         "sodium": 2, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 30,
         "cuisine": "家常", "gi": "低"},
        {"name": "燕麦饭", "portion_g": 150, "kcal": 110, "protein": 3.4, "fat": 1.8, "carbs": 20.0,
         "sodium": 3, "purine": "低", "allergens": ["麸质"], "tags": ["清淡"], "cook_min": 25,
         "cuisine": "家常", "gi": "低"},
        {"name": "藜麦饭", "portion_g": 150, "kcal": 120, "protein": 4.4, "fat": 1.9, "carbs": 21.3,
         "sodium": 5, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 25,
         "cuisine": "家常", "gi": "低"},
        {"name": "荞麦面条", "portion_g": 150, "kcal": 110, "protein": 4.1, "fat": 0.7, "carbs": 22.0,
         "sodium": 60, "purine": "低", "allergens": ["麸质"], "tags": ["清淡"], "cook_min": 15,
         "cuisine": "家常", "gi": "中"},
        {"name": "玉米（水煮）", "portion_g": 180, "kcal": 112, "protein": 4.0, "fat": 1.2, "carbs": 22.8,
         "sodium": 1, "purine": "低", "allergens": [], "tags": ["清淡", "偏甜"], "cook_min": 15,
         "cuisine": "家常", "gi": "中"},
        {"name": "蒸红薯", "portion_g": 160, "kcal": 106, "protein": 1.6, "fat": 0.2, "carbs": 24.7,
         "sodium": 28, "purine": "低", "allergens": [], "tags": ["偏甜"], "cook_min": 20,
         "cuisine": "家常", "gi": "中"},
        {"name": "全麦馒头", "portion_g": 80, "kcal": 233, "protein": 8.5, "fat": 1.5, "carbs": 47.0,
         "sodium": 165, "purine": "低", "allergens": ["麸质"], "tags": ["清淡"], "cook_min": 5,
         "cuisine": "北方菜", "gi": "中"},
        {"name": "白米饭", "portion_g": 150, "kcal": 116, "protein": 2.6, "fat": 0.3, "carbs": 25.9,
         "sodium": 2, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 25,
         "cuisine": "家常", "gi": "高"},
        {"name": "山药", "portion_g": 150, "kcal": 57, "protein": 1.9, "fat": 0.2, "carbs": 12.4,
         "sodium": 19, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 20,
         "cuisine": "家常", "gi": "中"},
        {"name": "土豆", "portion_g": 150, "kcal": 81, "protein": 2.0, "fat": 0.2, "carbs": 17.8,
         "sodium": 5, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 20,
         "cuisine": "家常", "gi": "中"},
    ],

    # ==================== 优质蛋白（荤） ====================
    "protein_meat": [
        {"name": "清蒸鲈鱼", "portion_g": 120, "kcal": 105, "protein": 18.6, "fat": 3.4, "carbs": 0,
         "sodium": 210, "purine": "中", "allergens": ["鱼"], "tags": ["清淡", "鲜香"], "cook_min": 15,
         "cuisine": "粤菜"},
        {"name": "香煎三文鱼", "portion_g": 100, "kcal": 139, "protein": 17.2, "fat": 7.8, "carbs": 0,
         "sodium": 180, "purine": "中", "allergens": ["鱼"], "tags": ["鲜香"], "cook_min": 12,
         "cuisine": "西餐"},
        {"name": "白灼虾", "portion_g": 100, "kcal": 93, "protein": 18.6, "fat": 0.8, "carbs": 2.8,
         "sodium": 165, "purine": "中", "allergens": ["虾"], "tags": ["清淡", "鲜香"], "cook_min": 8,
         "cuisine": "粤菜"},
        {"name": "水煮鸡胸肉", "portion_g": 100, "kcal": 133, "protein": 19.4, "fat": 5.0, "carbs": 1.0,
         "sodium": 63, "purine": "中", "allergens": [], "tags": ["清淡"], "cook_min": 15,
         "cuisine": "家常"},
        {"name": "卤鸡腿（去皮）", "portion_g": 100, "kcal": 146, "protein": 18.2, "fat": 7.0, "carbs": 2.0,
         "sodium": 420, "purine": "中", "allergens": [], "tags": ["偏咸", "鲜香"], "cook_min": 30,
         "cuisine": "家常"},
        {"name": "青椒炒牛肉", "portion_g": 130, "kcal": 106, "protein": 12.5, "fat": 5.2, "carbs": 2.4,
         "sodium": 380, "purine": "中", "allergens": [], "tags": ["鲜香"], "cook_min": 12,
         "cuisine": "家常"},
        {"name": "番茄炖牛腩", "portion_g": 150, "kcal": 135, "protein": 13.0, "fat": 8.0, "carbs": 3.5,
         "sodium": 350, "purine": "中", "allergens": [], "tags": ["酸甜", "鲜香"], "cook_min": 60,
         "cuisine": "家常"},
        {"name": "冬瓜瘦肉汤", "portion_g": 250, "kcal": 32, "protein": 3.5, "fat": 1.2, "carbs": 1.8,
         "sodium": 280, "purine": "中", "allergens": [], "tags": ["清淡"], "cook_min": 25,
         "cuisine": "粤菜"},
        {"name": "白灼瘦牛肉", "portion_g": 100, "kcal": 106, "protein": 20.2, "fat": 2.3, "carbs": 1.2,
         "sodium": 150, "purine": "中", "allergens": [], "tags": ["清淡"], "cook_min": 12,
         "cuisine": "家常"},
        {"name": "清蒸鳕鱼", "portion_g": 120, "kcal": 88, "protein": 20.4, "fat": 0.5, "carbs": 0,
         "sodium": 190, "purine": "中", "allergens": ["鱼"], "tags": ["清淡", "鲜香"], "cook_min": 15,
         "cuisine": "家常"},
    ],

    # ==================== 植物蛋白 ====================
    "protein_plant": [
        {"name": "凉拌豆腐", "portion_g": 150, "kcal": 82, "protein": 8.1, "fat": 3.7, "carbs": 4.2,
         "sodium": 240, "purine": "中", "allergens": ["大豆"], "tags": ["清淡"], "cook_min": 8,
         "cuisine": "家常"},
        {"name": "香菇烧豆腐", "portion_g": 160, "kcal": 78, "protein": 7.2, "fat": 3.5, "carbs": 5.0,
         "sodium": 320, "purine": "中", "allergens": ["大豆"], "tags": ["鲜香"], "cook_min": 15,
         "cuisine": "家常"},
        {"name": "水煮蛋", "portion_g": 55, "kcal": 144, "protein": 13.3, "fat": 8.8, "carbs": 2.8,
         "sodium": 131, "purine": "低", "allergens": ["鸡蛋"], "tags": ["清淡"], "cook_min": 10,
         "cuisine": "家常"},
        {"name": "蒸蛋羹", "portion_g": 120, "kcal": 74, "protein": 7.0, "fat": 4.6, "carbs": 1.6,
         "sodium": 200, "purine": "低", "allergens": ["鸡蛋"], "tags": ["清淡"], "cook_min": 12,
         "cuisine": "家常"},
        {"name": "无糖豆浆", "portion_g": 250, "kcal": 31, "protein": 3.0, "fat": 1.6, "carbs": 1.2,
         "sodium": 15, "purine": "中", "allergens": ["大豆"], "tags": ["清淡"], "cook_min": 5,
         "cuisine": "家常"},
        {"name": "毛豆（水煮）", "portion_g": 100, "kcal": 131, "protein": 13.1, "fat": 5.0, "carbs": 10.5,
         "sodium": 180, "purine": "中", "allergens": ["大豆"], "tags": ["清淡"], "cook_min": 12,
         "cuisine": "家常"},
    ],

    # ==================== 蔬菜 ====================
    "vegetable": [
        {"name": "蒜蓉西兰花", "portion_g": 150, "kcal": 36, "protein": 4.1, "fat": 1.2, "carbs": 4.3,
         "sodium": 210, "purine": "低", "allergens": [], "tags": ["清淡", "鲜香"], "cook_min": 8,
         "cuisine": "家常"},
        {"name": "清炒菠菜", "portion_g": 150, "kcal": 28, "protein": 2.6, "fat": 1.1, "carbs": 4.5,
         "sodium": 190, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 6,
         "cuisine": "家常"},
        {"name": "白灼芥蓝", "portion_g": 150, "kcal": 22, "protein": 2.8, "fat": 0.6, "carbs": 2.7,
         "sodium": 160, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 6,
         "cuisine": "粤菜"},
        {"name": "凉拌黄瓜", "portion_g": 150, "kcal": 16, "protein": 0.8, "fat": 0.2, "carbs": 2.9,
         "sodium": 220, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 5,
         "cuisine": "家常"},
        {"name": "番茄炒蛋（少油）", "portion_g": 180, "kcal": 63, "protein": 4.2, "fat": 3.5, "carbs": 3.8,
         "sodium": 260, "purine": "低", "allergens": ["鸡蛋"], "tags": ["酸甜"], "cook_min": 10,
         "cuisine": "家常"},
        {"name": "清炒油麦菜", "portion_g": 150, "kcal": 15, "protein": 1.4, "fat": 0.4, "carbs": 2.1,
         "sodium": 175, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 6,
         "cuisine": "家常"},
        {"name": "木耳炒山药", "portion_g": 150, "kcal": 52, "protein": 1.9, "fat": 1.0, "carbs": 9.2,
         "sodium": 200, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 12,
         "cuisine": "家常"},
        {"name": "冬瓜汤", "portion_g": 250, "kcal": 12, "protein": 0.4, "fat": 0.2, "carbs": 2.6,
         "sodium": 150, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 20,
         "cuisine": "家常"},
        {"name": "胡萝卜炒木耳", "portion_g": 150, "kcal": 40, "protein": 1.2, "fat": 1.0, "carbs": 7.0,
         "sodium": 185, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 10,
         "cuisine": "家常"},
        {"name": "蒸南瓜", "portion_g": 150, "kcal": 23, "protein": 0.7, "fat": 0.1, "carbs": 5.3,
         "sodium": 1, "purine": "低", "allergens": [], "tags": ["偏甜", "清淡"], "cook_min": 18,
         "cuisine": "家常"},
        {"name": "紫甘蓝沙拉", "portion_g": 130, "kcal": 25, "protein": 1.2, "fat": 0.2, "carbs": 6.2,
         "sodium": 27, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 5,
         "cuisine": "西餐"},
        {"name": "苦瓜炒蛋", "portion_g": 170, "kcal": 57, "protein": 4.6, "fat": 3.2, "carbs": 3.5,
         "sodium": 230, "purine": "低", "allergens": ["鸡蛋"], "tags": ["清淡"], "cook_min": 10,
         "cuisine": "家常"},
    ],

    # ==================== 奶类 / 加餐 ====================
    "dairy": [
        {"name": "低脂牛奶", "portion_g": 250, "kcal": 54, "protein": 3.2, "fat": 1.5, "carbs": 6.0,
         "sodium": 45, "purine": "低", "allergens": ["牛奶"], "tags": ["清淡"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "无糖酸奶", "portion_g": 150, "kcal": 72, "protein": 3.2, "fat": 3.2, "carbs": 7.0,
         "sodium": 50, "purine": "低", "allergens": ["牛奶"], "tags": ["酸甜"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "原味坚果", "portion_g": 15, "kcal": 600, "protein": 18.0, "fat": 52.0, "carbs": 20.0,
         "sodium": 8, "purine": "低", "allergens": ["坚果"], "tags": ["鲜香"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "苹果", "portion_g": 180, "kcal": 53, "protein": 0.2, "fat": 0.2, "carbs": 13.7,
         "sodium": 1, "purine": "低", "allergens": [], "tags": ["酸甜"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "橙子", "portion_g": 180, "kcal": 48, "protein": 0.8, "fat": 0.2, "carbs": 11.1,
         "sodium": 1, "purine": "低", "allergens": [], "tags": ["酸甜"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "蓝莓", "portion_g": 100, "kcal": 57, "protein": 0.7, "fat": 0.3, "carbs": 14.5,
         "sodium": 1, "purine": "低", "allergens": [], "tags": ["酸甜"], "cook_min": 0,
         "cuisine": "家常"},
        {"name": "小番茄", "portion_g": 150, "kcal": 20, "protein": 0.9, "fat": 0.2, "carbs": 4.0,
         "sodium": 5, "purine": "低", "allergens": [], "tags": ["酸甜"], "cook_min": 0,
         "cuisine": "家常"},
    ],

    # ==================== 早餐主体 ====================
    "breakfast": [
        {"name": "燕麦牛奶粥", "portion_g": 300, "kcal": 47, "protein": 1.9, "fat": 1.4, "carbs": 7.2,
         "sodium": 25, "purine": "低", "allergens": ["麸质", "牛奶"], "tags": ["清淡"], "cook_min": 8,
         "cuisine": "家常"},
        {"name": "杂粮粥", "portion_g": 300, "kcal": 42, "protein": 1.5, "fat": 0.6, "carbs": 8.2,
         "sodium": 10, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 40,
         "cuisine": "家常"},
        {"name": "全麦三明治（鸡蛋生菜）", "portion_g": 150, "kcal": 168, "protein": 7.5, "fat": 5.2,
         "carbs": 22.0, "sodium": 340, "purine": "低", "allergens": ["麸质", "鸡蛋", "牛奶"],
         "tags": ["清淡"], "cook_min": 8, "cuisine": "西餐"},
        {"name": "蒸山药配水煮蛋", "portion_g": 200, "kcal": 68, "protein": 4.2, "fat": 2.5, "carbs": 8.5,
         "sodium": 45, "purine": "低", "allergens": ["鸡蛋"], "tags": ["清淡"], "cook_min": 20,
         "cuisine": "家常"},
        {"name": "小米粥", "portion_g": 300, "kcal": 46, "protein": 1.4, "fat": 0.7, "carbs": 8.4,
         "sodium": 4, "purine": "低", "allergens": [], "tags": ["清淡"], "cook_min": 30,
         "cuisine": "家常"},
        {"name": "无糖豆浆配全麦馒头", "portion_g": 200, "kcal": 96, "protein": 4.6, "fat": 2.4,
         "carbs": 15.0, "sodium": 95, "purine": "低", "allergens": ["大豆", "麸质"],
         "tags": ["清淡"], "cook_min": 6, "cuisine": "北方菜"},
    ],
}


def all_foods() -> list[dict]:
    """拍平成一个列表，方便遍历。"""
    out = []
    for group in FOODS.values():
        out.extend(group)
    return out
