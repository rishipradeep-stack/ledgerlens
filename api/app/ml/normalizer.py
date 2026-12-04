"""Tier 1 of the categorizer: map a narration to a canonical brand, and a few exact keyword rules.

Banks print the legal or parent company ("BUNDL TECHNOLOGIES" is Swiggy, "ETERNAL LTD" is Zomato), run words
together ("SWIGGYINSTAMART") or cut names short ("APOLLO PHA"). Each alias below matches at the start of a
word, with any or no separator between its words, so "BUNDL TECHNOLOGIES", "BUNDL-TECHNOLOGIES" and
"BUNDLTECHNOLOGIES" all hit, while "CROMA" does not fire inside "MICROMAX". Aliases of 3 letters or fewer
must be a whole word ("OLA" never matches "COLA"). The longest matching alias wins, so "AMAZON PRIME" beats "AMAZON".
"""

import re
from typing import NamedTuple

RULE_CONFIDENCE = 0.99


class Brand(NamedTuple):
    name: str
    category: str


# canonical name -> (category, aliases). Categories are the model's 7; a test checks they stay valid.
BRANDS = {
    # Food & Dining
    "Swiggy": ("Food & Dining", ["SWIGGY", "BUNDL TECHNOLOGIES", "BUNDL TECH", "INSTAMART"]),
    "Zomato": ("Food & Dining", ["ZOMATO", "ETERNAL LTD", "ETERNAL LIMITED"]),
    "Blinkit": ("Food & Dining", ["BLINKIT", "BLINK COMMERCE", "GROFERS"]),
    "Zepto": ("Food & Dining", ["ZEPTO", "KIRANAKART"]),
    "BigBasket": ("Food & Dining", ["BIGBASKET", "SUPERMARKET GROCERY SUPPLIES", "BBNOW"]),
    "Domino's": ("Food & Dining", ["DOMINOS", "JUBILANT FOODWORKS"]),
    "McDonald's": ("Food & Dining", ["MCDONALDS", "HARDCASTLE RESTAURANTS"]),
    "KFC": ("Food & Dining", ["KFC", "KFC INDIA", "DEVYANI INTERNATIONAL"]),
    "Starbucks": ("Food & Dining", ["STARBUCKS"]),
    "DMart": ("Food & Dining", ["DMART", "AVENUE SUPERMARTS"]),
    # Travel & Commute
    "Uber": ("Travel & Commute", ["UBER"]),
    "Ola": ("Travel & Commute", ["OLA", "OLA CABS", "ANI TECHNOLOGIES"]),
    "Rapido": ("Travel & Commute", ["RAPIDO", "ROPPEN TRANSPORTATION"]),
    "IRCTC": ("Travel & Commute", ["IRCTC"]),
    "IndiGo": ("Travel & Commute", ["INDIGO", "GOINDIGO", "INTERGLOBE AVIATION"]),
    "Air India": ("Travel & Commute", ["AIR INDIA"]),
    "MakeMyTrip": ("Travel & Commute", ["MAKEMYTRIP", "MAKE MY TRIP"]),
    "redBus": ("Travel & Commute", ["REDBUS"]),
    "Indian Oil": ("Travel & Commute", ["INDIAN OIL", "IOCL PETROL"]),
    "FASTag": ("Travel & Commute", ["FASTAG"]),
    # Shopping
    "Amazon": ("Shopping", ["AMAZON", "AMAZON PAY", "AMAZON SELLER SERVICES"]),
    "Flipkart": ("Shopping", ["FLIPKART"]),
    "Myntra": ("Shopping", ["MYNTRA"]),
    "Ajio": ("Shopping", ["AJIO"]),
    "Nykaa": ("Shopping", ["NYKAA", "FSN ECOMMERCE"]),
    "Meesho": ("Shopping", ["MEESHO", "FASHNEAR TECHNOLOGIES"]),
    "Croma": ("Shopping", ["CROMA", "INFINITI RETAIL"]),
    "Reliance Digital": ("Shopping", ["RELIANCE DIGITAL"]),
    "Decathlon": ("Shopping", ["DECATHLON"]),
    "IKEA": ("Shopping", ["IKEA"]),
    "Apollo Pharmacy": ("Shopping", ["APOLLO PHA"]),  # "APOLLO PHA" is how fixed-width POS fields cut it
    "MedPlus": ("Shopping", ["MEDPLUS"]),
    "PharmEasy": ("Shopping", ["PHARMEASY", "API HOLDINGS"]),
    "BookMyShow": ("Shopping", ["BOOKMYSHOW", "BIGTREE ENTERTAINMENT"]),
    "PVR INOX": ("Shopping", ["PVR", "PVR CINEMAS", "PVR INOX"]),
    # Bills & Utilities
    "Airtel": ("Bills & Utilities", ["AIRTEL", "BHARTI AIRTEL"]),
    "Jio": ("Bills & Utilities", ["JIO", "RELIANCE JIO", "JIO PREPAID", "JIO RECHARGE", "JIO FIBER"]),
    "Vi": ("Bills & Utilities", ["VODAFONE IDEA", "VI POSTPAID"]),
    "ACT Fibernet": ("Bills & Utilities", ["ACT FIBERNET", "ATRIA CONVERGENCE"]),
    "BESCOM": ("Bills & Utilities", ["BESCOM"]),
    "Tata Power": ("Bills & Utilities", ["TATA POWER"]),
    "Adani Electricity": ("Bills & Utilities", ["ADANI ELECTRICITY"]),
    "BSNL": ("Bills & Utilities", ["BSNL"]),
    "Indane Gas": ("Bills & Utilities", ["INDANE"]),
    "LIC": ("Bills & Utilities", ["LIC OF INDIA", "LIC PREMIUM"]),
    # Subscriptions
    "Netflix": ("Subscriptions", ["NETFLIX"]),
    "Spotify": ("Subscriptions", ["SPOTIFY"]),
    "Amazon Prime": ("Subscriptions", ["AMAZON PRIME", "PRIME VIDEO"]),
    "JioHotstar": ("Subscriptions", ["JIOHOTSTAR", "JIOCINEMA", "HOTSTAR", "NOVI DIGITAL"]),
    "YouTube Premium": ("Subscriptions", ["YOUTUBE PREMIUM", "GOOGLE YOUTUBE"]),
    "Google One": ("Subscriptions", ["GOOGLE ONE"]),
    "Apple": ("Subscriptions", ["APPLE COM", "APPLE SERVICES", "ITUNES"]),
    "Microsoft 365": ("Subscriptions", ["MICROSOFT 365", "MSBILL"]),
    "ChatGPT": ("Subscriptions", ["OPENAI", "CHATGPT"]),
    "cult.fit": ("Subscriptions", ["CULT FIT", "CUREFIT", "CULTPASS"]),
    "ZEE5": ("Subscriptions", ["ZEE5"]),
    "SonyLIV": ("Subscriptions", ["SONYLIV", "SONY LIV"]),
    "LinkedIn Premium": ("Subscriptions", ["LINKEDIN PREMIUM"]),
}

