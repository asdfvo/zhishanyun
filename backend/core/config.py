"""
应用配置中心（所有环境相关参数的唯一来源）。

为什么单独抽一个 config.py：
数据库地址、LLM 密钥、检索 top_k 这类参数会随环境变化，如果散落在各个模块里，
将来切环境（本地 / 服务器 / 测试）就要满项目改代码。
统一收口到 Settings 之后，业务代码只 import settings，改配置只动 .env 一个文件。

技术选型：pydantic-settings 会自动把环境变量和 .env 文件读进来，
并做类型转换 + 校验（比如 TOP_K 写了 "abc" 会立刻报错，而不是跑到运行时才炸）。
"""

from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

# __file__ 是 backend/core/config.py
#   .parent        -> backend/core
#   .parent.parent -> backend
# 拿到 backend 的绝对路径，后面拼 .env、拼 Milvus Lite 本地数据文件路径都基于它，
# 这样不管从哪个目录启动 uvicorn，路径都是对的（避免相对路径踩坑）
BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """项目全部配置项。字段名 = 环境变量名（大小写不敏感）。"""

    # ---------- 基础信息 ----------
    APP_NAME: str = "智膳云"
    APP_VERSION: str = "2.0.0"
    DEBUG: bool = True

    # ---------- 数据库 ----------
    # 用 SQLAlchemy 的 URL 格式，前缀决定驱动：mysql+pymysql / sqlite
    # 默认连本机 MySQL 8.0；如果想零依赖跑起来，改成 sqlite:///./data/app.db 即可
    DATABASE_URL: str = (
        "mysql+pymysql://root:123456@127.0.0.1:3306/ai_nutritionist?charset=utf8mb4"
    )

    # ---------- LLM 大模型（OpenAI 兼容接口）----------
    # 留空 = 走内置的"规则引擎模拟模式"，没有密钥也能把整条链路跑通看效果
    # 填上（通义千问 / DeepSeek / OpenAI 都行，只要是兼容 /chat/completions 的）就自动切真实模型
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    LLM_MODEL: str = "qwen-plus"
    # 视觉模型：上传体检报告图片时，用这个模型直接看图提取指标
    # 和 LLM_MODEL 可以不同（比如对话用 qwen-plus，看图用 qwen-vl-plus），同一网关即可
    LLM_VISION_MODEL: str = "qwen-vl-plus"
    LLM_TIMEOUT: float = 180.0
    LLM_MAX_TOKENS: int = 8192
    LLM_TEMPERATURE: float = 0.7

    # ---------- Embedding 模型 ----------
    # 只用于把知识库文本转成向量。同样留空则向量检索降级为关键词检索
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    EMBEDDING_MODEL: str = "text-embedding-v3"

    # ---------- 向量库（Milvus）----------
    # 两种连接方式，按环境选一种：
    #   1) Milvus Standalone（Docker / 服务器，推荐）：MILVUS_URI=http://127.0.0.1:19530
    #   2) Milvus Lite（嵌入式本地文件，Linux/macOS 可用）：MILVUS_URI=./data/milvus.db
    # 连不上或没配 EMBEDDING_API_KEY 时自动降级为关键词检索，不会阻塞启动
    MILVUS_URI: str = "http://127.0.0.1:19530"
    MILVUS_TOKEN: str = ""            # 开启鉴权时填 user:password 或 API Token，未开启留空
    MILVUS_COLLECTION_NAME: str = "nutrition_knowledge"
    MILVUS_DIM: int = 1024            # 向量维度，需与 EMBEDDING_MODEL 输出一致（text-embedding-v3 默认 1024）
    MILVUS_TIMEOUT: float = 5.0       # 连接/请求超时（秒），连不上时快速失败降级，避免卡启动

    # ---------- RAG 检索参数 ----------
    CHUNK_SIZE: int = 400          # 每段知识切多长（字符），太大检索不准，太小丢上下文
    CHUNK_OVERLAP: int = 60        # 相邻切块重叠，防止一句话被硬切断导致语义断裂
    TOP_K: int = 6                 # 每次检索返回几条知识；越多上下文越全，但越烧 token
    RAG_SCORE_THRESHOLD: float = 0.15  # 相似度低于这个值的检索结果直接丢弃（降噪）

    # ---------- Agent 工作流 ----------
    MAX_PLAN_RETRIES: int = 2      # 食谱校验不通过时最多重来几次（防止无限循环烧钱）
    MAX_CHAT_HISTORY: int = 10     # 多轮对话带上最近几条历史（太多会超上下文窗口）

    # ---------- 安全 ----------
    SECRET_KEY: str = "change-me-in-production-please"
    TOKEN_EXPIRE_HOURS: int = 72

    # ---------- CORS ----------
    # 前端 Vite 默认 5173，允许它跨域访问后端 API
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
    ]

    # pydantic-settings v2 的写法：指定 .env 文件位置 + 忽略多余变量
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",          # .env 里多写的变量不报错
        case_sensitive=False,
    )

    @property
    def llm_enabled(self) -> bool:
        """
        是否启用真实大模型。

        这个开关是整个项目的"降级中枢"：没有 API Key 时系统依然完整可用
        （走内置营养规则引擎生成食谱），只是文案没大模型那么灵活。
        好处是演示 / 面试 / 断网都不至于系统点一下就报错。
        """
        return bool(self.LLM_API_KEY.strip())

    @property
    def embedding_enabled(self) -> bool:
        """是否有真实 embedding 能力，决定向量检索还是关键词检索。"""
        return bool(self.EMBEDDING_API_KEY.strip())


# 全局单例：其他模块 `from core.config import settings` 直接用
settings = Settings()
