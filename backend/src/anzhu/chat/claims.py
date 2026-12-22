"""Report numeric claims whose evidence is missing from this answer."""
from decimal import Decimal
import re

from anzhu.chat import presentation

LIST_PREFIX = re.compile(r"(?:^\s*|(?:(?<=[；。！？\n])\s*))(?:\d{1,2}[.、)）]|[①②③④⑤⑥⑦⑧⑨⑩])\s*", re.MULTILINE)
NUM_RE = re.compile(r"\d+(?:\.\d+)?")
QUANTITY_RE = re.compile(
    r"(?<![.\d])(\d+(?:\.\d+)?)\s*"
    r"(万平方米|平方米|平米|㎡|厘米|cm|毫米|mm|千米|公里|km|米|万元|万|元|%|折|分钟|小时|个月|天|日|号|月|年|点|时|组|套|户)"
)
ISO_DATE_RE = re.compile(r"(?:(\d{4})-)?(?<!\d)(\d{1,2})-(\d{1,2})(?!\d)")
ISO_TIME_RE = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
UNIT_ALIAS = {
    "平方米": "㎡", "平米": "㎡", "㎡": "㎡", "万平方米": "万㎡",
    "厘米": "cm", "cm": "cm", "毫米": "mm", "mm": "mm", "千米": "km", "公里": "km", "km": "km", "米": "m",
    "万元": "万", "万": "万", "元": "元", "%": "%", "折": "折",
    "分钟": "分", "小时": "时", "点": "时", "时": "时",
    "个月": "月", "号": "日", "日": "日", "天": "天", "月": "月", "年": "年",
    "组": "组", "套": "套", "户": "户",
}


def _norm_num(raw: str) -> str:
    value = Decimal(raw).normalize()
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def strip_list_markers(text: str) -> str:
    return LIST_PREFIX.sub("", text or "")


def extract_numbers(text: str) -> set[str]:
    return set(NUM_RE.findall(text or ""))


def extract_quantities(text: str, *, expand_iso: bool = False, expand_conversions: bool = False) -> set[str]:
    source = text or ""
    found: set[str] = set()
    for raw_num, raw_unit in QUANTITY_RE.findall(source):
        unit = UNIT_ALIAS[raw_unit]
        num = Decimal(raw_num)
        found.add(f"{_norm_num(raw_num)}{unit}")
        if expand_conversions:
            if unit == "cm":
                found.add(f"{_norm_num(str(num / Decimal(100)))}m")
            elif unit == "m":
                found.add(f"{_norm_num(str(num * Decimal(100)))}cm")
            elif unit == "元":
                found.add(f"{_norm_num(str(num / Decimal(10000)))}万")
            elif unit == "万":
                found.add(f"{_norm_num(str(num * Decimal(10000)))}元")
    if expand_iso:
        for year, month, day in ISO_DATE_RE.findall(source):
            if year:
                found.add(f"{int(year)}年")
            if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
                found.add(f"{int(month)}月")
                found.add(f"{int(day)}日")
        for hour, minute in ISO_TIME_RE.findall(source):
            if 0 <= int(hour) <= 24 and 0 <= int(minute) <= 59:
                found.add(f"{int(hour)}时")
                found.add(f"{int(minute)}分")
    return found


def number_checks(ctx, data, evidence=""):
    clean_evidence = presentation.INLINE.sub("", evidence)
    trusted = ctx["fact_numbers"] | ctx["owner_numbers"] | extract_numbers(clean_evidence)
    trusted_quantities = (
        ctx.get("fact_quantities", set())
        | ctx.get("owner_quantities", set())
        | extract_quantities(clean_evidence, expand_iso=True, expand_conversions=True)
    )
    body = strip_list_markers(presentation.plain(data))
    numbers = extract_numbers(body)
    quantities = extract_quantities(body)
    has_quantity_baseline = bool(
        "fact_quantities" in ctx or "owner_quantities" in ctx or clean_evidence
    )
    unverified_quantities = sorted(quantities - trusted_quantities) if has_quantity_baseline else []
    unverified_numbers = sorted(numbers - trusted)
    return {
        "unverified_numbers": unverified_numbers,
        "unverified_quantities": unverified_quantities,
        "card_copy_numbers": sorted((numbers & ctx["card_numbers"]) - trusted),
        "number_source": (
            "facts" if numbers and not unverified_numbers and not unverified_quantities else "mixed"
        ),
    }
