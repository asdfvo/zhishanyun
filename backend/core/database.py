"""
数据库连接管理（SQLAlchemy 2.x）。

三个角色，别混：
1. engine      —— 连接池本体，一个进程只要一个，负责真正跟 MySQL 说话
2. SessionLocal —— 会话工厂，每次请求开一个会话（相当于一次"数据库工作单元"）
3. Base        —— 所有 ORM 模型的父类，模型定义好后它能一次性建表

为什么要 pool_pre_ping：MySQL 默认 8 小时空闲断连，连接池里躺着的连接可能已经死了。
打开 pre_ping 后，取连接前先发一个轻量 ping，死了就自动重连，避免线上偶发 "MySQL server has gone away"。
"""

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

# ---------- 判断用的是什么数据库 ----------
# SQLite 和 MySQL 在参数上有差异（比如 SQLite 不支持 pool_size），
# 所以这里要分开配置，否则切库会报参数错误
IS_SQLITE = settings.DATABASE_URL.startswith("sqlite")

if IS_SQLITE:
    # SQLite 需要 check_same_thread=False，否则 FastAPI 的多线程会报线程安全错误
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False},
        echo=False,
    )
else:
    engine = create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,     # 取连接前先探活，防止拿到已被 MySQL 回收的死连接
        pool_recycle=3600,      # 连接活过 1 小时就重建，比 MySQL 的 wait_timeout 保守
        pool_size=10,           # 常驻连接数
        max_overflow=20,        # 高并发时允许临时超出的连接数
        echo=False,             # True 会打印每条 SQL，调试用；平时关掉免得日志刷屏
    )


# ---------- 会话工厂 ----------
# autocommit=False：事务要手动 commit，避免"以为写成功了其实没提交"
# autoflush=False：查询前不自动 flush，减少意外写库的时机
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,  # commit 后对象不过期，返回给前端时不会因为会话关闭而拿不到字段
    bind=engine,
)


class Base(DeclarativeBase):
    """
    SQLAlchemy 2.x 的声明式基类。

    1.x 时代是 `Base = declarative_base()`，2.x 改成了继承 DeclarativeBase。
    所有模型类继承它之后，Base.metadata 里就登记了全部表结构，
    调用 Base.metadata.create_all() 能一次性建出所有表。
    """
    pass


def get_db():
    """
    FastAPI 依赖注入用的数据库会话生成器。

    为什么用 yield 而不是 return：
    yield 之前是"请求进来时"执行（创建会话），
    yield 之后是"请求结束后"执行（关闭会话）。
    这样每个请求都能拿到一个干净会话，用完一定释放，不会连接泄漏。
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- SQLite 专属优化 ----------
if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _):
        """
        SQLite 默认不启用外键约束！必须手动打开，否则 ondelete=CASCADE 是摆设。
        WAL 模式让读写并发更好（读不阻塞写）。
        """
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


def ensure_database_exists() -> None:
    """
    启动时兜底：MySQL 里如果还没有 ai_nutritionist 这个库，自动建一个。

    为什么要这一步：
    第一次运行的人不会记得先手动执行 sql/init.sql，
    这里用 SQLAlchemy 连到不带库名的地址，执行 CREATE DATABASE IF NOT EXISTS，
    做到"配置好账号密码，直接启动就能用"。
    """
    if IS_SQLITE:
        return  # SQLite 是文件，不需要提前建库

    # 把 URL 里的库名去掉，连到 MySQL 服务器本身
    url = settings.DATABASE_URL
    base_url = url.split("?")[0].rsplit("/", 1)[0] + "?charset=utf8mb4"

    tmp_engine = create_engine(base_url, pool_pre_ping=True)
    try:
        with tmp_engine.connect() as conn:
            conn.execute(text(
                "CREATE DATABASE IF NOT EXISTS ai_nutritionist "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            ))
            conn.commit()
    finally:
        tmp_engine.dispose()
