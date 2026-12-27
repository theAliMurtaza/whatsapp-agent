from __future__ import annotations

from dataclasses import dataclass

CURRENCY_SYMBOLS: dict[str, str] = {
    "GBP": "£",
    "USD": "$",
    "AUD": "A$",
    "EUR": "€",
    "CAD": "C$",
    "CHF": "CHF ",
    "PKR": "PKR ",
}

CURRENCY_DECIMALS: dict[str, int] = {
    "GBP": 2,
    "USD": 2,
    "AUD": 2,
    "EUR": 2,
    "CAD": 2,
    "CHF": 2,
    "PKR": 0,
}


@dataclass(frozen=True)
class RegionPreset:
    code: str
    name: str
    country: str
    currency: str
    timezone: str
    languages: tuple[str, ...]
    postcode_label: str
    tax_label: str
    default_order_limit_minor: int
    sample_delivery_zones: dict[str, int]


REGION_PRESETS: dict[str, RegionPreset] = {
    "UK": RegionPreset(
        code="UK",
        name="United Kingdom",
        country="United Kingdom",
        currency="GBP",
        timezone="Europe/London",
        languages=("en", "de", "fr"),
        postcode_label="Postcode",
        tax_label="VAT-inclusive",
        default_order_limit_minor=50000,  # £500.00
        sample_delivery_zones={
            "London": 500,
            "Manchester": 650,
            "Birmingham": 650,
            "Edinburgh": 750,
            "UK Standard": 600,
        },
    ),
    "USA": RegionPreset(
        code="USA",
        name="United States",
        country="United States",
        currency="USD",
        timezone="America/New_York",
        languages=("en", "es"),
        postcode_label="ZIP Code",
        tax_label="Tax-inclusive",
        default_order_limit_minor=60000,  # $600.00
        sample_delivery_zones={
            "New York": 799,
            "Los Angeles": 899,
            "Chicago": 799,
            "Austin": 799,
            "US Domestic": 899,
        },
    ),
    "AU": RegionPreset(
        code="AU",
        name="Australia",
        country="Australia",
        currency="AUD",
        timezone="Australia/Sydney",
        languages=("en",),
        postcode_label="Postcode",
        tax_label="GST-inclusive",
        default_order_limit_minor=75000,  # A$750.00
        sample_delivery_zones={
            "Sydney": 995,
            "Melbourne": 995,
            "Brisbane": 1195,
            "Perth": 1495,
            "Australia Standard": 1295,
        },
    ),
    "DE": RegionPreset(
        code="DE",
        name="Germany",
        country="Germany",
        currency="EUR",
        timezone="Europe/Berlin",
        languages=("de", "en", "fr"),
        postcode_label="Postleitzahl (PLZ)",
        tax_label="inkl. MwSt. (VAT-inclusive)",
        default_order_limit_minor=50000,  # €500.00
        sample_delivery_zones={
            "Berlin": 490,
            "Munich": 590,
            "Hamburg": 590,
            "Frankfurt": 590,
            "Germany Standard": 590,
            "Austria": 990,
        },
    ),
    "EU": RegionPreset(
        code="EU",
        name="European Union (General)",
        country="European Union",
        currency="EUR",
        timezone="Europe/Paris",
        languages=("en", "fr", "de"),
        postcode_label="Postal Code",
        tax_label="VAT-inclusive",
        default_order_limit_minor=50000,  # €500.00
        sample_delivery_zones={
            "Paris": 590,
            "Amsterdam": 590,
            "Brussels": 650,
            "Madrid": 750,
            "Milan": 750,
            "EU Standard": 990,
        },
    ),
}


def format_money(amount_minor: int, currency: str = "GBP") -> str:
    """Format integer minor units at the display boundary only."""
    code = currency.upper()
    symbol = CURRENCY_SYMBOLS.get(code, f"{code} ")
    decimals = CURRENCY_DECIMALS.get(code, 2)
    negative = amount_minor < 0
    abs_val = abs(amount_minor)
    if decimals == 0:
        formatted = f"{abs_val:,}"
    else:
        divisor = 10**decimals
        major = abs_val // divisor
        minor = abs_val % divisor
        formatted = f"{major:,}.{minor:0{decimals}d}"
    return f"-{symbol}{formatted}" if negative else f"{symbol}{formatted}"


def major_to_minor(amount_major: float | str, currency: str = "GBP") -> int:
    """Convert decimal major currency input (e.g. '35.00') to integer minor units."""
    code = currency.upper()
    decimals = CURRENCY_DECIMALS.get(code, 2)
    val = float(str(amount_major).strip())
    if val < 0:
        raise ValueError("Amount cannot be negative")
    return int(round(val * (10**decimals)))
