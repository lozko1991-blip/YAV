---
name: yavshoke-kasta-feed-ops
description: >-
  Diagnose, update, and verify the YAVSHOKE -> KASTA XML feed pipeline hosted on
  GitHub Actions and GitHub Pages (lozko1991-blip/YAV). Use when the Kasta feed
  stops updating, shows stale/out-of-stock supplier offers, needs price-drop
  anomaly protection changes, or requires workflow/Pages maintenance.
---

# YAVSHOKE — KASTA Feed Operations & Diagnostics

## 1. Quick Triage When Feed Is Stale or Has Stale Offers
1. Check live GitHub Pages headers (`Last-Modified`, `Content-Length`) and `state.json`:
   ```powershell
   Invoke-WebRequest -Uri "https://lozko1991-blip.github.io/YAV/kasta_feed.xml" -Method Head -UseBasicParsing | Select-Object -ExpandProperty Headers
   ```
2. Check GitHub Actions workflow state (look for `disabled_inactivity` after 60 days without commits):
   ```powershell
   Invoke-RestMethod -Uri "https://api.github.com/repos/lozko1991-blip/YAV/actions/workflows" | Select-Object -ExpandProperty workflows | Select-Object name, path, state, updated_at
   ```
3. Compare supplier feed freshness (`https://crm.yavshoke.ua/media/export/all_drop_opt_price.xml`) with `state.json` (`runs[-1].date` and `offer_ids`).

## 2. GitHub Actions Inactivity & Scope Rules
- GitHub disables `schedule` workflows after 60 days with no repository commits. Keep the 30-day keepalive step in `.github/workflows/generate-feed.yml` (`permissions: contents: write`) so `.keepalive` commits reset the timer automatically.
- Before pushing edits to `.github/workflows/*.yml`, verify `gh auth status` includes the `workflow` scope. If missing, run:
  ```powershell
  gh auth refresh -h github.com -s workflow
  ```
- To re-enable and run a disabled workflow immediately:
  ```powershell
  gh workflow enable generate-feed.yml -R lozko1991-blip/YAV
  gh workflow run generate-feed.yml -R lozko1991-blip/YAV
  ```

## 3. Feed Availability & Anomaly Protection Invariants
- **Supplier availability**: `generate.py` must always AND `calc_markup(...)` availability with the source `<offer available="...">` attribute (`src_available != "false"`). Never output `stock_quantity`, `old_price`, or `price_promo` when `available="false"`.
- **Price-drop anomaly guard** (`anomaly_protection` in `config.json`, default `50%`):
  - If `price_src < prev_price * (1 - max_price_drop_percent / 100)`, set **only** that offer to `available="false"` (without touching normal offers) and **do not overwrite** `last_prices[offer_id]` with the anomalous low price.
  - Persist `last_prices` in compact JSON (`state.json`) and keep `state_url` configured so `generate.py` can recover baseline prices from GitHub Pages if the 30-day `kasta-state` Actions artifact expires.
- **`report.py` state preservation**: Never strip `last_prices`, `anomalies`, or `anomalies_total` when `report.py` updates `state.json`.

## 4. Verification Before & After Push
1. **Local synthetic XML test** (avoid downloading the ~500 MB supplier XML during unit checks): mock `requests.get` with synthetic `<offer>` cases (normal, `available="false"`, >50% drop, <=50% drop, recovery), run `generate.main()` and `report.main()`, assert output XML + `state.json` + `report.html`, then remove generated `kasta_feed.xml`, `state.json`, and `report.html` before committing.
2. **Post-push live verification**: watch the dispatched run (`gh run watch <id> -R lozko1991-blip/YAV --exit-status`), then verify `Last-Modified` on `kasta_feed.xml` and `runs[-1]` / `last_prices` in `https://lozko1991-blip.github.io/YAV/state.json`.
