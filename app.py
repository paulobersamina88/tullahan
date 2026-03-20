
import io
import re
import json
import math
import requests
import pandas as pd
import streamlit as st
import matplotlib.pyplot as plt
from datetime import datetime, timedelta

st.set_page_config(page_title="Tullahan Downstream Flood Risk Dashboard", layout="wide")

DEFAULT_SOURCES = {
    "lamesa_urls": [
        "https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/water/table.do",
        "https://bagong.pagasa.dost.gov.ph/products-and-services/flood-monitoring-for-metro-manila",
    ],
    "rainfall_urls": [
        "https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/rainfall/map.do",
        "https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/rainfall/table.do",
    ],
    "waterlevel_urls": [
        "https://pasig-marikina-tullahanffws.pagasa.dost.gov.ph/water/table.do",
    ],
}

VALENZUELA_LAT = 14.700
VALENZUELA_LON = 120.983
TZ = "Asia/Manila"

def fetch_text(url: str, timeout: int = 20) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; StreamlitFloodDashboard/1.0)",
        "Accept-Language": "en-US,en;q=0.9",
    }
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.text

def find_first_number_near_keywords(text: str, keywords, unit_hint="m"):
    t = re.sub(r"\s+", " ", text)
    for kw in keywords:
        pattern = rf"({re.escape(kw)}[^0-9]{{0,80}})(\d{{1,3}}(?:\.\d+)?)\s*{re.escape(unit_hint)}?"
        m = re.search(pattern, t, re.I)
        if m:
            try:
                return float(m.group(2))
            except Exception:
                pass
    return None

def parse_lamesa_level_from_text(text: str):
    # Generic extraction around "La Mesa"
    level = find_first_number_near_keywords(text, ["La Mesa", "La Mesa Dam", "LAMESA"], unit_hint="m")
    # Try thresholds
    warning = find_first_number_near_keywords(text, ["warning"], unit_hint="m")
    alarm = find_first_number_near_keywords(text, ["alarm"], unit_hint="m")
    critical = find_first_number_near_keywords(text, ["critical"], unit_hint="m")
    return {"level_m": level, "warning_m": warning, "alarm_m": alarm, "critical_m": critical}

def parse_table_candidates(html: str):
    out = []
    try:
        tables = pd.read_html(io.StringIO(html))
    except Exception:
        tables = []
    for i, t in enumerate(tables):
        df = t.copy()
        df.columns = [str(c).strip() for c in df.columns]
        out.append(df)
    return out

def score_station_name(name: str, target_terms):
    s = str(name).lower()
    score = 0
    for term in target_terms:
        if term.lower() in s:
            score += 1
    return score

def extract_station_table_rows(tables, target_terms):
    candidates = []
    for idx, df in enumerate(tables):
        df2 = df.copy()
        df2.columns = [str(c).strip() for c in df2.columns]
        text_cols = [c for c in df2.columns if df2[c].astype(str).str.contains("|".join(target_terms), case=False, na=False).any()]
        if not text_cols:
            joined = df2.astype(str).agg(" ".join, axis=1)
            mask = joined.str.contains("|".join(target_terms), case=False, na=False)
            if mask.any():
                rows = df2[mask].copy()
                rows["__table_index"] = idx
                candidates.append(rows)
        else:
            mask = pd.Series(False, index=df2.index)
            for c in text_cols:
                mask |= df2[c].astype(str).str.contains("|".join(target_terms), case=False, na=False)
            rows = df2[mask].copy()
            rows["__table_index"] = idx
            candidates.append(rows)
    if candidates:
        return pd.concat(candidates, ignore_index=True)
    return pd.DataFrame()

def guess_numeric_from_row(row):
    nums = []
    for v in row.tolist():
        if isinstance(v, (int, float)) and not pd.isna(v):
            nums.append(float(v))
        else:
            m = re.findall(r"\d+(?:\.\d+)?", str(v))
            for item in m:
                try:
                    nums.append(float(item))
                except Exception:
                    pass
    nums = [x for x in nums if x < 1000]
    return nums

