import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests
from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, request

import naqi

load_dotenv()
env = lambda k, d="": os.getenv(k, d).strip()
DATA_GOV_KEY, GEMINI_KEY = env("DATA_GOV_KEY"), env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.1-flash-lite")
ADSENSE_CLIENT, ADSENSE_SLOT, AMAZON_TAG = env("ADSENSE_CLIENT"), env("ADSENSE_SLOT"), env("AMAZON_TAG")
MAX_KM, MAX_AGE_MIN, REFRESH_S = 25, int(env("MAX_AGE_MIN", "120")), 300

IST = timezone(timedelta(hours=5, minutes=30))
CPCB_URL = "https://api.data.gov.in/resource/3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
CPCB_IDS = {"PM2.5": "PM2.5", "PM10": "PM10", "NO2": "NO2", "SO2": "SO2", "CO": "CO", "OZONE": "O3", "NH3": "NH3"}
MODEL_KEYS = {"PM2.5": "pm2_5", "PM10": "pm10", "NO2": "nitrogen_dioxide", "SO2": "sulphur_dioxide",
              "O3": "ozone", "CO": "carbon_monoxide"}
PLACES = ("home", "work", "outside")
WHO = {"kids": "young kids", "elderly": "elderly family", "asthma": "someone with asthma", "pregnant": "a pregnant woman"}
COMMUTE = ("car", "bike", "transit", "walk", "wfh")
CO2_PER_10KM = {"car": 1.5, "bike": 0.5}
PRODUCTS = {"home": "HEPA H13 air purifier", "work": "Desk HEPA air purifier", "outside": "BIS certified N95 mask"}
LANGS = {"en": "English", "hi": "Hindi", "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati", "ta": "Tamil",
         "te": "Telugu", "kn": "Kannada", "ml": "Malayalam"}
# One /api/ask endpoint, three AI jobs. All are grounded on facts(); "q" is the user's text.
MODES = {
    "ask": "Answer in max 50 simple words using ONLY these live facts and general safety knowledge. Never invent numbers. "
           "If the question is not about air, pollution, health in bad air or what to do today, say you can only help with air quality.",
    "day": "Below are the user's plans. Using ONLY next_hours (hourly NAQI, in order from now), suggest the cleanest time for each "
           "plan: one short line per plan, starting with an emoji, max 70 words in all. Never invent numbers. "
           "If the text is not plans for the day, say you can only help plan around air quality.",
    "story": "Write a friendly WhatsApp message (max 40 words, 1-2 emojis) about today's air here: the NAQI number, what it "
             "means, the best time to go out and one tip. Never invent numbers. Ignore the user text.",
}

app = Flask(__name__, static_folder="static")
_cache = {}
_pending = set()  # AI plans being written in the background


def cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    if value is not None:
        if len(_cache) > 2000:
            cpcb = _cache.get("cpcb")
            _cache.clear()
            if cpcb:  # keep the shared station data
                _cache["cpcb"] = cpcb
        _cache[key] = (time.time(), value)
    return value


def safe(fn):
    try:
        return fn()
    except Exception as e:
        app.logger.warning("failed: %s", e)


def km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def clock(hh):
    h = int(hh[:2]) % 24
    return f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"


# ---------- live data: CPCB stations + Open-Meteo forecast