# Exact phrases that settle the category whatever the payee: (direction, pattern, category).
KEYWORDS = [
    ("CREDIT", re.compile(r"\bSAL(ARY)?\b"), "Salary & Income"),
    ("CREDIT", re.compile(r"\bINTEREST\b|\bINT\.PD\b"), "Salary & Income"),
    ("DEBIT", re.compile(r"^(ATW|NWD|EAW)\b|\bATM CASH\b|\bCASH WDL\b"), "Transfers & UPI"),
    ("DEBIT", re.compile(r"\bRENT\b"), "Bills & Utilities"),  # whole word: not RENTAL, not CURRENT
]


def _pattern(alias: str) -> re.Pattern:
    words = re.findall(r"[A-Z0-9]+", alias)
    tail = r"(?![A-Z0-9])" if len(alias) <= 3 else ""
    return re.compile(r"(?<![A-Z0-9])" + r"[^A-Z0-9]*".join(words) + tail)


_ALIASES = sorted(
    ((len(alias.replace(" ", "")), _pattern(alias), Brand(name, category))
     for name, (category, aliases) in BRANDS.items() for alias in aliases),
    key=lambda a: -a[0],
)


def match_brand(narration: str) -> Brand | None:
    """The canonical brand named in a narration, or None. Longest alias first."""
    text = narration.upper()
    return next((brand for _, pattern, brand in _ALIASES if pattern.search(text)), None)


def rule_category(narration: str, txn_type: str) -> str | None:
    """Tier 1: a category only when a keyword or a known brand makes it certain."""
    text = narration.upper()
    for direction, pattern, category in KEYWORDS:
        if direction == txn_type and pattern.search(text):
            return category
    # Brands only decide debits: money in from Amazon is a refund, not shopping, so the model judges those.
    brand = match_brand(text) if txn_type == "DEBIT" else None
    return brand.category if brand else None
