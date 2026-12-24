"""
密码哈希 + 身份令牌。

为什么用 bcrypt 而不是 SHA256：
SHA256 是"快"哈希，GPU 一秒能算几十亿次，拿到库文件可以直接暴力撞库。
bcrypt 故意设计得慢（还有个 cost 因子可以调），并且自带随机盐，
同样的密码每次哈希结果都不同，彩虹表直接失效。存密码只用这种"慢哈希"。

为什么自己实现 token 而不用 PyJWT：
本项目只需要"签名 + 过期"这两个能力，标准库 hmac + base64 二十行就能做完，
少一个第三方依赖就少一个版本冲突的坑。生产环境要上 refresh token / 吊销黑名单时再换 JWT。
"""

import base64
import hashlib
import hmac
import json
import time

import bcrypt

from .config import settings


# ---------------- 密码 ----------------

def hash_password(plain: str) -> str:
    """
    明文密码 -> bcrypt 哈希字符串（形如 $2b$12$....）。

    bcrypt.hashpw 需要 bytes，且盐必须自己生成（gensalt）。
    rounds 默认 12，约 250ms 一次，够安全又不至于登录卡顿。
    """
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """
    校验密码。

    注意必须用 bcrypt.checkpw 而不是自己哈希后字符串比较：
    bcrypt 会把盐从 hashed 里解出来重新算，这样才公平。
    异常兜底是因为老数据可能是别的格式，不能让一次脏数据把登录接口打成 500。
    """
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ---------------- 令牌 ----------------

def _b64encode(raw: bytes) -> str:
    """URL 安全的 base64 编码，并去掉尾部 '=' 让它能安全放在 header/URL 里。"""
    return base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")


def _b64decode(s: str) -> bytes:
    """解码时要把 '=' 补回来，否则长度不是 4 的倍数会报错。"""
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def create_token(user_id: int) -> str:
    """
    生成令牌，格式：base64(载荷).签名

    载荷里放 uid 和 exp（过期时间戳）。
    签名 = HMAC-SHA256(载荷, SECRET_KEY)，只有知道密钥的服务端能伪造。
    """
    payload = {
        "uid": user_id,
        "exp": int(time.time()) + settings.TOKEN_EXPIRE_HOURS * 3600,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64encode(
        hmac.new(settings.SECRET_KEY.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).digest()
    )
    return f"{body}.{sig}"


def decode_token(token: str) -> int | None:
    """
    校验令牌并取出 user_id。任何一步不对都返回 None（调用方统一按未登录处理）。

    三步校验缺一不可：
    1. 格式对不对（有没有那个点）
    2. 签名对不对（防篡改 —— 这一步是核心）
    3. 有没有过期
    """
    try:
        body, sig = token.split(".")
        expected = _b64encode(
            hmac.new(settings.SECRET_KEY.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).digest()
        )
        # compare_digest 是恒定时间比较，避免通过响应时间差反推出签名
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_b64decode(body))
        if payload.get("exp", 0) < time.time():
            return None
        return int(payload["uid"])
    except Exception:
        return None
