"""
Pydantic 模型：定义 API 的"入口合同"和"出口合同"。

为什么要单独一层 schemas 而不直接返回 ORM 对象：
1. 入口校验 —— 前端传什么进来先在这里卡住，比如 age 传 "abc" 直接 422，不会污染数据库
2. 出口裁剪 —— ORM 对象里有 password_hash，绝不能返回给前端；schemas 只声明该给的字段
3. 解耦 —— 数据库改字段名时，不影响前端已对接的接口结构

统一响应格式：{code, message, data}
前端所有请求都按这一个壳解析，不用每个接口写一套判断逻辑。
"""

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")


class StandardResponse(BaseModel, Generic[T]):
    """全站统一响应外壳。"""

    code: int = 200
    message: str = "success"
    data: T | None = None


# ============================================================
# 用户
# ============================================================

class UserCreate(BaseModel):
    """注册入参。"""

    username: str = Field(..., min_length=2, max_length=50, description="登录名")
    password: str = Field(..., min_length=4, max_length=64, description="明文密码，服务端哈希后存储")
    gender: Literal["male", "female", "other"] | None = None
    age: int | None = Field(None, ge=1, le=120)
    height_cm: float | None = Field(None, ge=50, le=250)
    weight_kg: float | None = Field(None, ge=20, le=300)
    health_goals: list[str] | None = Field(None, description="如 ['weight_loss','diabetes_control']")

    @field_validator("username")
    @classmethod
    def _no_space(cls, v: str) -> str:
        """用户名不许带空格，否则前端登录时容易因为空格打不进去。"""
        v = v.strip()
        if " " in v:
            raise ValueError("用户名不能包含空格")
        return v


class UserLogin(BaseModel):
    """登录入参。"""

    username: str
    password: str


class UserUpdate(BaseModel):
    """资料更新入参，全部可选 —— 只改传了的字段。"""

    gender: Literal["male", "female", "other"] | None = None
    age: int | None = Field(None, ge=1, le=120)
    height_cm: float | None = Field(None, ge=50, le=250)
    weight_kg: float | None = Field(None, ge=20, le=300)
    health_goals: list[str] | None = None


class UserOut(BaseModel):
    """用户出参 —— 注意没有 password_hash。"""

    model_config = ConfigDict(from_attributes=True)  # 允许直接从 ORM 对象转换

    id: int
    username: str
    gender: str | None = None
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    health_goals: list[str] | None = None
    bmi: float | None = None
    created_at: datetime | None = None


class LoginResult(BaseModel):
    """登录成功返回：令牌 + 用户信息，前端存 token 后每个请求带上。"""

    token: str
    user: UserOut


# ============================================================
# 体检报告
# ============================================================

class HealthReportCreate(BaseModel):
    """体检报告录入。所有指标都可选，用户填几项就分析几项。"""

    report_name: str = Field(default="体检报告", max_length=100)

    fasting_glucose: float | None = Field(None, ge=0, le=50, description="空腹血糖 mmol/L")
    postprandial_glucose: float | None = Field(None, ge=0, le=50, description="餐后2h血糖 mmol/L")
    total_cholesterol: float | None = Field(None, ge=0, le=30, description="总胆固醇 mmol/L")
    triglycerides: float | None = Field(None, ge=0, le=50, description="甘油三酯 mmol/L")
    hdl_cholesterol: float | None = Field(None, ge=0, le=10, description="高密度脂蛋白 mmol/L")
    ldl_cholesterol: float | None = Field(None, ge=0, le=20, description="低密度脂蛋白 mmol/L")
    systolic_bp: int | None = Field(None, ge=40, le=300, description="收缩压 mmHg")
    diastolic_bp: int | None = Field(None, ge=20, le=200, description="舒张压 mmHg")
    uric_acid: float | None = Field(None, ge=0, le=2000, description="尿酸 μmol/L")
    creatinine: float | None = Field(None, ge=0, le=3000, description="肌酐 μmol/L")
    bun: float | None = Field(None, ge=0, le=100, description="尿素氮 mmol/L")
    alt: float | None = Field(None, ge=0, le=5000, description="谷丙转氨酶 U/L")
    ast: float | None = Field(None, ge=0, le=5000, description="谷草转氨酶 U/L")
    hemoglobin: float | None = Field(None, ge=0, le=300, description="血红蛋白 g/L")
    notes: str | None = None