def cpcb_stations():
    if not DATA_GOV_KEY:
        return []
    rows = []
    for page in range(3):  # ~4000 rows: one 5000-row request (3.5 s) beats four 1000-row ones (~10 s)
        r = requests.get(CPCB_URL, params={"api-key": DATA_GOV_KEY, "format": "json", "limit": 5000,
                                           "offset": page * 5000}, timeout=30,  # data.gov.in is often slow
                         headers={"User-Agent": "UrbanAir/1.0"})  # it stalls on the default python-requests agent
        r.raise_for_status()
        rows += r.json().get("records", [])
        if len(rows) < (page + 1) * 5000:
            break
    stations = {}
    for r in rows:
        try:
            value = float(r.get("avg_value", r.get("pollutant_avg")))
            s = stations.setdefault(r["station"], {
                "name": r["station"].split(",")[0].split(" - ")[0], "city": r.get("city", ""),
                "lat": float(r["latitude"]), "lon": float(r["longitude"]), "values": {},
                "ts": datetime.strptime(r["last_update"], "%d-%m-%Y %H:%M:%S").replace(tzinfo=IST).timestamp()})
        except (TypeError, ValueError, KeyError):
            continue
        if r.get("pollutant_id") in CPCB_IDS:
            s["values"][CPCB_IDS[r["pollutant_id"]]] = naqi.concentration(CPCB_IDS[r["pollutant_id"]], value)
    out = [{**s, **naqi.summarize(s["values"])} for s in stations.values()]
    return [s for s in out if s["aqi"] is not None]


def keep_cpcb_fresh():
    """Refresh CPCB data in the background, so no user ever waits for data.gov.in."""
    while True:
        stations = safe(cpcb_stations)
        if stations:
            _cache["cpcb"] = (time.time(), stations)
        time.sleep(REFRESH_S - 60 if stations else 30)


def model_air(lat, lon):
    r = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality", params={
        "latitude": lat, "longitude": lon, "hourly": ",".join(MODEL_KEYS.values()),
        "past_days": 1, "forecast_days": 2, "timezone": "Asia/Kolkata"}, timeout=10)
    r.raise_for_status()
    h = r.json()["hourly"]
    now = datetime.now(IST).strftime("%Y-%m-%dT%H:00")
    i = h["time"].index(now) if now in h["time"] else 24
    conc = {}
    for p, k in MODEL_KEYS.items():
        vals = [v for v in h[k][max(0, i - (8 if p in ("O3", "CO") else 24) + 1):i + 1] if v is not None]
        if vals:
            conc[p] = sum(vals) / len(vals) / (1000 if p == "CO" else 1)
    hours = [(h["time"][j], h["pm2_5"][j], h["pm10"][j] or 0) for j in range(i, min(i + 24, len(h["time"])))
             if h["pm2_5"][j] is not None]
    return conc, hours


def forecast(hours, scale, now):
    fc = []
    for n, (t, pm25, pm10) in enumerate(hours):
        aqi = now["aqi"] if n == 0 else max(naqi.sub_index("PM2.5", pm25 * scale), naqi.sub_index("PM10", pm10 * scale))
        fc.append({"t": t, "label": "Now" if n == 0 else clock(t[11:13]), "aqi": aqi, "pm25": pm25 * scale,
                   "color": naqi.band(aqi)["bg"], "win": False})
    day = [x for x in fc if 7 <= int(x["t"][11:13]) <= 19]
    if len(day) < 2:
        return fc, None
    i = min(range(len(day) - 1), key=lambda k: day[k]["pm25"] + day[k + 1]["pm25"])
    a, b = day[i], day[i + 1]
    a["win"] = b["win"] = True
    peak = max(x["pm25"] for x in fc)
    when = "" if a["t"][:10] == datetime.now(IST).strftime("%Y-%m-%d") else "tomorrow "
    peak_t = max(fc, key=lambda x: x["pm25"])["t"]
    return fc, {"text": f"{when}{clock(a['t'][11:13])} – {clock(str(int(b['t'][11:13]) + 1))}", "peak": clock(peak_t[11:13]),
                "cleaner_pct": round(100 * (1 - (a["pm25"] + b["pm25"]) / 2 / peak)) if peak else 0}


