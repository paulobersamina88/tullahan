# Tullahan Downstream Flood Risk Dashboard

A Streamlit dashboard that combines:
- official La Mesa / Metro Manila monitoring pages
- official Tullahan-related water-level pages
- Open-Meteo weather data for Valenzuela

to estimate **possible downstream flood risk** along Valenzuela.

## Run

```bash
pip install -r requirements.txt
streamlit run app.py
```

## What it does
- lets you paste official source URLs in the sidebar
- clicks **RUN** to pull the latest data
- attempts to parse La Mesa level and Tullahan-related table rows
- combines those with recent and forecast weather
- computes a simple downstream risk category: Low / Moderate / High / Critical

## Important
This app is a **decision-support tool**, not an official flood forecast or river gauge replacement.
Use it together with PAGASA, LGU, and disaster-office advisories.

## Suggested official URLs to start with
- `https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/water/table.do`
- `https://bagong.pagasa.dost.gov.ph/products-and-services/flood-monitoring-for-metro-manila`
- `https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/rainfall/map.do`

## Notes
Because official HTML page layouts can change, parsers are intentionally defensive and may need tuning later for exact station names and column formats.