class HealthReportOut(HealthReportCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    created_at: datetime | None = None


# ============================================================
# 口味偏好
# ============================================================

class TastePreferenceIn(BaseModel):
    """口味偏好入参（全量覆盖式保存）。"""

    preferred_flavors: list[str] = Field(default_factory=list, description="喜欢的口味")
    disliked_foods: list[str] = Field(default_factory=list, description="不吃的食材")
    preferred_cuisines: list[str] = Field(default_factory=list, description="偏好菜系")
    allergies: list[str] = Field(default_factory=list, description="过敏原，Agent 会硬拦截")
    cooking_time_limit: int = Field(45, ge=5, le=240, description="单餐烹饪分钟上限")
    difficulty_preference: Literal["easy", "medium", "hard"] = "medium"
    budget_level: Literal["low", "medium", "high"] = "medium"
    meal_count: int = Field(3, ge=2, le=6, description="每天几餐")


class TastePreferenceOut(TastePreferenceIn):
    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    user_id: int | None = None


# ============================================================
# 食谱
# ============================================================

class MealPlanGenerateReq(BaseModel):
    """生成食谱入参。"""

    plan_name: str = Field(default="智能周食谱", max_length=100)
    # 是否流式返回 Agent 节点进度；前端想看到"思考过程"就传 true
    stream: bool = False


class MealItem(BaseModel):
    """单餐。"""

    meal_type: str = Field(..., description="早餐/午餐/晚餐/加餐")
    name: str = ""
    dishes: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    sodium_mg: float = 0
    cooking_minutes: int = 0
    tips: str = ""


class DayPlan(BaseModel):
    """一天。"""

    day: int
    weekday: str = ""
    meals: list[MealItem] = Field(default_factory=list)
    total_calories: float = 0
    note: str = ""


class HealthAnalysis(BaseModel):
    """体检指标分析结果 —— 由规则引擎算出，不靠大模型猜。"""

    bmi: float | None = None
    bmi_level: str | None = None
    bmr: float | None = None               # 基础代谢率 kcal
    tdee: float | None = None              # 每日总消耗 kcal
    target_calories: float | None = None   # 建议摄入 kcal
    risk_level: Literal["low", "medium", "high"] = "low"
    risk_flags: list[dict] = Field(default_factory=list)   # [{key,label,value,level,advice}]
    nutrition_targets: dict = Field(default_factory=dict)  # {sodium_mg, protein_g, ...}
    forbidden_foods: list[str] = Field(default_factory=list)  # 医学禁忌（区别于过敏）
    need_medical_advice: bool = False


class MealPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    plan_name: str
    status: str
    days: dict | None = None
    shopping_list: dict | None = None
    health_analysis: dict | None = None
    risk_level: str | None = None
    retry_count: int = 0
    agent_trace: list | None = None
    rag_citations: list | None = None
    model_used: str | None = None
    error_message: str | None = None
    created_at: datetime | None = None


class MealPlanBrief(BaseModel):
    """列表页只给摘要，不带完整的 7 天数据，省流量。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    plan_name: str
    status: str
    risk_level: str | None = None
    retry_count: int = 0
    created_at: datetime | None = None


# ============================================================
# 对话
# ============================================================

class ChatReq(BaseModel):
    """对话入参。"""

    message: str = Field(..., min_length=1, max_length=2000)
    session_id: str = Field(default="default", max_length=64, description="会话标识，区分多个对话窗口")


class ChatResp(BaseModel):
    """对话出参，带引用来源方便溯源。"""

    answer: str
    citations: list[dict] = Field(default_factory=list)
    session_id: str = "default"


class ChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    citations: list | None = None
    created_at: datetime | None = None


# ============================================================
# 系统设置（模型配置）
# ============================================================

class LLMSettingsUpdate(BaseModel):
    """
    模型设置更新入参。

    api_key 留空（None / 空串）表示保持服务端已有密钥不变 ——
    前端拿不到明文密钥，所以"只改模型不改 Key"时必须靠这个语义。
    想清空密钥要显式传 clear_key=True，避免误提交空值把 Key 弄丢。
    """

    api_key: str | None = Field(None, max_length=512, description="新的 API Key；留空表示不修改")
    base_url: str | None = Field(None, max_length=300, description="OpenAI 兼容接口地址")
    model: str | None = Field(None, max_length=100, description="对话/生成用模型")
    vision_model: str | None = Field(None, max_length=100, description="图片报告识别用视觉模型")
    clear_key: bool = Field(False, description="是否清除已保存的 API Key")