def fetch_open_meteo_rain(lat, lon, forecast_hours=24, past_hours=24):
    # combine past and forecast for context
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&hourly=precipitation,rain,relative_humidity_2m,total_column_integrated_water_vapour,wind_speed_10m"
        "&past_days=2"
        f"&forecast_hours={forecast_hours}"
        f"&timezone={TZ}"
    )
    data = requests.get(url, timeout=30).json()
    hourly = data.get("hourly", {})
    if not hourly or "time" not in hourly:
        return pd.DataFrame()
    df = pd.DataFrame({
        "time": pd.to_datetime(hourly["time"]),
        "precipitation_mm": hourly.get("precipitation", []),
        "rain_mm": hourly.get("rain", []),
        "rh_pct": hourly.get("relative_humidity_2m", []),
        "tpw_kgm2": hourly.get("total_column_integrated_water_vapour", []),
        "wind_kmh": hourly.get("wind_speed_10m", []),
    })
    df["time"] = df["time"].dt.tz_localize(TZ)
    now = pd.Timestamp.now(TZ)
    start = now - pd.Timedelta(hours=past_hours)
    end = now + pd.Timedelta(hours=forecast_hours)
    return df[(df["time"] >= start) & (df["time"] <= end)].copy()

def compute_rain_indicators(df_weather):
    if df_weather.empty:
        return {
            "rain_1h": None, "rain_3h": None, "rain_6h": None, "rain_24h": None,
            "rh_now": None, "tpw_now": None, "wind_now": None
        }
    nowish = df_weather.iloc[-1]
    recent = df_weather.copy()
    out = {}
    for hrs in [1, 3, 6, 24]:
        cutoff = recent["time"].max() - pd.Timedelta(hours=hrs)
        out[f"rain_{hrs}h"] = float(recent.loc[recent["time"] > cutoff, "precipitation_mm"].fillna(0).sum())
    out["rh_now"] = float(nowish["rh_pct"]) if pd.notna(nowish["rh_pct"]) else None
    out["tpw_now"] = float(nowish["tpw_kgm2"]) if pd.notna(nowish["tpw_kgm2"]) else None
    out["wind_now"] = float(nowish["wind_kmh"]) if pd.notna(nowish["wind_kmh"]) else None
    return out

def compute_risk(lamesa_level, warning_m, alarm_m, critical_m, rain_indicators, station_level=None):
    score = 0
    reasons = []
    if lamesa_level is not None:
        if critical_m is not None and lamesa_level >= critical_m:
            score += 5; reasons.append("La Mesa level is at or above critical threshold.")
        elif alarm_m is not None and lamesa_level >= alarm_m:
            score += 4; reasons.append("La Mesa level is at or above alarm threshold.")
        elif warning_m is not None and lamesa_level >= warning_m:
            score += 2; reasons.append("La Mesa level is at or above warning threshold.")
    if station_level is not None:
        score += 2; reasons.append("A Tullahan-related station reading was detected from the official page.")
    r1 = rain_indicators.get("rain_1h")
    r3 = rain_indicators.get("rain_3h")
    r6 = rain_indicators.get("rain_6h")
    r24 = rain_indicators.get("rain_24h")
    rh = rain_indicators.get("rh_now")
    tpw = rain_indicators.get("tpw_now")
    if r1 is not None and r1 >= 15:
        score += 3; reasons.append("1-hour rainfall is intense.")
    elif r1 is not None and r1 >= 8:
        score += 2; reasons.append("1-hour rainfall is elevated.")
    if r3 is not None and r3 >= 30:
        score += 3; reasons.append("3-hour rainfall accumulation is high.")
    elif r3 is not None and r3 >= 18:
        score += 2; reasons.append("3-hour rainfall accumulation is moderate to high.")
    if r6 is not None and r6 >= 50:
        score += 3; reasons.append("6-hour rainfall accumulation is high.")
    elif r6 is not None and r6 >= 30:
        score += 2; reasons.append("6-hour rainfall accumulation is elevated.")
    if r24 is not None and r24 >= 100:
        score += 3; reasons.append("24-hour rainfall accumulation is very high.")
    elif r24 is not None and r24 >= 60:
        score += 2; reasons.append("24-hour rainfall accumulation is elevated.")
    if rh is not None and rh >= 90:
        score += 1; reasons.append("Relative humidity is very high.")
    if tpw is not None and tpw >= 60:
        score += 1; reasons.append("Atmospheric moisture is high (TPW).")
    if score >= 10:
        label = "Critical"
    elif score >= 7:
        label = "High"
    elif score >= 4:
        label = "Moderate"
    else:
        label = "Low"
    return label, score, reasons

def summarize_station_row(row):
    if row is None or row.empty:
        return None
    nums = guess_numeric_from_row(row)
    value = nums[0] if nums else None
    return value

