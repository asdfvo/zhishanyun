"""
体检报告解析：把用户上传的图片 / PDF / Word / TXT 变成结构化体检指标。

处理链路（全部在内存里完成，不把原始文件落盘，保护隐私）：
    1. 取文本：PDF 直接抽文字层；扫描件 PDF / 图片用本地 RapidOCR 做中文 OCR；
       Word 读段落和表格；TXT 直接解码。
    2. 规则抽取：按指标别名（空腹血糖 / GLU / FBG ...）在文本里找数值，
       自动跳过"参考范围"后面的区间数字，支持 mg/dL、g/dL 等单位换算。
    3. 大模型兜底（可选）：如果用户在设置里配了 API Key 且规则没抽全，
       让大模型从文本里补抽缺失字段；图片如果 OCR 一个数都没认出来，
       还可以用视觉模型直接看图提取。
    4. 返回的字段名和 tz 体检报告表完全一致，后面直接复用 analyze_health 做分析。

为什么规则抽取是主力、大模型只是兜底：
    规则引擎零成本、毫秒级、结果确定可复现，离线也能用；
    大模型适合处理排版千奇百怪的报告，但需要 Key、有费用、有延迟，所以只在必要时用。
"""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import unicodedata
from pathlib import Path
from typing import Any

from .config import settings
from .llm import LLMError, llm_client

# ============================================================
# 一、支持的字段与别名
# ============================================================

