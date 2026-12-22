"""Countries, regions and default time zones used by the eligibility rules."""

from __future__ import annotations

# ISO 3166-1 alpha-2 code -> (display name, aliases, default IANA time zone)
_COUNTRIES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "AT": ("Austria", ("austria",), "Europe/Vienna"),
    "BE": ("Belgium", ("belgium",), "Europe/Brussels"),
    "BG": ("Bulgaria", ("bulgaria",), "Europe/Sofia"),
    "HR": ("Croatia", ("croatia",), "Europe/Zagreb"),
    "CY": ("Cyprus", ("cyprus",), "Asia/Nicosia"),
    "CZ": ("Czechia", ("czechia", "czech republic"), "Europe/Prague"),
    "DK": ("Denmark", ("denmark",), "Europe/Copenhagen"),
    "EE": ("Estonia", ("estonia",), "Europe/Tallinn"),
    "FI": ("Finland", ("finland",), "Europe/Helsinki"),
    "FR": ("France", ("france",), "Europe/Paris"),
    "DE": ("Germany", ("germany",), "Europe/Berlin"),
    "GR": ("Greece", ("greece",), "Europe/Athens"),
    "HU": ("Hungary", ("hungary",), "Europe/Budapest"),
    "IE": ("Ireland", ("ireland",), "Europe/Dublin"),
    "IT": ("Italy", ("italy",), "Europe/Rome"),
    "LV": ("Latvia", ("latvia",), "Europe/Riga"),
    "LT": ("Lithuania", ("lithuania",), "Europe/Vilnius"),
    "LU": ("Luxembourg", ("luxembourg",), "Europe/Luxembourg"),
    "MT": ("Malta", ("malta",), "Europe/Malta"),
    "NL": ("the Netherlands", ("netherlands", "the netherlands", "holland"), "Europe/Amsterdam"),
    "PL": ("Poland", ("poland",), "Europe/Warsaw"),
    "PT": ("Portugal", ("portugal",), "Europe/Lisbon"),
    "RO": ("Romania", ("romania",), "Europe/Bucharest"),
    "SK": ("Slovakia", ("slovakia",), "Europe/Bratislava"),
    "SI": ("Slovenia", ("slovenia",), "Europe/Ljubljana"),
    "ES": ("Spain", ("spain",), "Europe/Madrid"),
    "SE": ("Sweden", ("sweden",), "Europe/Stockholm"),
    "GB": (
        "the United Kingdom",
        ("united kingdom", "uk", "great britain", "england"),
        "Europe/London",
    ),
    "CH": ("Switzerland", ("switzerland",), "Europe/Zurich"),
    "NO": ("Norway", ("norway",), "Europe/Oslo"),
    "IS": ("Iceland", ("iceland",), "Atlantic/Reykjavik"),
    "UA": ("Ukraine", ("ukraine",), "Europe/Kyiv"),
    "MD": ("Moldova", ("moldova",), "Europe/Chisinau"),
    "RS": ("Serbia", ("serbia",), "Europe/Belgrade"),
    "BA": ("Bosnia and Herzegovina", ("bosnia and herzegovina", "bosnia"), "Europe/Sarajevo"),
    "ME": ("Montenegro", ("montenegro",), "Europe/Podgorica"),
    "MK": ("North Macedonia", ("north macedonia", "macedonia"), "Europe/Skopje"),
    "AL": ("Albania", ("albania",), "Europe/Tirane"),
    "TR": ("Turkey", ("turkey", "türkiye", "turkiye"), "Europe/Istanbul"),
    "GE": ("Georgia", ("georgia",), "Asia/Tbilisi"),
    "AM": ("Armenia", ("armenia",), "Asia/Yerevan"),
    "IL": ("Israel", ("israel",), "Asia/Jerusalem"),
    "AE": ("the United Arab Emirates", ("united arab emirates", "uae"), "Asia/Dubai"),
    "EG": ("Egypt", ("egypt",), "Africa/Cairo"),
    "ZA": ("South Africa", ("south africa",), "Africa/Johannesburg"),
    "NG": ("Nigeria", ("nigeria",), "Africa/Lagos"),
    "KE": ("Kenya", ("kenya",), "Africa/Nairobi"),
    "MA": ("Morocco", ("morocco",), "Africa/Casablanca"),
    "US": (
        "the United States",
        ("united states", "usa", "us", "u.s.", "america"),
        "America/New_York",
    ),
    "CA": ("Canada", ("canada",), "America/Toronto"),
    "MX": ("Mexico", ("mexico",), "America/Mexico_City"),
    "BR": ("Brazil", ("brazil",), "America/Sao_Paulo"),
    "AR": ("Argentina", ("argentina",), "America/Argentina/Buenos_Aires"),
    "IN": ("India", ("india",), "Asia/Kolkata"),
    "AU": ("Australia", ("australia",), "Australia/Sydney"),
    "NZ": ("New Zealand", ("new zealand",), "Pacific/Auckland"),
    "SG": ("Singapore", ("singapore",), "Asia/Singapore"),
    "JP": ("Japan", ("japan",), "Asia/Tokyo"),
    "KR": ("South Korea", ("south korea", "korea", "republic of korea"), "Asia/Seoul"),
    "SA": ("Saudi Arabia", ("saudi arabia", "ksa"), "Asia/Riyadh"),
}

