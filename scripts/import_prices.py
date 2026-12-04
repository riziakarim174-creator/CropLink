#!/usr/bin/env python3
"""Load REAL market prices into CropLink (no extra packages needed, Python 3.8+).

1. Put prices in a CSV (one row per date / crop / market). Column names are matched loosely:
     date      : date, তারিখ
     crop      : crop, commodity, item, product, পণ্য
     market    : market, location, district, city, বাজার
     price     : price, retail_price, avg_price, price_bdt_kg, মূল্য   (BDT per KG)
   or give min_price and max_price columns (the average is used).
2. Check the file first (changes nothing):
     python scripts/import_prices.py my_prices.csv --check
3. Push it to a running backend (admin account needed):
     python scripts/import_prices.py my_prices.csv --api https://YOUR-BACKEND.onrender.com --phone 01700000003 --password YOUR_ADMIN_PASSWORD

Rules the backend applies: 31+ daily points per crop+market before it uses a real series instead of the
sample data; it keeps the latest 120 days. Prices must be BDT per kg (DAM lists cabbage per piece, so convert).
"""
import argparse
import csv
import json
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime

MIN_HISTORY = 31
CROPS = {
    "tomato": ["tomato", "টমেটো"],
    "potato": ["potato", "আলু"],
    "onion": ["onion", "পেঁয়াজ", "পেয়াজ"],
    "brinjal": ["brinjal", "eggplant", "aubergine", "begun", "বেগুন"],
    "chili": ["chili", "chilli", "chilly", "মরিচ"],
    "cabbage": ["cabbage", "বাঁধাকপি", "বাধাকপি"],
    "rice": ["rice", "চাল", "ধান"],
}
NOT_THESE = ["sweet potato", "মিষ্টি আলু", "dry chili", "dried chili", "শুকনো মরিচ", "ground", "powder", "গুঁড়া"]
MARKETS = {
    "Dhaka": ["dhaka", "dacca", "ঢাকা"],
    "Chattogram": ["chattogram", "chittagong", "ctg", "চট্টগ্রাম"],
    "Rajshahi": ["rajshahi", "রাজশাহী"],
    "Bogura": ["bogura", "bogra", "বগুড়া"],
    "Khulna": ["khulna", "খুলনা"],
}
SANE = (3.0, 1500.0)  # BDT per kg; outside this the row is rejected as a probable unit/typo error
BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
COLS = {
    "date": ["date", "তারিখ"],
    "crop": ["crop", "commodity", "item", "product", "পণ্য"],
    "market": ["market", "location", "district", "city", "বাজার"],
    "price": ["price", "retail_price", "avg_price", "price_bdt_kg", "মূল্য"],
    "min": ["min_price", "min", "সর্বনিম্ন"],
    "max": ["max_price", "max", "সর্বোচ্চ"],
}


def find_col(headers, names):
    low = {h.strip().lower(): h for h in headers}
    for n in names:
        if n in low:
            return low[n]
    return None


def match(value, table):
    v = (value or "").strip().lower()
    if any(bad in v for bad in NOT_THESE):
        return None
    for key, words in table.items():
        if any(w in v for w in words):
            return key
    return None


def parse_date(raw):
    raw = (raw or "").strip().translate(BN)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:10] if fmt.startswith("%Y-") else raw, fmt).date()
        except ValueError:
            continue
    return None


def parse_price(raw):
    s = re.sub(r"[^\d.]", "", (raw or "").translate(BN))
    try:
        return float(s) if s else None
    except ValueError:
        return None


def load(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rd = csv.DictReader(fh)
        heads = rd.fieldnames or []
        c = {k: find_col(heads, v) for k, v in COLS.items()}
        missing = [k for k in ("date", "crop", "market") if not c[k]] + ([] if c["price"] or (c["min"] and c["max"]) else ["price"])
        if missing:
            sys.exit(f"Missing column(s): {', '.join(missing)}. Found: {', '.join(heads)}")
        raw = defaultdict(lambda: defaultdict(list))
        skipped = defaultdict(int)
        for row in rd:
            crop, mk, d = match(row[c["crop"]], CROPS), match(row[c["market"]], MARKETS), parse_date(row[c["date"]])
            if c["price"]:
                p = parse_price(row[c["price"]])
            else:
                lo, hi = parse_price(row[c["min"]]), parse_price(row[c["max"]])
                p = (lo + hi) / 2 if lo and hi else (lo or hi)
            if not crop:
                skipped["crop not one of the 7 supported (or excluded variety)"] += 1
            elif not mk:
                skipped["market not one of the 5 supported"] += 1
            elif not d:
                skipped["unreadable date"] += 1
            elif d > date.today():
                skipped["date in the future"] += 1
            elif p is None:
                skipped["unreadable price"] += 1
            elif not (SANE[0] <= p <= SANE[1]):
                skipped[f"price outside {SANE[0]:.0f}-{SANE[1]:.0f} BDT/kg (unit mistake?)"] += 1
            else:
                raw[(crop, mk)][d].append(p)
    series = {}
    for key, days in raw.items():
        series[key] = [(d.isoformat(), round(sum(v) / len(v), 2)) for d, v in sorted(days.items())]
    return series, skipped


def report(series, skipped):
    print(f"\n{'crop':9} {'market':11} {'days':>5}  {'first':10}  {'last':10}  {'min':>6} {'max':>6}  status")
    ok = 0
    for (crop, mk), pts in sorted(series.items()):
        prices = [p for _, p in pts]
        jumps = sum(1 for a, b in zip(prices, prices[1:]) if a and abs(b - a) / a > 0.6)
        status = "OK" if len(pts) >= MIN_HISTORY else f"TOO SHORT (needs {MIN_HISTORY}+ days)"
        if jumps:
            status += f"  check {jumps} jump(s) >60%/day"
        ok += len(pts) >= MIN_HISTORY
        print(f"{crop:9} {mk:11} {len(pts):5}  {pts[0][0]}  {pts[-1][0]}  {min(prices):6.1f} {max(prices):6.1f}  {status}")
    print(f"\n{ok} of {len(series)} series are long enough to be used by the backend.")
    for why, n in skipped.items():
        print(f"skipped {n} row(s): {why}")


def call(url, body=None, token=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"{e.code} from {url}: {e.read().decode()[:300]}")
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach {url}: {e.reason}. If it is on Render free, open /health first and retry.")


def push(series, api, phone, password):
    api = api.rstrip("/")
    token = call(f"{api}/auth/login", {"phone": phone, "password": password})["token"]
    for (crop, mk), pts in sorted(series.items()):
        res = call(f"{api}/prices", {"crop": crop, "market": mk, "prices": [{"date": d, "price": p} for d, p in pts[-120:]]}, token)
        print(f"pushed {crop}|{mk}: backend now holds {res['stored_points']} points" + ("  (ignored: too short)" if res["series_ignored"] else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv")
    ap.add_argument("--check", action="store_true", help="only validate and print a report")
    ap.add_argument("--api"), ap.add_argument("--phone"), ap.add_argument("--password")
    a = ap.parse_args()
    s, sk = load(a.csv)
    if not s:
        sys.exit("No usable rows found.")
    report(s, sk)
    if a.check:
        sys.exit(0)
    if not (a.api and a.phone and a.password):
        sys.exit("\nChecked only. Add --api, --phone and --password to push.")
    push(s, a.api, a.phone, a.password)
