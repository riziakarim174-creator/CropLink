# Real data and the assistant

## 1. Replace the sample prices with real ones

The forecaster and the dashboard show **sample (synthetic) prices** until the backend holds a real series
(31+ daily points) for that crop and market. Real series are flagged `is_synthetic: false`.

### Where real daily prices come from
| Source | What it gives | Notes |
|---|---|---|
| **DAM daily market price report** (Department of Agricultural Marketing, `dam.gov.bd`, "market daily price report") | Official daily retail/wholesale prices | Best source. Copy the daily values into the CSV. Cabbage is listed per piece: convert to BDT/kg. |
| **Your own price log** | A team member (or a co-op member) notes the price at a nearby market every day | Use a shared Google Sheet or Form with the same four columns. Real, free, and defensible in a pilot. |
| WFP Bangladesh Market Monitor, World Bank "Real Time Food Prices" | Monthly figures | Good for cross-checking and context, too coarse for a daily forecast. |

Record the **source and date range** you used and say so in the presentation.

### Load it
1. Fill `scripts/prices_template.csv` (columns: `date,crop,market,price`; price is BDT per kg).
   Crops: tomato, potato, onion, brinjal, chili, cabbage, rice. Markets: Dhaka, Chattogram, Rajshahi, Bogura, Khulna.
2. Check it (changes nothing):
   `python scripts/import_prices.py my_prices.csv --check`
3. Push it to the backend (admin account):
   `python scripts/import_prices.py my_prices.csv --api https://YOUR-BACKEND.onrender.com --phone ADMIN_PHONE --password ADMIN_PASSWORD`

The script skips unknown crops/markets, impossible prices, bad dates and future dates, averages duplicate days and
prints a report. Start with the crops and market you will demo (for example tomato and potato in Dhaka).

Notes
- The backend keeps the latest 120 days per crop and market. Without MongoDB the data is lost on restart, so use
  `MONGODB_URI` on Render and re-run the import after any reset.
- Do **not** commit a short `data/dam_prices.csv`: the Render build retrains the forecaster from it and needs
  a long history (a year or more).
- `ALLOW_SYNTHETIC_DATA=false` makes the backend refuse sample prices. The price list then shows only crops that
  have real data. Use it once all demo crops are loaded.
- The forecast model itself was trained on synthetic data. With real prices the *current price and history* are
  real, the *forecast range* is still a prototype estimate. Say so.

## 2. Make the assistant answer farming questions

Price, sell-or-wait, negotiation and spoilage-risk answers always come from CropLink's own engines (never from a
language model). Any other question is answered by Google Gemini, but only if a key is set.

On Render, **Environment**: add `GEMINI_API_KEY` (a free key from Google AI Studio) and optionally `GEMINI_MODEL`
(for example `gemini-2.5-flash`). Free-tier limits are shown in AI Studio; if the quota runs out the assistant falls
back to its rule-based replies. Test a few questions after deploying.

The assistant is instructed to: answer agriculture questions only, never invent prices, and send pesticide/fertilizer
dose questions to the local agriculture extension officer.
