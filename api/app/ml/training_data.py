"""Synthetic, realistic Indian bank narrations for training the categorizer. No real personal data.

Each merchant lists the spellings banks actually print for it: brand, legal entity
("BUNDL TECHNOLOGIES" is Swiggy), run-together IDs ("SWIGGYINSTAMART") and UPI VPAs.
Every sample also records its merchant (None for fixed bank formats like ATM or interest),
so evaluation can hold out whole merchants.
"""

import random

CATEGORIES = [
    "Food & Dining", "Travel & Commute", "Shopping", "Bills & Utilities",
    "Transfers & UPI", "Salary & Income", "Subscriptions",
]

# Debit merchants: category -> merchant -> printed spellings
MERCHANTS = {
    "Food & Dining": {
        "swiggy": ["SWIGGY", "BUNDL TECHNOLOGIES", "SWIGGYINSTAMART", "swiggy.stores@axisbank", "SWIGGY INSTAMART"],
        "zomato": ["ZOMATO", "ZOMATO LTD", "ZOMATOPAY", "zomato.order@hdfcbank", "ZOMATOONLINEORDER"],
        "blinkit": ["BLINKIT", "BLINK COMMERCE", "GROFERS INDIA", "blinkit.grofers@hdfcbank"],
        "zepto": ["ZEPTO", "KIRANAKART TECHNOLOGIES", "zeptonow@ybl", "ZEPTOMARKETPLACE"],
        "bigbasket": ["BIGBASKET", "SUPERMARKET GROCERY SUPPLIES", "bigbasket@icici", "BBNOW"],
        "dominos": ["DOMINOS PIZZA", "JUBILANT FOODWORKS", "DOMINOSPIZZAINDIA"],
        "mcdonalds": ["MCDONALDS", "HARDCASTLE RESTAURANTS", "MCDONALDSINDIA"],
        "kfc": ["KFC", "DEVYANI INTERNATIONAL", "KFCINDIA"],
        "starbucks": ["STARBUCKS", "TATA STARBUCKS", "STARBUCKSCOFFEE"],
        "dmart": ["DMART", "AVENUE SUPERMARTS", "DMARTREADY"],
        "chaayos": ["CHAAYOS", "SUNSHINE TEAHOUSE"],
        "haldirams": ["HALDIRAMS", "HALDIRAM SNACKS", "HALDIRAMSRESTAURANT"],
        "a2b": ["ADYAR ANANDA BHAVAN", "A2B VEG RESTAURANT"],
        "udupi": ["UDUPI GRAND CAFE", "SRI UDUPI HOTEL"],
        "thirdwave": ["THIRD WAVE COFFEE", "BLUE TOKAI COFFEE ROASTERS"],
        "bakery": ["IYENGARS BAKERY", "THEOBROMA FOODS"],
        "barbeque": ["BARBEQUE NATION", "BARBEQUENATIONHOSPITALITY"],
        "biryani": ["MEGHANA FOODS", "PARADISE BIRYANI", "BEHROUZ BIRYANI"],
    },
    "Travel & Commute": {
        "uber": ["UBER", "UBER INDIA SYSTEMS", "uber.india@hdfcbank", "UBERRIDES"],
        "ola": ["OLA", "ANI TECHNOLOGIES", "olacabs@ybl", "OLACABS"],
        "rapido": ["RAPIDO", "ROPPEN TRANSPORTATION", "rapidobike@axl"],
        "irctc": ["IRCTC", "IRCTC UTS", "irctc.uts@sbi", "IRCTCWEBTICKET"],
        "metro": ["BMRCL METRO", "DMRC METRO RECHARGE", "MUMBAI METRO ONE"],
        "fastag": ["NETC FASTAG", "FASTAG RECHARGE", "IDFCFASTAG"],
        "indigo": ["INDIGO", "INTERGLOBE AVIATION", "GOINDIGOAIRLINES"],
        "airindia": ["AIR INDIA", "AIRINDIAEXPRESS"],
        "makemytrip": ["MAKEMYTRIP", "MAKE MY TRIP INDIA", "MMT FLIGHTS"],
        "redbus": ["REDBUS", "REDBUS IN", "redbus@icici"],
        "iocl": ["INDIAN OIL", "IOCL PETROL PUMP", "iocl.pump@sbi"],
        "hpcl": ["HP PETROL PUMP", "HPCL FUEL STATION"],
        "bpcl": ["BHARAT PETROLEUM", "BPCL SPEED FUELS"],
        "shell": ["SHELL INDIA", "SHELL FUEL STN"],
        "nammayatri": ["NAMMA YATRI", "NAMMAYATRI", "MOVING TECH"],
        "parking": ["PARKING CHARGES", "PARK PLUS"],
        "ksrtc": ["KSRTC BUS", "KSRTC ONLINE RESERVATION"],
    },
    "Shopping": {
        "amazon": ["AMAZON", "AMAZON PAY", "AMAZON PAY INDIA", "AMAZONPAY", "amazonpay@apl", "AMAZON SELLER SERVICES"],
        "flipkart": ["FLIPKART", "FLIPKART INTERNET", "FLIPKARTPAYMENTS", "flipkart@axisbank"],
        "myntra": ["MYNTRA", "MYNTRA DESIGNS", "myntra@icici"],
        "ajio": ["AJIO", "RELIANCE RETAIL AJIO", "AJIOLIFE"],
        "nykaa": ["NYKAA", "FSN ECOMMERCE VENTURES", "NYKAAFASHION"],
        "meesho": ["MEESHO", "FASHNEAR TECHNOLOGIES"],
        "croma": ["CROMA", "INFINITI RETAIL", "CROMARETAIL"],
        "reliancedigital": ["RELIANCE DIGITAL", "RELIANCEDIGITALRETAIL"],
        "decathlon": ["DECATHLON", "DECATHLON SPORTS INDIA"],
        "ikea": ["IKEA", "IKEA INDIA"],
        "apollo": ["APOLLO PHARMACY", "APOLLOPHARMACY", "apollopharmacy@ybl"],
        "medplus": ["MEDPLUS", "MEDPLUS HEALTH SERVICES"],
        "pharmeasy": ["PHARMEASY", "API HOLDINGS"],
        "bookmyshow": ["BOOKMYSHOW", "BIGTREE ENTERTAINMENT"],
        "pvr": ["PVR INOX", "PVRCINEMAS", "pvrinox@icici"],
        "westside": ["WESTSIDE", "TRENT LTD"],
        "lifestyle": ["LIFESTYLE STORES", "LIFESTYLEINTERNATIONAL"],
        "mobiles": ["SANGEETHA MOBILES", "POORVIKA MOBILES"],
        "electronics": ["VIJAY SALES ELECTRONICS", "SAMSUNG ELECTRONICS STORE", "BAJAJ ELECTRONICS"],
    },
    "Bills & Utilities": {
        "bescom": ["BESCOM", "BESCOM ELECTRICITY", "bescom@billdesk"],
        "tatapower": ["TATA POWER", "TATAPOWER DDL"],
        "adani": ["ADANI ELECTRICITY", "ADANIELECTRICITYMUMBAI"],
        "msedcl": ["MSEDCL", "MAHAVITARAN"],
        "airtel": ["AIRTEL", "BHARTI AIRTEL", "airtel.payments@airtel", "AIRTELPREPAID"],
        "jio": ["JIO", "RELIANCE JIO", "JIOPREPAID", "jiorecharge@sbi"],
        "vi": ["VODAFONE IDEA", "VI POSTPAID"],
        "act": ["ACT FIBERNET", "ATRIA CONVERGENCE"],
        "bsnl": ["BSNL", "BSNL LANDLINE"],
        "mgl": ["MAHANAGAR GAS", "MGL BILL"],
        "indane": ["INDANE GAS", "IOCL INDANE LPG"],
        "lic": ["LIC OF INDIA", "LICPREMIUM"],
        "hdfcergo": ["HDFC ERGO", "HDFCERGOGENERAL"],
        "water": ["BWSSB WATER BILL", "WATER SUPPLY BOARD"],
        "society": ["SOCIETY MAINTENANCE", "MYGATE", "NOBROKERHOOD"],
        "rentapps": ["NOBROKER RENT", "CRED RENTPAY", "HOUSING RENT PAY"],
        "loan": ["HOME LOAN EMI", "BAJAJ FINANCE EMI"],
    },
    "Subscriptions": {
        "netflix": ["NETFLIX", "NETFLIX.COM", "NETFLIXENTERTAINMENT"],
        "spotify": ["SPOTIFY", "SPOTIFY INDIA", "SPOTIFYPREMIUM"],
        "prime": ["AMAZON PRIME", "PRIMEVIDEO", "AMAZONPRIMEMEMBERSHIP"],
        "hotstar": ["DISNEY HOTSTAR", "NOVI DIGITAL", "HOTSTARSUBSCRIPTION"],
        "youtube": ["YOUTUBE PREMIUM", "GOOGLE YOUTUBE", "YOUTUBEPREMIUM"],
        "apple": ["APPLE.COM BILL", "APPLE SERVICES", "ITUNES"],
        "microsoft": ["MICROSOFT 365", "MSBILL.INFO"],
        "openai": ["OPENAI CHATGPT", "CHATGPT SUBSCRIPTION"],
        "notion": ["NOTION LABS", "NOTION.SO"],
        "linkedin": ["LINKEDIN PREMIUM", "LINKEDINPREMIUM"],
        "cult": ["CULT FIT", "CUREFIT HEALTHCARE", "CULTPASS"],
        "zee5": ["ZEE5", "ZEE5 SUBSCRIPTION"],
        "sonyliv": ["SONYLIV", "SONY LIV PREMIUM"],
        "jiocinema": ["JIOCINEMA PREMIUM", "JIOHOTSTAR"],
        "google": ["GOOGLE ONE", "GOOGLE PLAY SUBSCRIPTION"],
    },
}
EMPLOYERS = ["ACME TECH PVT LTD", "INFOSYS LIMITED", "TATA CONSULTANCY SERVICES", "WIPRO LIMITED", "HCL TECHNOLOGIES",
             "ZOHO CORPORATION", "FRESHWORKS TECHNOLOGIES", "FLIPKART INTERNET", "ACCENTURE SOLUTIONS", "COGNIZANT TECHNOLOGY"]
