"""
ORM 数据模型（对应 MySQL 里的 5 张表）。

设计原则：
1. 关系用外键 + relationship 双向绑定，删用户时 CASCADE 连带删掉他的所有数据
2. 结构不固定的字段（7 天食谱、购物清单、Agent 执行轨迹）用 JSON 列存
   —— 因为每天餐次结构会变，硬拆成表会导致几十张关联表，反而难维护
3. 体检指标全部允许 NULL：用户可能只填了两三项，不能强求填满
"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class User(Base):
    """用户表：账号 + 基础身体数据。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    # 存 bcrypt 哈希，绝不存明文。长度给 255 是因为 bcrypt 输出 60 字符，留余量
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # 基础生理数据，决定 BMR/TDEE 计算，全部可空
    gender: Mapped[str | None] = mapped_column(String(10), nullable=True)      # male / female
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 健康目标数组，如 ["weight_loss", "diabetes_control"]
    health_goals: Mapped[list | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # 一对多关联。cascade="all, delete-orphan" 表示父对象删了，子对象跟着删
    health_reports: Mapped[list["HealthReport"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    taste_preference: Mapped["TastePreference | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )
    meal_plans: Mapped[list["MealPlan"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    chat_messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def bmi(self) -> float | None:
        """
        BMI = 体重(kg) / 身高(m)²。
        做成 property 而不是数据库字段，因为它是算出来的派生值，
        存下来就有"改了身高忘了同步 BMI"的不一致风险。
        """
        if self.height_cm and self.weight_kg:
            h = self.height_cm / 100
            return round(self.weight_kg / (h ** 2), 1)
        return None


class HealthReport(Base):
    """体检报告表：一次体检一条记录，用户可以有多次历史体检。"""

    __tablename__ = "health_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    report_name: Mapped[str] = mapped_column(String(100), nullable=False)

    # ---- 血糖 ----
    fasting_glucose: Mapped[float | None] = mapped_column(Float, nullable=True)      # 空腹血糖 mmol/L
    postprandial_glucose: Mapped[float | None] = mapped_column(Float, nullable=True)  # 餐后2h血糖 mmol/L

    # ---- 血脂四项 ----
    total_cholesterol: Mapped[float | None] = mapped_column(Float, nullable=True)     # 总胆固醇 mmol/L
    triglycerides: Mapped[float | None] = mapped_column(Float, nullable=True)         # 甘油三酯 mmol/L
    hdl_cholesterol: Mapped[float | None] = mapped_column(Float, nullable=True)       # 高密度脂蛋白 mmol/L
    ldl_cholesterol: Mapped[float | None] = mapped_column(Float, nullable=True)       # 低密度脂蛋白 mmol/L

    # ---- 血压 ----
    systolic_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)        # 收缩压 mmHg
    diastolic_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)       # 舒张压 mmHg

    # ---- 肾功能 / 尿酸 ----
    uric_acid: Mapped[float | None] = mapped_column(Float, nullable=True)          # 尿酸 μmol/L
    creatinine: Mapped[float | None] = mapped_column(Float, nullable=True)         # 肌酐 μmol/L
    bun: Mapped[float | None] = mapped_column(Float, nullable=True)                # 尿素氮 mmol/L

    # ---- 肝功能 ----
    alt: Mapped[float | None] = mapped_column(Float, nullable=True)                # 谷丙转氨酶 U/L
    ast: Mapped[float | None] = mapped_column(Float, nullable=True)                # 谷草转氨酶 U/L

    # ---- 血常规 ----
    hemoglobin: Mapped[float | None] = mapped_column(Float, nullable=True)         # 血红蛋白 g/L

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="health_reports")


class TastePreference(Base):
    """口味偏好表：一个用户一份（一对一）。"""

    __tablename__ = "taste_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # unique=True 保证一个用户只有一条，改偏好走 update 而不是 insert
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True
    )

    # 全部用 JSON 数组存，因为这些都是多值字段
    preferred_flavors: Mapped[list | None] = mapped_column(JSON, nullable=True)    # ["清淡","鲜香"]
    disliked_foods: Mapped[list | None] = mapped_column(JSON, nullable=True)       # 不爱吃的
    preferred_cuisines: Mapped[list | None] = mapped_column(JSON, nullable=True)   # ["粤菜","川菜"]
    # 过敏原最关键 —— 命中就是安全问题，Agent 里会做硬拦截
    allergies: Mapped[list | None] = mapped_column(JSON, nullable=True)

    cooking_time_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 单餐可接受烹饪分钟数
    difficulty_preference: Mapped[str | None] = mapped_column(String(20), nullable=True)  # easy/medium/hard
    budget_level: Mapped[str | None] = mapped_column(String(20), nullable=True)     # low/medium/high
    meal_count: Mapped[int | None] = mapped_column(Integer, nullable=True)          # 每天几餐(3/4/5)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="taste_preference")


class MealPlan(Base):
    """
    食谱方案表：一次 Agent 生成的产物。

    除了 7 天食谱本身，这里还存了「Agent 协作运行痕迹」（agent_trace / retry_count / risk_level），
    这是本项目区别于"直接调一次大模型"的关键 —— 出问题时能回看 Agent 到底走了哪几个节点。
    """

    __tablename__ = "meal_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_name: Mapped[str] = mapped_column(String(100), nullable=False)

    # generating / completed / failed
    status: Mapped[str] = mapped_column(String(20), default="generating", nullable=False)

    # 整份 7 天食谱：{"days":[{"day":1,"meals":[{...}]}]}
    days: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 按类别聚合的购物清单：{"蔬菜":[{name,amount}], ...}
    shopping_list: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 健康风险分析结果（体检指标判定 + 营养目标）
    health_analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # ---- Agent 运行痕迹 ----
    risk_level: Mapped[str | None] = mapped_column(String(20), nullable=True)   # low/medium/high
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    # 角色执行轨迹 [{"agent":"analyst","ms":12,"info":"..."}]
    agent_trace: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # 用了几次知识库、引用了哪些知识（可追溯性）
    rag_citations: Mapped[list | None] = mapped_column(JSON, nullable=True)

    model_used: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="meal_plans")


class ChatMessage(Base):
    """对话表：存每一轮问答，用于多轮上下文和前端历史恢复。"""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 会话 id：同一用户可以开多个对话窗口，靠它区分
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    role: Mapped[str] = mapped_column(String(20), nullable=False)   # user / assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # RAG 命中的知识片段（让回答可溯源，前端可以显示"依据：xxx"）
    citations: Mapped[list | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="chat_messages")