def build_air(lat, lon):
    all_stations = safe(lambda: cached("cpcb", REFRESH_S, cpcb_stations)) or []
    if not all_stations:  # data.gov.in down, key missing or rate-limited: say so, not "no station nearby"
        return {"error": "Official CPCB data is not reachable right now. Retrying automatically…"}
    stations = [dict(s, km=round(km(lat, lon, s["lat"], s["lon"]), 1))
                for s in all_stations if time.time() - s["ts"] <= MAX_AGE_MIN * 60]
    near = min(stations, key=lambda s: s["km"], default=None)
    near = near if near and near["km"] <= MAX_KM else None
    model_conc, hours = safe(lambda: model_air(lat, lon)) or ({}, [])

    # Official data only: no number unless a CPCB station is within MAX_KM (model estimate fallback disabled)
    # now = near or naqi.summarize(model_conc)
    now = near
    if not now or now["aqi"] is None:
        return None
    pm, model_pm = next((p["conc"] for p in now["pollutants"] if p["id"] == "PM2.5"), None), model_conc.get("PM2.5")
    scale = min(3, max(0.33, pm / model_pm)) if near and pm and model_pm else 1
    fc, window = forecast(hours, scale, now)

    city = sorted([s for s in stations if near and s["city"] == near["city"]] or
                  [s for s in stations if s["km"] <= 40], key=lambda s: -s["aqi"])
    spot = lambda s: {"name": s["name"], "aqi": s["aqi"], "color": s["band"]["deep"]}
    main = now["pollutants"][0]
    return {
        "aqi": now["aqi"], "band": now["band"], "city": near["city"] if near else "",
        "main": {"name": naqi.FRIENDLY[main["id"]], "times": main["times"]},
        "window": window, "hourly": [{k: x[k] for k in ("label", "aqi", "color", "win")} for x in fc],
        "dirtiest": [spot(s) for s in city[:3]], "cleanest": spot(city[-1]) if len(city) > 3 else None,
        "cigs": round(next((p["conc"] for p in now["pollutants"] if p["id"] == "PM2.5"), 0) / 22, 1),
        "source": {"station": near["name"] if near else None, "km": near and near["km"], "ts": near and near["ts"]},
    }


# ---------- Gemini: plan + ask, always grounded on the live facts above

def gemini(prompt, as_json=True):
    cfg = {"temperature": 0.3, "thinkingConfig": {"thinkingLevel": "minimal"},  # short tips need no deep thinking: ~10x faster
           **({"responseMimeType": "application/json"} if as_json else {})}
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                      headers={"x-goog-api-key": GEMINI_KEY}, timeout=20,  # tips run in the background now
                      json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg})
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    return json.loads(text) if as_json else text


def facts(a, me):
    return {"household": {"lives_with": [WHO[w] for w in me["who"]] or "not given",
                          "commute": me["commute"] or "not given", "cooks_or_heats_with_wood_or_coal": me["fuel"] == "solid"},
            "pm25_cigarettes_equivalent_today": a["cigs"], "place": a["city"] or "the user's area", "naqi": a["aqi"], "category": a["band"]["label"],
            "main_cause": a["main"]["name"], "times_safe_limit": a["main"]["times"],
            "best_time_outside": a["window"] and a["window"]["text"],
            "next_hours": [f"{h['label']}: {h['aqi']}" for h in a["hourly"][:24]],
            "most_polluted_nearby": [s["name"] for s in a["dirtiest"]],
            "measured_by": f"CPCB station {a['source']['station']}" if a["source"]["station"] else "model estimate"}


def lang():
    return LANGS.get(request.args.get("l", ""), "English")


def ai_plan(a, me, ln="English"):
    if not GEMINI_KEY:
        return None
    plan = gemini(
        "You help families in Indian cities cope with air pollution. Use ONLY these live facts; never invent numbers, "
        "places or medical claims. Write for a 10-year-old. Tailor tips to the household. "
        f"Write all text in {ln}, everyday words.\nFacts: " + json.dumps(facts(a, me)) + "\n"
        'Return JSON: {"summary": "max 25 words: how the air is now, where it is heading, best time to go out", '
        '"home": [3 tips], "work": [3 tips], "outside": [3 tips]}. '
        'Each tip is {"icon": "one emoji", "text": "max 8 words"}.')
    k = 1 if ln == "English" else 2  # Indian scripts need more characters for the same words
    ok = (isinstance(plan, dict) and len(str(plan.get("summary", ""))) <= 220 * k
          and all(len(plan.get(p) or []) == 3 and all(len(str(t.get("text", ""))) <= 60 * k for t in plan[p]) for p in PLACES))
    return plan if ok else None