FIRST = ["RAHUL", "PRIYA", "ARJUN", "NEHA", "VIKRAM", "ANANYA", "KARTHIK", "DIVYA", "ROHAN", "SNEHA", "ADITYA",
         "MEERA", "SURESH", "LAKSHMI", "IMRAN", "FATIMA", "JOSEPH", "GURPREET", "AMIT", "POOJA"]
LAST = ["SHARMA", "MEHTA", "REDDY", "NAIR", "IYER", "KUMAR", "SINGH", "PATEL", "KHAN", "DAS", "GUPTA", "RAO", "MENON", "JOSHI"]

HANDLES = ["OKICICI", "OKSBI", "OKAXIS", "OKHDFCBANK", "YBL", "PAYTM", "IBL", "AXL"]
VPA_BANKS = ["okicici", "oksbi", "okaxis", "ybl", "paytm", "ibl", "axl", "upi"]
IFSCS = ["UTIB0000100", "HDFC0000240", "ICIC0000011", "SBIN0001234", "KKBK0000958"]
CITIES = ["BANGALORE", "MUMBAI", "NEW DELHI", "CHENNAI", "HYDERABAD", "PUNE", "KOLKATA", "GURGAON"]
CARD = "4312XXXXXXXX1234"
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def _ref(rng):
    return rng.randrange(10**8, 10**12)


