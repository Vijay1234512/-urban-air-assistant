"""India National Air Quality Index (CPCB, 2014). Concentrations in µg/m³, CO in mg/m³."""

INDEX = [0, 50, 100, 200, 300, 400, 500]
BREAKPOINTS = {
    "PM2.5": [0, 30, 60, 90, 120, 250, 380],
    "PM10": [0, 50, 100, 250, 350, 430, 510],
    "NO2": [0, 40, 80, 180, 280, 400, 520],
    "O3": [0, 50, 100, 168, 208, 748, 1028],
    "CO": [0, 1, 2, 10, 17, 34, 51],
    "SO2": [0, 40, 80, 380, 800, 1600, 2400],
    "NH3": [0, 200, 400, 800, 1200, 1800, 2400],
}
SAFE_LIMIT = {"PM2.5": 60, "PM10": 100, "NO2": 80, "O3": 100, "CO": 2, "SO2": 80, "NH3": 400}
UNIT = {p: "mg/m³" if p == "CO" else "µg/m³" for p in BREAKPOINTS}
BANDS = [
    (50, "Good", "#16A34A", "#0E7A37", "The air is clean. Enjoy the outdoors!"),
    (100, "Satisfactory", "#65A30D", "#4D7C0F", "The air is okay. Most people can go out."),
    (200, "Moderate", "#CA8A04", "#A16207", "The air is a bit dirty. Kids and grandparents should take it easy."),
    (300, "Poor", "#EA580C", "#B4430A", "The air is dirty. Spend less time outside."),
    (400, "Very Poor", "#DC2626", "#991B1B", "The air is very dirty. Stay indoors when you can."),
    (500, "Severe", "#9F1239", "#6B0F27", "The air is dangerous. Stay inside, windows shut."),
]
FRIENDLY = {"PM2.5": "Fine dust and smoke (PM2.5)", "PM10": "Dust (PM10)", "NO2": "Traffic fumes (NO₂)",
            "O3": "Ozone (O₃)", "CO": "Carbon monoxide (CO)", "SO2": "Factory smoke (SO₂)", "NH3": "Ammonia (NH₃)"}


def _interp(x, xs, ys):
    x = max(0.0, x)
    for i in range(1, len(xs)):
        if x <= xs[i]:
            return ys[i - 1] + (x - xs[i - 1]) * (ys[i] - ys[i - 1]) / (xs[i] - xs[i - 1])
    return ys[-1]


def sub_index(pollutant, conc):
    return round(_interp(conc, BREAKPOINTS[pollutant], INDEX))


def concentration(pollutant, index):
    return _interp(index, INDEX, BREAKPOINTS[pollutant])


def band(aqi):
    for limit, label, bg, deep, message in BANDS:
        if aqi <= limit:
            return {"label": label, "bg": bg, "deep": deep, "message": message}
    return band(500)


def summarize(conc):
    subs = {p: sub_index(p, c) for p, c in conc.items() if p in BREAKPOINTS and c is not None}
    if len(subs) < 3 or not ({"PM2.5", "PM10"} & subs.keys()):
        return {"aqi": None, "dominant": None, "pollutants": []}
    aqi = max(subs.values())
    pollutants = [
        {
            "id": p,
            "conc": round(conc[p], 1 if p == "CO" else 0),
            "unit": UNIT[p],
            "sub": s,
            "safe": SAFE_LIMIT[p],
            "times": round(conc[p] / SAFE_LIMIT[p], 1),
            "color": band(s)["bg"],
        }
        for p, s in sorted(subs.items(), key=lambda kv: -kv[1])
    ]
    return {"aqi": aqi, "band": band(aqi), "dominant": pollutants[0]["id"], "pollutants": pollutants}