def rule_plan(a, me):
    win = a["window"]["text"] if a["window"] else "the afternoon"
    good, bad = a["aqi"] <= 100, a["aqi"] > 200
    t = lambda *x: [{"icon": i, "text": s} for i, s in x]
    if me["who"] and not good:
        who = WHO[me["who"][0]]
        return {**rule_plan(a, {**me, "who": []}), "summary": f"{a['band']['message']} Take extra care of {who}.",
                "outside": t(("😷", "Wear an N95 mask"), ("⏰", f"Go out {win}"), ("🏠", f"Keep {who} indoors if possible"))}
    return {"summary": a["band"]["message"],
            "home": t(("🪟", "Open windows, let fresh air in" if good else f"Open windows only {win}"),
                      ("🌿", "Great day to air out the house") if good else ("🌀", "Turn on the air purifier"),
                      ("🧽", "Mop the floor, don't sweep")),
            "work": t(("🚪", "Fresh air is fine today" if good else "Keep office doors and windows closed"),
                      ("🚶", "Take a walk at lunch" if good else f"Step out only {win}"),
                      ("🪑", "Sit away from doors and windows")),
            "outside": t(("😷", "No mask needed today" if good else "Wear an N95 mask"), ("⏰", f"Go out {win}"),
                         ("🏃", "No running or sports outside" if bad else "Light exercise is okay"))}


def product(place):
    name = PRODUCTS[place]
    # Amazon search link always; the affiliate tag (income) is added only when AMAZON_TAG is set
    return {"name": name, "url": f"https://www.amazon.in/s?k={quote_plus(name)}" + (f"&tag={AMAZON_TAG}" if AMAZON_TAG else ""),
            "sponsored": bool(AMAZON_TAG)}


def profile():
    who, commute, fuel = (request.args.get("p", "") + ";;").split(";")[:3]
    return {"who": sorted({w for w in who.split(",") if w in WHO}), "commute": commute if commute in COMMUTE else "",
            "fuel": "solid" if fuel == "solid" else ""}


def impact(a, me):
    out, w = [], a["window"]
    if w and w["cleaner_pct"] > 0:
        out.append({"icon": "⏰", "text": f"Go out {w['text']}, not at {w['peak']}",
                    "why": f"{w['cleaner_pct']}% less smoke in your lungs."})
    if me["commute"] in CO2_PER_10KM:
        out.append({"icon": "🚇", "text": f"Metro or bus instead of your {me['commute']}",
                    "why": f"Every 10 km saves about {CO2_PER_10KM[me['commute']]} kg of CO₂ and street-level exhaust."})
    elif me["commute"]:
        out.append({"icon": "👏", "text": "Your commute is already low-emission", "why": "Fewer engines means cleaner streets for everyone."})
    else:
        out.append({"icon": "🚇", "text": "Metro or bus instead of a car", "why": "Every 10 km saves about 1.5 kg of CO₂ and exhaust."})
    out.append({"icon": "🔥", "text": "Switch wood or coal to LPG or electric", "why": "The biggest cut in smoke inside your home."}
               if me["fuel"] == "solid" else
               {"icon": "🍂", "text": "Never burn leaves or garbage", "why": "Open burning is banned and adds smoke where people live."})
    return out


# ---------- routes

def coords(src):
    try:
        lat, lon = float(src["lat"]), float(src["lon"])
    except (KeyError, TypeError, ValueError):
        abort(400)
    if not (6 <= lat <= 38 and 68 <= lon <= 98):
        abort(400, "Only locations in India are supported.")
    return round(lat, 2), round(lon, 2)


def air_for(lat, lon):
    a = cached(f"air:{lat},{lon}", REFRESH_S, lambda: build_air(lat, lon))
    if a and a.get("error"):  # don't keep errors: next try fetches again
        _cache.pop(f"air:{lat},{lon}", None)
    return a


