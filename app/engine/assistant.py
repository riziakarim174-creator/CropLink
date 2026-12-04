"""CropLink AI Assistant: Google Gemini integration with robust conversational & domain fallback."""
import json
import logging
import re
import time
import urllib.error
import urllib.request

from ..config import settings
from ..i18n import crop_name, t

logger = logging.getLogger(__name__)

CROP_WORDS = {
    "tomato": ["টমেটো", "tomato", "tomatoes", "tometo"],
    "potato": ["আলু", "potato", "potatoes", "alu"],
    "onion": ["পেঁয়াজ", "পেয়াজ", "onion", "onions", "peyaj", "piyaj"],
    "brinjal": ["বেগুন", "brinjal", "brinjals", "eggplant", "eggplants", "begun"],
    "chili": ["মরিচ", "chili", "chilli", "chilies", "chillies", "chilis", "morich"],
    "cabbage": ["বাঁধাকপি", "বাধাকপি", "cabbage", "cabbages", "badhakopi"],
    "rice": ["ধান", "চাল", "rice", "dhan", "chal"],
}
SELL = ["বিক্রি", "বেচ", "bikri", "sell", "wait", "অপেক্ষা", "opekkha", "কখন", "kokhon"]
PRICE = ["দাম", "দর", "dam", "dor", "price", "ভবিষ্যৎ"]
LOSS = ["পচে", "নষ্ট", "পচন", "loss", "spoil", "spoilage", "spoiled", "rot", "rotting", "pochon"]
NEG = ["অফার", "offer", "giving", "pay", "bargain", "দিচ্ছে", "দিতে চাইছে", "চাইছে", "কষাকষি", "negotiat", "counter", "দর কম", "dam kom"]
GREETING = ["কেমন", "hello", "hi", "সালাম", "assalamu", "valo", "bhalo", "নমস্কার", "nomoshkar"]
MARKET_WORDS = {
    "Dhaka": ["ঢাকা", "ঢাকায়", "dhaka", "dacca"],
    "Chattogram": ["চট্টগ্রাম", "চট্টগ্রামে", "chattogram", "chittagong", "ctg"],
    "Rajshahi": ["রাজশাহী", "রাজশাহীতে", "rajshahi"],
    "Bogura": ["বগুড়া", "বগুড়ায়", "bogura", "bogra"],
    "Khulna": ["খুলনা", "খুলনায়", "khulna"],
}
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _matches_word(w: str, text: str) -> bool:
    if re.search(r"[a-zA-Z]", w):
        return bool(re.search(rf"\b{re.escape(w)}\b", text))
    return w in text


def _matches_any(words: list, text: str) -> bool:
    return any(_matches_word(w, text) for w in words)


def parse_market(text):
    """Market named in the text (English or Bangla), or None."""
    t_clean = (text or "").lower()
    return next((m for m, ws in MARKET_WORDS.items() if _matches_any(ws, t_clean)), None)


