"""Assistant: market named in text, quantity follow-ups, localized fallbacks (rule-based path, no Gemini)."""
import pytest

from app.config import settings


@pytest.fixture(autouse=True)
def _reset_login_limiter():
    """Fixture logins in these tests must not eat into the login rate-limit budget of other tests."""
    from app.main import AUTH_FAILURES
    yield
    AUTH_FAILURES.clear()


def chat(client, headers, text, lang="en", **extra):
    h = dict(headers)
    h["Accept-Language"] = lang
    return client.post("/assistant/chat", json={"text": text, **extra}, headers=h).json()


def test_market_in_text_is_used(client, farmer_auth, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    r = chat(client, farmer_auth["headers"], "What is the potato price in Rajshahi?")
    assert r["parsed"]["market"] == "Rajshahi"
    assert r["context"]["market"] == "Rajshahi"
    assert r["data"] is not None


def test_quantity_follow_up_uses_context(client, farmer_auth, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    h = farmer_auth["headers"]
    first = chat(client, h, "Should I sell tomato now or wait?")
    assert first["data"] is None and first["context"]["crop"] == "tomato" and first["context"]["intent"] == "sell"
    second = chat(client, h, "500", context=first["context"])
    assert second["data"] is not None, second["reply"]
    assert "500" in second["reply"]


def test_bare_number_without_context_is_not_guessed(client, farmer_auth, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    r = chat(client, farmer_auth["headers"], "500")
    assert r["data"] is None


def test_crop_question_gets_localized_helpful_reply(client, farmer_auth, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    en = chat(client, farmer_auth["headers"], "How do I store potatoes?", lang="en")
    assert "Potato" in en["reply"] or "potato" in en["reply"].lower()
    assert "forecast" in en["reply"]
    bn = chat(client, farmer_auth["headers"], "আলু কীভাবে রাখব?", lang="bn")
    assert "আলু" in bn["reply"] and "দাম" in bn["reply"]


def test_english_spoilage_word_is_recognised(client, farmer_auth, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    r = chat(client, farmer_auth["headers"], "How to reduce spoilage of tomato")
    assert r["parsed"]["intent"] == "loss"


def test_general_spoilage_question_goes_to_llm_when_configured(client, farmer_auth, monkeypatch):
    from unittest.mock import patch
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "dummy-test-key")
    with patch("app.engine.assistant.ask_gemini", return_value="Keep tomatoes shaded and ventilated.") as g:
        r = chat(client, farmer_auth["headers"], "How can I reduce spoilage of tomato?")
    assert r["source"] == "gemini" and g.called


def test_spoilage_with_numbers_still_uses_the_risk_engine(client, farmer_auth, monkeypatch):
    from unittest.mock import patch
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "dummy-test-key")
    with patch("app.engine.assistant.ask_gemini") as g:
        r = chat(client, farmer_auth["headers"], "Tomato spoilage risk after 6 hours, 40 km, 34 c")
    assert r["source"] == "rule_based" and r["data"] is not None
    g.assert_not_called()


def test_price_never_comes_from_the_llm(client, farmer_auth, monkeypatch):
    from unittest.mock import patch
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "dummy-test-key")
    with patch("app.engine.assistant.ask_gemini") as g:
        r = chat(client, farmer_auth["headers"], "potato price today")
    assert r["source"] == "rule_based"
    g.assert_not_called()


def test_strict_mode_lists_only_crops_with_real_data(client, farmer_auth, admin_auth, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_SYNTHETIC_DATA", False)
    r = client.get("/prices/today?market=Bogura", headers=farmer_auth["headers"])
    assert r.status_code == 503 and r.json()["code"] == "no_real_price_data"
    import datetime as dt
    pts = [{"date": (dt.date.today() - dt.timedelta(days=i)).isoformat(), "price": 60 + i % 3} for i in range(35)]
    ing = client.post("/prices", json={"crop": "cabbage", "market": "Bogura", "prices": pts}, headers=admin_auth["headers"])
    assert ing.status_code == 200
    r = client.get("/prices/today?market=Bogura", headers=farmer_auth["headers"])
    assert r.status_code == 200
    assert [x["crop"] for x in r.json()["prices"]] == ["cabbage"]
    assert r.json()["prices"][0]["is_synthetic"] is False