def _vpa(rng, spelling):
    return spelling if "@" in spelling else f"{spelling.lower().replace(' ', '')[:14]}@{rng.choice(VPA_BANKS)}"


def _upi(rng, spelling):
    name = spelling.split("@")[0].upper() if "@" in spelling else spelling
    style = rng.choice(["slash", "dash", "sbi"])
    if style == "slash":
        return f"UPI/{_ref(rng)}/{name}/{rng.choice(HANDLES)}"
    if style == "dash":  # banks often truncate the payee name
        return f"UPI-{name[:rng.randrange(8, 16)]}-{_vpa(rng, spelling)}-{rng.choice(IFSCS)}-{_ref(rng)}-PAYMENT"
    return f"TO TRANSFER-UPI/DR/{_ref(rng)}/{name[:20]}/{rng.choice(IFSCS)[:4]}/{_vpa(rng, spelling)}/Payment"


def _merchant_narration(rng, category, spelling):
    name = spelling.split("@")[0].upper() if "@" in spelling else spelling
    if category == "Subscriptions":
        style = rng.choice(["ach", "ecom", "autopay", "pos"])
        if style == "ach":
            return f"{rng.choice(['ACH-DR', 'NACH DR', 'ECS'])}-{name}-{_ref(rng)}"
        if style == "ecom":
            return f"ECOM {CARD} {name} {rng.choice(['MUMBAI', 'SINGAPORE', 'DUBLIN', 'CA'])}"
        if style == "autopay":
            return f"UPI AUTOPAY/{_ref(rng)}/{name}/{rng.choice(HANDLES)}"
        return f"POS {CARD} {name}"
    if category == "Bills & Utilities":
        style = rng.choice(["bbps", "upi", "ach", "billdesk", "pos"])
        if style == "pos":
            return f"POS {CARD} {name}"
        if style == "bbps":
            return f"BBPS/{name}/{_ref(rng)}/{rng.choice(['BILL PAYMENT', 'RECHARGE', ''])}".rstrip("/")
        if style == "ach":
            return f"ACH-DR-{name}-{_ref(rng)}"
        if style == "billdesk":
            return f"BILLDESK*{name.replace(' ', '')} {rng.choice(CITIES)}"
        return _upi(rng, spelling)
    style = rng.choices(["upi", "pos", "ecom"], weights=[6, 3, 1])[0]
    if style == "pos":
        return f"POS {CARD} {name} {rng.choice(CITIES)}"
    if style == "ecom":
        return f"ECOM {CARD} {name}"
    return _upi(rng, spelling)