def bare_number(text):
    """A message that is just a number (optionally with kg / কেজি), e.g. the answer to 'how many kg?'."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(কেজি|kg|kgs|কেজি।)?\s*[.!।]?\s*", (text or "").lower().translate(BN_DIGITS))
    return float(m.group(1)) if m else None


def parse(text):
    if not text:
        return {"intent": "help", "crop": None, "quantity_kg": None, "offer_price": None}
    t_clean = text.lower().translate(BN_DIGITS)
    crop = next((c for c, ws in CROP_WORDS.items() if _matches_any(ws, t_clean)), None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(কেজি|kg\b|মণ|mon\b|maund\b)", t_clean)
    qty = None
    if m:
        qty = float(m.group(1)) * (40 if m.group(2) in ("মণ", "mon", "maund") else 1)
    mp = re.search(r"(\d+(?:\.\d+)?)\s*(টাকা|tk\b|bdt\b|taka\b|৳)", t_clean)
    offer_price = float(mp.group(1)) if mp and _matches_any(NEG, t_clean) else None

    if _matches_any(GREETING, t_clean) and not crop and not offer_price:
        intent = "greeting"
    elif offer_price:
        intent = "negotiate"
    elif _matches_any(LOSS, t_clean):
        intent = "loss"
    elif _matches_any(SELL, t_clean):
        intent = "sell"
    elif _matches_any(PRICE, t_clean):
        intent = "price"
    else:
        intent = "general"

    res = {"intent": intent, "crop": crop, "quantity_kg": qty}
    market = parse_market(text)
    if market:
        res["market"] = market
    if offer_price is not None:
        res["offer_price"] = offer_price
    return res


def fmt_forecast(crop, fc):
    return t("chat.price", crop=crop_name(crop), price=f"{fc['current_price']:.0f}", trend=t("trend." + fc["trend"]),
             low=f"{fc['h7']['low']:.0f}", high=f"{fc['h7']['high']:.0f}", base=f"{fc['h7']['base']:.0f}")


def fmt_decision(crop, dec, qty):
    best = next(o for o in dec["options"] if o["id"] == dec["recommended"])
    now = next(o for o in dec["options"] if o["id"] == "sell_now")
    txt = t("chat.sell", qty=f"{qty:.0f}", crop=crop_name(crop), label=best["label"], base=f"{best['net']['base']:.0f}",
            low=f"{best['net']['downside']:.0f}", high=f"{best['net']['best']:.0f}", now=f"{now['net']['base']:.0f}")
    if dec["safest"] != dec["recommended"]:
        txt += t("chat.sell_safe")
    return txt + t("chat.sell_tail")


def ask_gemini(user_prompt: str, context: dict, lang: str = "bn") -> str:
    """Calls Google Gemini API using the standard Gemini 1.5 / 2.0 endpoint."""
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        return ""

    model = settings.GEMINI_MODEL or "gemini-3.1-flash-lite"
    if model.startswith("models/"):
        model_endpoint = model.replace("models/", "")
    else:
        model_endpoint = model

    system_instruction = (
        "You are CropLink AI, an agricultural assistant for smallholder farmers and buyers in Bangladesh. "
        "You understand Bengali (বাংলা), English, and Banglish (Romanized Bengali, e.g. 'tomator daam kemon thakbe?', 'alu koto kore bikri korbo?', 'pata holud dag hoile ki korbo?'). "
        "RESPONSE RULES: "
        "1. Reply in the SAME language and style the user used (Bangla script -> Bangla, Banglish -> simple Bangla or Banglish, English -> English). "
        "2. Answer any question about agriculture: crops, seeds, soil, fertilizer, irrigation, pests and diseases, weather and farming, harvesting, post-harvest handling, storage, transport, grading, packaging, selling, marketing, pooling and negotiation. "
        "If the question is clearly NOT about farming, food crops or agricultural markets, politely say you can only help with agriculture and suggest a farming question instead. "
        "3. Be practical and concise (3 to 6 short sentences, or short steps). Never include internal monologue or thinking tags. "
        "4. NEVER state a specific market price, price forecast or income figure unless it appears in the Context block below; if the user asks for a price that is not in Context, tell them to use the CropLink price screen. "
        "5. Be honest about uncertainty. For pesticide, fungicide or fertilizer, give general guidance only, tell the farmer to follow the product label and to confirm the exact product and dose with the local Department of Agricultural Extension (DAE) officer, and warn about safe handling. "
        "6. Mention CropLink features (price forecast, sell-or-wait decision, photo grading, pooling) only when they genuinely help."
    )

    context_str = json.dumps(context, ensure_ascii=False) if context else ""
    full_prompt = f"{user_prompt}\n\n[Context: {context_str}]" if context_str else user_prompt

    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": full_prompt}]
            }
        ],
        "systemInstruction": {
            "parts": [{"text": system_instruction}]
        },
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 1024,
            "topP": 0.9
        }
    }

    # Try primary model, fallback to alternate flash-lite model if needed (up to 3 sequential calls, 8s total budget)
    models_to_try = [model_endpoint, "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]
    start_time = time.time()
    total_budget = 8.0
    for m in dict.fromkeys(models_to_try):
        remaining = total_budget - (time.time() - start_time)
        if remaining <= 0:
            break
        timeout = min(6.0, remaining)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key
                }
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                res_data = json.loads(response.read().decode("utf-8"))
                candidates = res_data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts:
                        return parts[0].get("text", "").strip()
        except Exception as e:
            logger.warning("Gemini model %s call failed: %s", m, e)
            continue
    return ""