COUNTRY_NAMES: dict[str, str] = {code: v[0] for code, v in _COUNTRIES.items()}
COUNTRY_ALIASES: dict[str, str] = {alias: code for code, v in _COUNTRIES.items() for alias in v[1]}
DEFAULT_TIMEZONES: dict[str, str] = {code: v[2] for code, v in _COUNTRIES.items()}

# Abbreviations that are also ordinary words count only when written in capitals.
CASE_SENSITIVE_ALIASES = {"us", "usa", "uk", "uae", "ksa"}

EU = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
    }
)
EUROPE = EU | frozenset({"GB", "CH", "NO", "IS", "UA", "MD", "RS", "BA", "ME", "MK", "AL", "TR"})
CEE = frozenset(
    {
        "PL",
        "CZ",
        "SK",
        "HU",
        "RO",
        "BG",
        "HR",
        "SI",
        "EE",
        "LV",
        "LT",
        "UA",
        "MD",
        "RS",
        "BA",
        "ME",
        "MK",
        "AL",
    }
)
EMEA = EUROPE | frozenset({"GE", "AM", "IL", "AE", "EG", "ZA", "NG", "KE", "MA", "CY"})
NORTH_AMERICA = frozenset({"US", "CA", "MX"})
ALL_COUNTRIES = frozenset(_COUNTRIES)

# Region phrase -> member countries. "worldwide" means every country.
REGION_ALIASES: dict[str, frozenset[str]] = {
    "european union": EU,
    "eu": EU,
    "eea": EU | frozenset({"NO", "IS"}),
    "europe": EUROPE,
    "european": EUROPE,
    "cee": CEE,
    "central and eastern europe": CEE,
    "eastern europe": CEE,
    "emea": EMEA,
    "north america": NORTH_AMERICA,
    "worldwide": ALL_COUNTRIES,
    "anywhere": ALL_COUNTRIES,
    "globally": ALL_COUNTRIES,
    "any country": ALL_COUNTRIES,
}
CASE_SENSITIVE_REGIONS = {"eu", "eea", "cee", "emea"}


def place_codes(phrase: str) -> frozenset[str] | None:
    """Countries named by a country or region phrase, or None if it is not a place."""
    key = phrase.strip().lower()
    if key in CASE_SENSITIVE_ALIASES | CASE_SENSITIVE_REGIONS and not phrase.strip().isupper():
        return None
    if key in COUNTRY_ALIASES:
        return frozenset({COUNTRY_ALIASES[key]})
    return REGION_ALIASES.get(key)


def country_name(code: str) -> str:
    return COUNTRY_NAMES.get(code, code)


def default_timezone(code: str) -> str:
    return DEFAULT_TIMEZONES.get(code, "UTC")
