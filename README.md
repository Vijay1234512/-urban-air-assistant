# Urban Air

Live air quality for Indian cities, explained like a weather app, with AI advice.
No database: every number is fetched live (cached at most 5 minutes). Nothing is stored on the server;
the optional "My home" setup stays in the user's own browser.

## What it shows
| On screen | Source |
|---|---|
| NAQI number, band, colour, main cause, "Updated X min ago" | Nearest CPCB station (≤25 km, ≤2 h old) |
| One-line AI summary of today's air | Gemini, using only the live facts |
| Best 2-hour window + 24 h hourly strip | Open-Meteo forecast, matched to the station |
| 3 tips each for Home / Work / Outside | Gemini (built-in tips if Gemini is off) |
| "Like smoking N cigarettes today" | PM2.5 ÷ 22 µg/m³ (Berkeley Earth rule of thumb) |
| My home (kids, elderly, asthma, commute, fuel) | Saved only in the user's browser; tailors tips |
| Your choices, your impact | Calculated: cleaner-hour %, CO₂ per 10 km, smoke at home |
| Share | Phone share sheet or WhatsApp |
| Ask about the air | Gemini, answers from live facts only |
| 3 dirtiest areas + cleanest | CPCB stations in the same city |
| Search any city or area (e.g. Chennai) | Open-Meteo geocoding (free, no key) → nearest CPCB station |
| AI in 9 Indian languages (Hindi, Tamil, Bengali…) | Gemini writes summary, tips and answers in the chosen language |
| Plan my day ("run at 7, pickup 3 pm") | Gemini moves each plan to the cleanest hour of the forecast |
| AI share message for WhatsApp | Gemini, from the live reading |
| Light / dark theme tinted by the air colour | CSS only |

**Official data only:** the air number is shown only when a CPCB station is within 25 km. There's no model guess.
If data.gov.in can't be reached, the page says so and retries every minute. Every AI text is built from the same
live facts, so Gemini never invents numbers.
| Sponsored product (NAQI > 150) and one ad slot | Amazon Associates / Google AdSense (optional) |

No internet: a "No internet connection" screen appears (even when opening the site offline,
via a small service worker) and the app reloads by itself when the connection returns.

Data refreshes every 5 minutes. CPCB publishes once an hour, so new readings show up within
5 minutes of release. The number is CPCB's official NAQI (24-hour average, updated hourly).

## Run
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env  → add your keys
python app.py                      # open http://localhost:5000
```
Deploy with HTTPS (needed for location and the offline screen). Set `HOST=0.0.0.0` on the server.

## Income
- **Amazon Associates India**: set `AMAZON_TAG`. Product links show only when air is unhealthy and are labelled Sponsored.
- **Google AdSense**: needs your own domain, a privacy page (included at /static/privacy.html) and site approval.
  Then set `ADSENSE_CLIENT` and `ADSENSE_SLOT`; `/ads.txt` is served automatically.

## Check accuracy on day 1
Compare one station in the app with https://airquality.cpcb.gov.in. They should match.

## Files
```
app.py               live data, forecast, Gemini, routes
naqi.py              India NAQI breakpoints and simple messages
static/index.html    the whole UI
static/offline.html  no-internet page
static/sw.js         shows the offline page when there is no connection
static/privacy.html  privacy page (required for ads)
```