def _person(rng):
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def _transfer(rng):
    """Returns (merchant, txn_type, narration). merchant is None for fixed bank formats (ATM, self transfer)."""
    kind = rng.choices(["upi_out", "upi_in", "imps", "neft_self", "atm"], weights=[5, 3, 2, 1, 2])[0]
    if kind == "atm":
        text = rng.choice([
            f"ATW-{CARD}-S1AW{rng.randrange(1000, 9999)}-{rng.choice(CITIES)}",
            f"NWD-{CARD}-{rng.choice(['SBI', 'HDFC', 'AXIS'])}{rng.randrange(1000, 9999)}-{rng.choice(CITIES)}",
            f"EAW-{CARD}-ATM CASH WDL {rng.choice(CITIES)}",
        ])
        return None, "DEBIT", text
    if kind == "neft_self":
        return None, rng.choice(["DEBIT", "CREDIT"]), f"NEFT-{rng.choice(IFSCS)}-SELF TRANSFER-{_ref(rng)}"
    person = _person(rng)
    if kind == "imps":
        return person, "DEBIT", f"IMPS-{_ref(rng)}-{person}-{rng.choice(IFSCS)[:4]}-XXXXXXX{rng.randrange(1000, 9999)}-{rng.choice(['', 'SPLIT', 'LOAN RETURN', 'GIFT'])}".rstrip("-")
    vpa = f"{person.split()[0].lower()}{rng.randrange(10, 99)}@{rng.choice(VPA_BANKS)}"
    if kind == "upi_in":
        return person, "CREDIT", rng.choice([f"UPI/{_ref(rng)}/{person}/{rng.choice(HANDLES)}", f"BY TRANSFER-UPI/CR/{_ref(rng)}/{person}/{vpa}/Payment"])
    return person, "DEBIT", rng.choice([f"UPI/{_ref(rng)}/{person}/{rng.choice(HANDLES)}", f"UPI-{person[:12]}-{vpa}-{rng.choice(IFSCS)}-{_ref(rng)}-PAYMENT"])


def _income(rng):
    kind = rng.choices(["salary", "interest", "dividend", "cashback", "freelance"], weights=[5, 2, 2, 1, 2])[0]
    mon = f"{rng.choice(MONTHS)}{rng.choice([2025, 2026])}"
    if kind == "salary":
        emp = rng.choice(EMPLOYERS)
        return emp, rng.choice([f"NEFT-CR-{rng.choice(IFSCS)}-{emp}-SALARY {mon}", f"SAL CREDIT {emp} {mon}", f"NEFT CR {emp} SAL FOR {mon}"])
    if kind == "interest":
        return None, rng.choice(["CREDIT INTEREST", "INT.PD:01-01-2026 TO 31-03-2026", "SB INTEREST CREDITED", "FD INTEREST CREDIT"])
    if kind == "dividend":
        co = rng.choice(["ITC LTD", "INFOSYS LTD", "HDFC BANK LTD", "COAL INDIA", "TCS LTD"])
        return co, f"ACH-CR-{co} DIVIDEND-{_ref(rng)}"
    if kind == "cashback":
        return None, rng.choice(["CASHBACK CREDIT", "UPI CASHBACK REWARD", "CREDIT CARD CASHBACK"])
    src = rng.choice(["UPWORK GLOBAL", "PAYPAL INWARD REMITTANCE", "FIVERR INTL", "STRIPE PAYMENTS INDIA"])
    return src, f"INWARD REMITTANCE {src} {_ref(rng)}"


def generate(per_category: int = 110, seed: int = 42) -> list[dict]:
    """Balanced dataset: per_category samples of each of the 7 categories (770 by default)."""
    rng = random.Random(seed)
    rows = []
    for category in CATEGORIES:
        for _ in range(per_category):
            if category == "Transfers & UPI":
                merchant, txn_type, text = _transfer(rng)
            elif category == "Salary & Income":
                (merchant, text), txn_type = _income(rng), "CREDIT"
            elif category == "Bills & Utilities" and rng.random() < 0.12:  # rent paid straight to a landlord
                merchant, txn_type = _person(rng), "DEBIT"
                text = f"IMPS-{_ref(rng)}-{merchant}-{rng.choice(IFSCS)[:4]}-XXXXXXX{rng.randrange(1000, 9999)}-RENT {rng.choice(MONTHS)}{rng.choice([2025, 2026])}"
            else:
                merchant = rng.choice(list(MERCHANTS[category]))
                text, txn_type = _merchant_narration(rng, category, rng.choice(MERCHANTS[category][merchant])), "DEBIT"
            rows.append({"raw_narration": text, "txn_type": txn_type, "category": category, "merchant": merchant})
    return rows