@st.cache_data(ttl=900, show_spinner=False)
def run_pipeline(custom_lamesa_urls_text: str, custom_water_urls_text: str):
    urls_lamesa = [u.strip() for u in custom_lamesa_urls_text.splitlines() if u.strip()]
    urls_water = [u.strip() for u in custom_water_urls_text.splitlines() if u.strip()]
    result = {
        "lamesa": {"level_m": None, "warning_m": 79.0, "alarm_m": 79.3, "critical_m": 79.5, "source_url": None, "status": "No official data parsed"},
        "stations": pd.DataFrame(),
        "weather": pd.DataFrame(),
        "logs": [],
    }
    # La Mesa scrape
    for url in urls_lamesa:
        try:
            html = fetch_text(url)
            parsed = parse_lamesa_level_from_text(html)
            tables = parse_table_candidates(html)
            if parsed["level_m"] is None:
                # Try tables for rows mentioning La Mesa
                rows = extract_station_table_rows(tables, ["La Mesa", "Lamesa"])
                if not rows.empty:
                    candidate_value = summarize_station_row(rows.iloc[0])
                    if candidate_value is not None and 50 <= candidate_value <= 100:
                        parsed["level_m"] = candidate_value
            if parsed["level_m"] is not None:
                result["lamesa"] = {
                    "level_m": parsed["level_m"],
                    "warning_m": parsed["warning_m"] or 79.0,
                    "alarm_m": parsed["alarm_m"] or 79.3,
                    "critical_m": parsed["critical_m"] or 79.5,
                    "source_url": url,
                    "status": "Parsed from official page",
                }
                break
            else:
                result["logs"].append(f"No La Mesa level parsed from {url}")
        except Exception as e:
            result["logs"].append(f"Failed to read {url}: {e}")

    # Tullahan-related station scrape
    station_rows_all = []
    for url in urls_water:
        try:
            html = fetch_text(url)
            tables = parse_table_candidates(html)
            rows = extract_station_table_rows(tables, ["Tullahan", "Valenzuela", "Meycauayan", "Malinta", "Paso de Blas"])
            if not rows.empty:
                rows["source_url"] = url
                station_rows_all.append(rows)
        except Exception as e:
            result["logs"].append(f"Failed to read station page {url}: {e}")
    if station_rows_all:
        stations = pd.concat(station_rows_all, ignore_index=True)
        result["stations"] = stations
    result["weather"] = fetch_open_meteo_rain(VALENZUELA_LAT, VALENZUELA_LON)
    return result

st.title("Tullahan Downstream Flood Risk Dashboard")
st.caption("Decision-support dashboard for Valenzuela using La Mesa level, Tullahan-related official pages, and weather data.")

with st.sidebar:
    st.header("Official Sources")
    lamesa_urls_text = st.text_area(
        "La Mesa / Metro Manila monitoring URLs",
        value="\n".join(DEFAULT_SOURCES["lamesa_urls"]),
        height=120
    )
    water_urls_text = st.text_area(
        "Tullahan / water-level URLs",
        value="\n".join(DEFAULT_SOURCES["waterlevel_urls"]),
        height=90
    )
    st.header("Thresholds")
    default_warning = st.number_input("La Mesa warning (m)", value=79.00, step=0.01)
    default_alarm = st.number_input("La Mesa alarm (m)", value=79.30, step=0.01)
    default_critical = st.number_input("La Mesa critical (m)", value=79.50, step=0.01)
    st.caption("You can override defaults if the official page uses different thresholds.")
    run_now = st.button("RUN")

if not run_now:
    st.info("Paste or keep the official source URLs, then click RUN.")
    st.stop()

with st.spinner("Reading official pages and weather data..."):
    data = run_pipeline(lamesa_urls_text, water_urls_text)

lamesa = data["lamesa"]
if lamesa["warning_m"] is None:
    lamesa["warning_m"] = default_warning
if lamesa["alarm_m"] is None:
    lamesa["alarm_m"] = default_alarm
if lamesa["critical_m"] is None:
    lamesa["critical_m"] = default_critical

stations = data["stations"]
weather = data["weather"]
ind = compute_rain_indicators(weather)
station_level_guess = None
if not stations.empty:
    station_level_guess = summarize_station_row(stations.iloc[0])

