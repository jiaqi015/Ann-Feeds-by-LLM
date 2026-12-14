"""Report numeric claims whose evidence is missing from this answer."""
import re

from anzhu.chat import presentation


def extract_numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


def number_checks(ctx, data, evidence=""):
    trusted = ctx["fact_numbers"] | ctx["owner_numbers"] | extract_numbers(presentation.INLINE.sub("", evidence))
    numbers = extract_numbers(presentation.plain(data))
    return {
        "unverified_numbers": sorted(numbers - trusted - {str(i) for i in range(1, 13)}),
        "card_copy_numbers": sorted((numbers & ctx["card_numbers"]) - trusted),
        "number_source": "facts" if numbers and numbers <= trusted else "mixed",
    }
