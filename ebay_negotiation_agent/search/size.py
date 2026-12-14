"""Category-aware size normalization with original seller labels preserved."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass


# Baseline regional conversions adapted from Kōbō Labs' MIT-licensed
# garment-measurements reference (women's and men's tops). They are approximate
# industry baselines, not brand-specific fit guarantees.
_REGIONAL_LABELS = {
    "women": {
        "XS": {"US": ("0", "2"), "EU": ("32",), "UK": ("4",), "AU": ("4",)},
        "S": {"US": ("4",), "EU": ("34", "35", "36"), "UK": ("6", "8"), "AU": ("6", "8")},
        "M": {"US": ("6", "8"), "EU": ("36", "37", "38"), "UK": ("8", "10"), "AU": ("8", "10")},
        "L": {"US": ("10", "12"), "EU": ("40",), "UK": ("12",), "AU": ("12",)},
        "XL": {"US": ("14",), "EU": ("42",), "UK": ("14",), "AU": ("14",)},
        "XXL": {"US": ("16",), "EU": ("44",), "UK": ("16",), "AU": ("16",)},
    },
    "men": {
        "XS": {"US": ("34",), "EU": ("44", "46"), "UK": ("34",), "AU": ("34",)},
        "S": {"US": ("36",), "EU": ("46", "48"), "UK": ("36",), "AU": ("36",)},
        "M": {"US": ("38", "39", "40"), "EU": ("48", "49", "50"), "UK": ("38", "40"), "AU": ("38", "40")},
        "L": {"US": ("40", "41", "42"), "EU": ("50", "51", "52"), "UK": ("40", "42"), "AU": ("40", "42")},
        "XL": {"US": ("42", "43", "44"), "EU": ("52", "53", "54"), "UK": ("42", "44"), "AU": ("42", "44")},
        "XXL": {"US": ("44", "45", "46"), "EU": ("54", "55", "56"), "UK": ("44", "46"), "AU": ("44", "46")},
    },
}
_ALPHA_ALIASES = {
    "XXS": "XXS", "2XS": "XXS", "XX SMALL": "XXS", "EXTRA EXTRA SMALL": "XXS",
    "XS": "XS", "X SMALL": "XS", "EXTRA SMALL": "XS",
    "S": "S", "SM": "S", "SMALL": "S",
    "M": "M", "MD": "M", "MED": "M", "MEDIUM": "M",
    "L": "L", "LG": "L", "LARGE": "L",
    "XL": "XL", "X L": "XL", "X LARGE": "XL", "EXTRA LARGE": "XL",
    "XXL": "XXL", "2XL": "XXL", "XX LARGE": "XXL", "EXTRA EXTRA LARGE": "XXL",
    "XXXL": "XXXL", "3XL": "XXXL", "XXX LARGE": "XXXL",
}
_SYSTEM_ALIASES = {"USA": "US", "U.S.": "US", "EUROPE": "EU", "EUR": "EU", "UK": "UK", "GB": "UK", "AUSTRALIA": "AU"}
_GENDER_ALIASES = {
    "WOMEN": "women", "WOMAN": "women", "WOMENS": "women", "WOMEN'S": "women", "FEMALE": "women",
    "MEN": "men", "MAN": "men", "MENS": "men", "MEN'S": "men", "MALE": "men",
}


@dataclass(frozen=True)
class SizeEquivalent:
    system: str
    value: str


@dataclass(frozen=True)
class SizeNormalization:
    original_value: str
    original_system: str | None
    normalized_value: str | None
    normalized_system: str
    category: str | None
    equivalents: tuple[SizeEquivalent, ...]
    confidence: float
    source: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def normalize_size_label(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value.strip().upper().replace("-", " "))
    if not cleaned:
        return None
    return _ALPHA_ALIASES.get(cleaned, cleaned)


def canonical_alpha_size(value: str | None, system: str | None, gender: str | None) -> str | None:
    """Return an alpha-size grouping only when the reference is unambiguous."""
    normalized = normalize_size_label(value)
    if normalized in {"XXS", "XS", "S", "M", "L", "XL", "XXL", "XXXL"}:
        return normalized
    normalized_system = normalize_system(system)
    normalized_gender = normalize_gender(gender)
    if not normalized or not normalized_system or not normalized_gender:
        return None
    candidates = [
        label
        for label, regional in _REGIONAL_LABELS[normalized_gender].items()
        if normalized in regional.get(normalized_system, ())
    ]
    return candidates[0] if len(candidates) == 1 else None


def normalize_size(
    value: str | None,
    source_system: str | None,
    target_system: str = "US",
    gender: str | None = None,
) -> SizeNormalization | None:
    if not value or not value.strip():
        return None
    original = value.strip()
    original_system = normalize_system(source_system)
    target = normalize_system(target_system) or "US"
    normalized_gender = normalize_gender(gender)
    category = f"adult_{'womens' if normalized_gender == 'women' else 'mens'}" if normalized_gender else None
    canonical = normalize_size_label(original)

    if canonical in {"XXS", "XS", "S", "M", "L", "XL", "XXL", "XXXL"}:
        equivalents = (
            (SizeEquivalent(original_system, canonical),)
            if original_system
            else ()
        )
        return SizeNormalization(
            original, original_system, canonical, original_system or target, category,
            equivalents,
            0.9, "alpha-size-aliases-v1",
        )

    if not normalized_gender or not original_system:
        return SizeNormalization(original, original_system, None, target, category, (), 0.0, "unresolved")
    table = _REGIONAL_LABELS[normalized_gender]
    candidates = [
        label for label, regional in table.items()
        if canonical in regional.get(original_system, ())
    ]
    equivalents = tuple(
        SizeEquivalent(system, "/".join(table[label].get(system, ())))
        for label in candidates
        for system in ("US", "EU", "UK", "AU")
        if table[label].get(system)
    )
    if len(candidates) != 1:
        return SizeNormalization(original, original_system, None, target, category, equivalents, 0.55 if candidates else 0.0, "kobo-garment-measurements-mit-v1")
    normalized = "/".join(table[candidates[0]].get(target, ())) or candidates[0]
    return SizeNormalization(original, original_system, normalized, target, category, equivalents, 0.8, "kobo-garment-measurements-mit-v1")


def normalize_system(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.strip().upper()
    candidate = _SYSTEM_ALIASES.get(candidate, candidate)
    return candidate if candidate in {"US", "EU", "UK", "AU"} else None


def normalize_gender(value: str | None) -> str | None:
    if not value:
        return None
    candidate = re.sub(r"\s+", " ", value.strip().upper())
    return _GENDER_ALIASES.get(candidate)