risk_label, risk_score, reasons = compute_risk(
    lamesa.get("level_m"),
    lamesa.get("warning_m"),
    lamesa.get("alarm_m"),
    lamesa.get("critical_m"),
    ind,
    station_level_guess,
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Predicted downstream risk", risk_label)
c2.metric("Risk score", risk_score)
c3.metric("La Mesa level (m)", "N/A" if lamesa.get("level_m") is None else f'{lamesa["level_m"]:.2f}')
c4.metric("24h rain (mm)", "N/A" if ind["rain_24h"] is None else f'{ind["rain_24h"]:.1f}')

st.subheader("Current assessment")
status_color = {
    "Low": "🟢",
    "Moderate": "🟡",
    "High": "🟠",
    "Critical": "🔴",
}.get(risk_label, "⚪")
st.markdown(f"### {status_color} {risk_label}")
st.write(
    "This is a decision-support indicator for possible downstream flooding in Valenzuela. "
    "It is not a direct measured river level and should not replace official warnings or closures."
)

colA, colB = st.columns([1,1])
with colA:
    st.markdown("**La Mesa status**")
    st.write(lamesa["status"])
    st.write(f"Source: {lamesa.get('source_url') or 'Not parsed'}")
    st.write(f"Thresholds - warning: {lamesa['warning_m']:.2f}, alarm: {lamesa['alarm_m']:.2f}, critical: {lamesa['critical_m']:.2f}")
with colB:
    st.markdown("**Weather indicators (Valenzuela)**")
    st.write(f"Rain 1h: {ind['rain_1h']:.1f} mm" if ind["rain_1h"] is not None else "Rain 1h: N/A")
    st.write(f"Rain 3h: {ind['rain_3h']:.1f} mm" if ind["rain_3h"] is not None else "Rain 3h: N/A")
    st.write(f"Rain 6h: {ind['rain_6h']:.1f} mm" if ind["rain_6h"] is not None else "Rain 6h: N/A")
    st.write(f"RH now: {ind['rh_now']:.0f} %" if ind["rh_now"] is not None else "RH now: N/A")
    st.write(f"TPW now: {ind['tpw_now']:.1f} kg/m²" if ind["tpw_now"] is not None else "TPW now: N/A")

st.subheader("Why the model rated it this way")
if reasons:
    for r in reasons:
        st.write(f"- {r}")
else:
    st.write("No strong triggers were detected from the currently parsed inputs.")

st.subheader("La Mesa gauge visualization")
if lamesa.get("level_m") is not None:
    fig, ax = plt.subplots(figsize=(10, 1.8))
    max_y = max(lamesa["critical_m"] + 0.4, lamesa["level_m"] + 0.2)
    ax.set_xlim(0, max_y)
    ax.set_ylim(0, 1)
    ax.axvline(lamesa["warning_m"], 0, 1, linestyle="--", linewidth=2, label="Warning")
    ax.axvline(lamesa["alarm_m"], 0, 1, linestyle="-.", linewidth=2, label="Alarm")
    ax.axvline(lamesa["critical_m"], 0, 1, linestyle=":", linewidth=2, label="Critical")
    ax.scatter([lamesa["level_m"]], [0.5], s=180, zorder=3)
    ax.text(lamesa["level_m"], 0.63, f'{lamesa["level_m"]:.2f} m', ha="center")
    ax.set_yticks([])
    ax.set_xlabel("Water level (m)")
    ax.legend(loc="upper left", ncols=4)
    st.pyplot(fig, use_container_width=True)

st.subheader("Weather timeline for Valenzuela")
if weather.empty:
    st.warning("No weather timeline returned by Open-Meteo.")
else:
    fig2, ax2 = plt.subplots(figsize=(12, 4))
    ax2.plot(weather["time"], weather["precipitation_mm"], label="Precipitation (mm/h)", linewidth=2)
    ax2.plot(weather["time"], weather["rh_pct"], label="RH (%)", linewidth=1.5)
    ax2.set_ylabel("Precipitation / RH")
    ax2.set_xlabel("Time")
    ax2.legend(loc="upper left")
    st.pyplot(fig2, use_container_width=True)

    st.dataframe(weather.tail(72), use_container_width=True, hide_index=True)

st.subheader("Tullahan-related rows parsed from official pages")
if stations.empty:
    st.info("No Tullahan-related station row was reliably parsed from the configured official pages on this run.")
else:
    st.dataframe(stations, use_container_width=True, hide_index=True)

st.subheader("Run log")
if data["logs"]:
    for line in data["logs"]:
        st.write(f"- {line}")
else:
    st.write("No parsing errors logged.")

st.subheader("Notes")
st.write(
    "Recommended next upgrade: calibrate this model using historical La Mesa levels, Tullahan station levels, "
    "and observed flooding in Valenzuela so the score can be converted into a more evidence-based downstream prediction."
)