# 每个字段：中文名、单位、合理范围（超出范围视为误识别）、别名正则列表
# 别名里中文直接写；英文缩写加了前后断言，避免 TC 匹配到 STC 这类误伤
FIELD_META: dict[str, dict[str, Any]] = {
    "fasting_glucose": {
        "label": "空腹血糖", "unit": "mmol/L", "min": 1.0, "max": 35.0, "decimals": 2,
        "aliases": [r"空腹(?:静脉)?(?:血浆)?血糖", r"空腹葡萄糖", r"葡萄糖\s*[\(（]空腹[\)）]",
                    r"(?<![A-Za-z])GLU(?![A-Za-z])", r"(?<![A-Za-z])FBG(?![A-Za-z])", r"(?<![A-Za-z])FPG(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 18.0},
    },
    "postprandial_glucose": {
        "label": "餐后2h血糖", "unit": "mmol/L", "min": 1.5, "max": 40.0, "decimals": 2,
        "aliases": [r"餐后\s*2\s*(?:小时|h|H)\s*血糖", r"餐后血糖", r"2\s*h\s*PG", r"(?<![A-Za-z])PBG(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 18.0},
    },
    "total_cholesterol": {
        "label": "总胆固醇", "unit": "mmol/L", "min": 0.8, "max": 20.0, "decimals": 2,
        "aliases": [r"总胆固醇", r"胆固醇总量", r"(?<![A-Za-z])T-?CHO(?![A-Za-z])", r"(?<![A-Za-z])TC(?![A-Za-z])", r"(?<![A-Za-z])CHOL(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 38.67},
    },
    "triglycerides": {
        "label": "甘油三酯", "unit": "mmol/L", "min": 0.1, "max": 30.0, "decimals": 2,
        "aliases": [r"甘油三酯", r"三酰甘油", r"(?<![A-Za-z])TG(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 88.57},
    },
    "hdl_cholesterol": {
        "label": "高密度脂蛋白", "unit": "mmol/L", "min": 0.1, "max": 6.0, "decimals": 2,
        "aliases": [r"高密度脂蛋白(?:胆固醇)?", r"(?<![A-Za-z])HDL-?C?(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 38.67},
    },
    "ldl_cholesterol": {
        "label": "低密度脂蛋白", "unit": "mmol/L", "min": 0.1, "max": 15.0, "decimals": 2,
        "aliases": [r"低密度脂蛋白(?:胆固醇)?", r"(?<![A-Za-z])LDL-?C?(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 38.67},
    },
    "systolic_bp": {
        "label": "收缩压", "unit": "mmHg", "min": 50.0, "max": 260.0, "decimals": 0,
        "aliases": [r"收缩压", r"高压", r"(?<![A-Za-z])SBP(?![A-Za-z])"],
        "conv": {},
    },
    "diastolic_bp": {
        "label": "舒张压", "unit": "mmHg", "min": 30.0, "max": 180.0, "decimals": 0,
        "aliases": [r"舒张压", r"低压", r"(?<![A-Za-z])DBP(?![A-Za-z])"],
        "conv": {},
    },
    "uric_acid": {
        "label": "尿酸", "unit": "μmol/L", "min": 30.0, "max": 1500.0, "decimals": 1,
        "aliases": [r"血尿酸", r"尿酸", r"(?<![A-Za-z])UA(?![A-Za-z])", r"(?<![A-Za-z])URIC(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v * 59.48},
    },
    "creatinine": {
        "label": "肌酐", "unit": "μmol/L", "min": 10.0, "max": 2000.0, "decimals": 1,
        "aliases": [r"血肌酐", r"肌酐(?!清除率)", r"(?<![A-Za-z])CREA(?![A-Za-z])", r"(?<![A-Za-z])SCr(?![A-Za-z])", r"(?<![A-Za-z])Cr(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v * 88.4},
    },
    "bun": {
        "label": "尿素氮", "unit": "mmol/L", "min": 0.5, "max": 60.0, "decimals": 2,
        "aliases": [r"血尿素氮", r"尿素氮", r"尿素\s*[\(（]UREA[\)）]", r"(?<![A-Za-z])BUN(?![A-Za-z])"],
        "conv": {"mg/dL": lambda v: v / 2.8},
    },
    "alt": {
        "label": "谷丙转氨酶", "unit": "U/L", "min": 1.0, "max": 2000.0, "decimals": 1,
        "aliases": [r"谷丙转氨酶", r"丙氨酸氨基转移酶", r"(?<![A-Za-z])ALT(?![A-Za-z])", r"(?<![A-Za-z])GPT(?![A-Za-z])"],
        "conv": {},
    },
    "ast": {
        "label": "谷草转氨酶", "unit": "U/L", "min": 1.0, "max": 2000.0, "decimals": 1,
        "aliases": [r"谷草转氨酶", r"天冬氨酸氨基转移酶", r"(?<![A-Za-z])AST(?![A-Za-z])", r"(?<![A-Za-z])GOT(?![A-Za-z])"],
        "conv": {},
    },
    "hemoglobin": {
        "label": "血红蛋白", "unit": "g/L", "min": 30.0, "max": 250.0, "decimals": 0,
        "aliases": [r"(?<!糖化)血红蛋白", r"(?<![A-Za-z])HGB(?![A-Za-z])", r"(?<![A-Za-z])Hb(?![A-Za-z0-9])"],
        "conv": {"g/dL": lambda v: v * 10.0},
    },
}

# 血压常见写法「135/85 mmHg」，没有收缩压/舒张压字样时靠它兜底
_BP_SLASH_RE = re.compile(
    r"(?:血压|BP)[^0-9]{0,12}(\d{2,3})\s*[/／]\s*(\d{2,3})",
    re.IGNORECASE,
)

# 参考范围关键词：数值出现在这些词后面时属于区间，不能当检测值
_REF_WORDS = ("参考", "范围", "正常值", "正常范围", "区间", "REF")

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_PURE_NUM_LINE_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(?:mmol/L|μmol/L|umol/L|U/L|g/L|mg/dL|mmHg)?\s*$",
    re.IGNORECASE,
)

METHOD_LABELS = {
    "pdf_text": "PDF 文本解析",
    "pdf_ocr": "扫描件 OCR 识别",
    "image_ocr": "图片 OCR 识别",
    "text": "文本文件解析",
    "docx": "Word 文档解析",
    "llm_vision": "大模型视觉识别",
}

SUPPORTED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".txt", ".md", ".csv", ".docx"}


# ============================================================
# 二、文本提取
# ============================================================

_ocr_engine = None
_ocr_lock = threading.Lock()


def _get_ocr():
    """懒加载 RapidOCR：模型加载约 1 秒，第一次用到才初始化，避免拖慢服务启动。"""
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR

            _ocr_engine = RapidOCR()
    return _ocr_engine


def _ocr_pil_image(image) -> str:
    """对 PIL 图片做 OCR，返回按行拼接的文本。"""
    import numpy as np

    arr = np.array(image.convert("RGB"))
    result, _ = _get_ocr()(arr)
    if not result:
        return ""
    # RapidOCR 返回 [(框坐标, 文本, 置信度), ...]，按识别顺序拼成行
    return "\n".join(str(item[1]) for item in result if item and len(item) >= 2)


def _decode_text(content: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="ignore")


def _extract_pdf(content: bytes) -> tuple[str, str]:
    """PDF 优先抽文字层；文字层为空（扫描件）时渲染页面再 OCR。"""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    pages = list(reader.pages)[:5]   # 体检报告看前 5 页足够，避免超大 PDF 卡死
    text = "\n".join((p.extract_text() or "") for p in pages)

    if len(re.sub(r"\s", "", text)) >= 20:
        return text, "pdf_text"

    # 扫描件兜底：pypdfium2 把每页渲染成图片，再走本地 OCR
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(content)
        chunks: list[str] = []
        for i in range(min(3, len(pdf))):
            pil = pdf[i].render(scale=2.2).to_pil()
            t = _ocr_pil_image(pil)
            if t:
                chunks.append(t)
        if chunks:
            return "\n".join(chunks), "pdf_ocr"
    except Exception:
        # 渲染或 OCR 失败不直接报错，返回已抽到的空文本，由上层提示用户
        pass
    return text, "pdf_text"


def _extract_docx(content: bytes) -> str:
    import docx

    doc = docx.Document(io.BytesIO(content))
    parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append("  ".join(cells))
    return "\n".join(parts)


def extract_text(filename: str, content: bytes) -> tuple[str, str]:
    """
    统一入口：返回 (文本, 方法标识)。
    文件类型不支持时抛 ValueError，由路由层转成友好提示。
    """
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf":
        return _extract_pdf(content)
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        from PIL import Image

        image = Image.open(io.BytesIO(content))
        return _ocr_pil_image(image), "image_ocr"
    if ext in {".txt", ".md", ".csv"}:
        return _decode_text(content), "text"
    if ext == ".docx":
        return _extract_docx(content), "docx"
    raise ValueError(f"不支持的文件类型 {ext or '未知'}，请上传 PDF / 图片 / Word / TXT")


# ============================================================
# 三、规则抽取指标
# ============================================================

def _normalize(text: str) -> str:
    """全角转半角（OCR 经常把数字/符号识别成全角），统一换行。"""
    text = unicodedata.normalize("NFKC", text or "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _cut_at_ref(segment: str) -> str:
    """截掉「参考范围」之后的部分，避免把 3.9-6.1 里的 3.9 当检测值。"""
    cut = len(segment)
    for w in _REF_WORDS:
        idx = segment.upper().find(w.upper())
        if idx != -1:
            cut = min(cut, idx)
    return segment[:cut]


def _convert_unit(value: float, segment: str, conv: dict[str, Any]) -> float:
    """根据片段里出现的单位做换算（如血糖 mg/dL → mmol/L）。"""
    lower = segment.lower().replace("／", "/")
    for unit, fn in conv.items():
        if unit.lower() in lower:
            return fn(value)
    return value


def _clean_value(field: str, value: float, segment: str) -> float | int | None:
    meta = FIELD_META[field]
    value = _convert_unit(value, segment, meta.get("conv") or {})
    if not (meta["min"] <= value <= meta["max"]):
        return None
    decimals = meta["decimals"]
    if decimals == 0:
        return int(round(value))
    return round(value, decimals)


def parse_indicators(text: str) -> dict[str, float | int]:
    """从报告文本中抽取体检指标；抽不到的字段不返回。"""
    norm = _normalize(text)
    lines = [ln.strip() for ln in norm.split("\n") if ln.strip()]
    found: dict[str, float | int] = {}

    for field, meta in FIELD_META.items():
        patterns = [re.compile(p, re.IGNORECASE) for p in meta["aliases"]]
        for idx, line in enumerate(lines):
            hit = None
            for pat in patterns:
                m = pat.search(line)
                if m:
                    hit = m
                    break
            if not hit:
                continue

            segment = _cut_at_ref(line[hit.end():])
            num = _NUM_RE.search(segment)

            # 有的 PDF 表格把数值放到下一行，单独一行只有数字和单位
            if not num and idx + 1 < len(lines):
                nxt = lines[idx + 1]
                if not any(w in nxt for w in _REF_WORDS):
                    m2 = _PURE_NUM_LINE_RE.match(nxt)
                    if m2:
                        segment = nxt
                        num = m2

            if not num:
                continue

            cleaned = _clean_value(field, float(num.group(0)), segment)
            if cleaned is not None:
                found[field] = cleaned
                break   # 同一字段只取第一次出现（通常是最新/最靠前的结果）

    # 血压 135/85 这种写法兜底
    if "systolic_bp" not in found or "diastolic_bp" not in found:
        m = _BP_SLASH_RE.search(norm)
        if m:
            sbp = _clean_value("systolic_bp", float(m.group(1)), "")
            dbp = _clean_value("diastolic_bp", float(m.group(2)), "")
            if sbp is not None and "systolic_bp" not in found:
                found["systolic_bp"] = sbp
            if dbp is not None and "diastolic_bp" not in found:
                found["diastolic_bp"] = dbp

    return found


# ============================================================
# 四、大模型兜底抽取（仅在配置了 Key 时启用）
# ============================================================

def _llm_schema_prompt() -> str:
    lines = []
    for k, m in FIELD_META.items():
        lines.append(f'- {k}: {m["label"]}（单位 {m["unit"]}）')
    return "\n".join(lines)


_LLM_PROMPT = (
    "你是一个体检报告指标提取器。请从下面的体检报告内容中提取这些指标：\n"
    + _llm_schema_prompt()
    + "\n\n要求：\n"
    "1. 只输出 JSON 对象，键名严格使用上面的英文 key，值为数字（不要带单位），没出现的指标填 null；\n"
    "2. 血压如果有「135/85」这种写法，分别填到 systolic_bp 和 diastolic_bp；\n"
    "3. 注意区分检测值和参考范围，不要把参考范围填成检测值；\n"
    "4. 如果单位是 mg/dL 或 g/dL，请换算成上面要求的单位（血糖/胆固醇/甘油三酯 ÷ 18 或 38.67 / 88.57，肌酐 ×88.4，尿酸 ×59.48，血红蛋白 ×10）；\n"
    "5. 不要输出任何解释文字，只输出 JSON。\n"
)


def _parse_json_object(raw: str) -> dict[str, Any]:
    raw = (raw or "").strip()
    # 模型偶尔会包 ```json ... ```，先剥掉
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        obj = json.loads(raw[start:end + 1])
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


def merge_llm_values(found: dict[str, Any], llm_vals: dict[str, Any]) -> None:
    """只补规则没抽到的字段，并做同样的合理性校验。"""
    for field, meta in FIELD_META.items():
        if field in found:
            continue
        v = llm_vals.get(field)
        if v is None or isinstance(v, bool):
            continue
        try:
            num = float(str(v).strip().replace(",", ""))
        except (TypeError, ValueError):
            continue
        cleaned = _clean_value(field, num, "")
        if cleaned is not None:
            found[field] = cleaned


async def llm_extract_from_text(text: str) -> dict[str, Any]:
    if not settings.llm_enabled or not text.strip():
        return {}
    messages = [
        {"role": "system", "content": _LLM_PROMPT},
        {"role": "user", "content": text[:6000]},
    ]
    raw = await llm_client.chat(messages, temperature=0.0, max_tokens=800, json_mode=True)
    return _parse_json_object(raw)


async def llm_extract_from_image(content: bytes, mime: str = "image/png") -> dict[str, Any]:
    """视觉模型直接看图提取（本地 OCR 完全失败时才用）。"""
    if not settings.llm_enabled:
        return {}
    b64 = base64.b64encode(content).decode("ascii")
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": _LLM_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        }
    ]
    raw = await llm_client.chat(
        messages,
        temperature=0.0,
        max_tokens=800,
        json_mode=True,
        model=settings.LLM_VISION_MODEL or None,
        timeout=90.0,
    )
    return _parse_json_object(raw)