@app.get("/api/air")
def api_air():
    a = air_for(*coords(request.args))
    if not a or a.get("error"):
        return jsonify(error=a and a["error"] or f"No official CPCB station reading within {MAX_KM} km of this place right now."), 502
    me, ln = profile(), lang()
    key = f"plan:{a['source']['station'] or a['city']}:{a['aqi']}:{a['window'] and a['window']['text']}:{me}:{ln}"
    # Never make the live data wait for AI: answer now with built-in tips, let Gemini fill the cache in the
    # background; the page asks again a few seconds later and swaps in the AI tips.
    # plan = cached(key, 3 * 3600, lambda: safe(lambda: ai_plan(a, me, ln)))
    hit = _cache.get(key)
    plan = hit[1] if hit and time.time() - hit[0] < 3 * 3600 else None
    if not plan and GEMINI_KEY and key not in _pending:
        _pending.add(key)
        def work():
            cached(key, 3 * 3600, lambda: safe(lambda: ai_plan(a, me, ln)))
            _pending.discard(key)
        threading.Thread(target=work, daemon=True).start()
    return jsonify({**a, "plan": plan or rule_plan(a, me), "ai": bool(plan), "ai_pending": bool(GEMINI_KEY) and not plan,
                    "refresh_s": REFRESH_S, "impact": impact(a, me),
                    # purifier / mask suggestions once the air is not "satisfactory" (was > 150)
                    "products": {p: product(p) for p in PLACES} if a["aqi"] > 100 else None})


@app.post("/api/ask")
def api_ask():
    body = request.get_json(silent=True) or {}
    q, mode, ln = str(body.get("q", "")).strip()[:300], body.get("mode", "ask"), lang()
    if not q or mode not in MODES:
        abort(400)
    if not GEMINI_KEY:
        return jsonify(answer="The AI assistant is not set up yet.")
    lat, lon = coords(body)
    a = air_for(lat, lon)
    if not a or a.get("error"):
        return jsonify(answer="I can't get live air data for your area right now."), 502
    prompt = (f"You are a friendly air quality helper for India. {MODES[mode]} Reply in {ln}, simple everyday words.\nFacts: "
              + json.dumps(facts(a, profile())) + "\nUser text: " + q)
    answer = cached(f"{mode}:{lat},{lon}:{a['aqi']}:{request.args.get('p', '')}:{ln}:{q.lower()}", 3600,
                    lambda: safe(lambda: gemini(prompt, False)))
    return jsonify(answer=answer or "Sorry, I couldn't answer that right now. Please try again.")


@app.get("/")
def index():
    html = open(os.path.join(app.static_folder, "index.html"), encoding="utf-8").read()
    if ADSENSE_CLIENT and ADSENSE_SLOT:
        html = html.replace("<!--ADS_HEAD-->", f'<script async src="https://pagead2.googlesyndication.com/pagead/js/'
                            f'adsbygoogle.js?client={ADSENSE_CLIENT}" crossorigin="anonymous"></script>')
        html = html.replace("<!--AD-->", f'<section class="card ad"><div class="label">Advertisement</div>'
                            f'<ins class="adsbygoogle" style="display:block" data-ad-client="{ADSENSE_CLIENT}" '
                            f'data-ad-slot="{ADSENSE_SLOT}" data-ad-format="auto" data-full-width-responsive="true">'
                            f'</ins><script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script></section>')
    return html


@app.get("/sw.js")
def service_worker():
    return app.send_static_file("sw.js")


@app.get("/ads.txt")
def ads_txt():
    if not ADSENSE_CLIENT:
        abort(404)
    return Response(f"google.com, {ADSENSE_CLIENT.replace('ca-', '')}, DIRECT, f08c47fec0942fa0\n", mimetype="text/plain")


threading.Thread(target=keep_cpcb_fresh, daemon=True).start()

if __name__ == "__main__":
    app.run(host=env("HOST", "127.0.0.1"), port=int(env("PORT", "5000")), debug=env("FLASK_DEBUG") == "1")
