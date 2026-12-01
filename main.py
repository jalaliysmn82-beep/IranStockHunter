import asyncio
import json
import csv
import shutil
from datetime import datetime

import streamlit as st
import pandas as pd
import plotly.express as px

from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters


# ===================== CONFIG =====================
# Streamlit Cloud installs the server package from pyproject.toml.
# The executable is provided by the iran-brokers-mcp package.
SERVER_COMMAND = shutil.which("iran-brokers-mcp") or "iran-brokers-mcp"

COLUMNS = [
    "Symbol", "ClosingPriceToday", "LastPriceChangePercent",
    "TradeCapital", "TradeQuantity", "MaximumCashFlow",
    "CustomerPowerByFormula", "SuspiciousValue",
    "FloatingStocksPercent", "ReturnOf7DaysAgo",
    "ReturnOf30DaysAgo", "ema20", "ema100", "ema200",
    "rsi14", "adx14", "IndicatorAction"
]
SORT_COLUMNS = [
    "TradeCapital", "MaximumCashFlow", "CustomerPowerByFormula",
    "TradeQuantity", "ReturnOf7DaysAgo", "ReturnOf30DaysAgo"
]


# ===================== DATA / SCORING =====================
def number(value):
    try:
        if value is None:
            return 0.0
        return float(value)
    except (ValueError, TypeError):
        return 0.0


def parse_result(result):
    for item in result.content:
        if item.type == "text":
            obj = json.loads(item.text)
            if isinstance(obj, dict):
                return obj.get("rows", obj.get("data", [])), obj.get("matching", 0)
            if isinstance(obj, list):
                return obj, len(obj)
    return [], 0


def percentile_scores(values):
    n = len(values)
    if n <= 1:
        return [50.0] * n
    order = sorted(enumerate(values), key=lambda x: x[1])
    out = [0.0] * n
    for rank, (idx, _) in enumerate(order):
        out[idx] = rank / (n - 1) * 100
    return out


def calculate_scores(rows):
    if not rows:
        return []

    money = [number(r.get("MaximumCashFlow")) for r in rows]
    buyer = [number(r.get("CustomerPowerByFormula")) for r in rows]
    liquidity = [number(r.get("TradeCapital")) for r in rows]
    momentum = [
        (number(r.get("ReturnOf7DaysAgo")) + number(r.get("ReturnOf30DaysAgo"))) / 2
        for r in rows
    ]
    trend = [
        number(r.get("IndicatorAction")) * 10 + number(r.get("adx14"))
        for r in rows
    ]

    money_pct = percentile_scores(money)
    buyer_pct = percentile_scores(buyer)
    liquidity_pct = percentile_scores(liquidity)
    momentum_pct = percentile_scores(momentum)
    trend_pct = percentile_scores(trend)

    scored = []
    for i, row in enumerate(rows):
        rsi = number(row.get("rsi14"))
        adx = number(row.get("adx14"))
        cash = number(row.get("MaximumCashFlow"))
        power = number(row.get("CustomerPowerByFormula"))
        action = number(row.get("IndicatorAction"))

        if 50 <= rsi <= 70:
            rsi_score = 100
        elif 45 <= rsi < 50:
            rsi_score = 75
        elif 70 < rsi <= 75:
            rsi_score = 70
        elif 40 <= rsi < 45:
            rsi_score = 50
        elif 75 < rsi <= 80:
            rsi_score = 40
        else:
            rsi_score = 20

        if adx >= 25:
            rsi_score = min(100, rsi_score + 10)

        money_score = money_pct[i] if cash > 0 else 0
        buyer_score = buyer_pct[i] * (0.3 if power < 1 else 0.5 if power > 10 else 1)
        trend_score = trend_pct[i] * (0.3 if action < 0 else 1)

        score = (
            money_score * .25
            + buyer_score * .20
            + trend_score * .20
            + momentum_pct[i] * .15
            + liquidity_pct[i] * .10
            + rsi_score * .10
        )

        item = dict(row)
        item.update({
            "Score": round(score, 2),
            "MoneyScore": round(money_score, 1),
            "BuyerScore": round(buyer_score, 1),
            "TrendScore": round(trend_score, 1),
            "MomentumScore": round(momentum_pct[i], 1),
            "LiquidityScore": round(liquidity_pct[i], 1),
            "RSIScore": round(rsi_score, 1),
        })
        scored.append(item)

    return sorted(scored, key=lambda x: x["Score"], reverse=True)


async def fetch_market():
    params = StdioServerParameters(
        command=SERVER_COMMAND,
        args=[],
        stderr="inherit",
    )

    collected = {}
    total_matching = 0
    sort_errors = []

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            for sort_name in SORT_COLUMNS:
                try:
                    result = await session.call_tool(
                        "br_screener",
                        arguments={
                            "kind": "stock",
                            "sort": sort_name,
                            "limit": 1000,
                            "columns": COLUMNS,
                        },
                    )

                    batch, matching = parse_result(result)
                    total_matching = max(
                        total_matching,
                        int(matching or 0)
                    )

                    for row in batch:
                        symbol = row.get("Symbol")
                        if not symbol:
                            continue

                        merged = dict(collected.get(symbol, {}))
                        for key, value in row.items():
                            if value is not None:
                                merged[key] = value

                        collected[symbol] = merged

                except Exception as exc:
                    sort_errors.append(f"{sort_name}: {exc}")

    rows = list(collected.values())
    scored = calculate_scores(rows)

    candidates = [
        r for r in scored
        if number(r.get("MaximumCashFlow")) > 0
        and number(r.get("CustomerPowerByFormula")) >= 1
        and 45 <= number(r.get("rsi14")) <= 78
        and number(r.get("IndicatorAction")) >= 0
        and number(r.get("Score")) >= 60
    ]

    fetch_market.last_sort_errors = sort_errors

    return scored, candidates, total_matching

# ===================== DISPLAY HELPERS =====================
def rial_to_toman_billion(value):
    # Rial -> Toman -> billion Toman
    return number(value) / 10 / 1_000_000_000


def make_display(df):
    if df.empty:
        return df
    out = df.copy()
    out["ورود پول (میلیارد تومان)"] = out["MaximumCashFlow"].apply(rial_to_toman_billion)
    out["ارزش معاملات (میلیارد تومان)"] = out["TradeCapital"].apply(rial_to_toman_billion)
    out["قیمت پایانی"] = out["ClosingPriceToday"]
    out["درصد امروز"] = out["LastPriceChangePercent"]
    out["قدرت خریدار"] = out["CustomerPowerByFormula"]
    out["RSI"] = out["rsi14"]
    out["ADX"] = out["adx14"]
    out["بازده ۷ روز"] = out["ReturnOf7DaysAgo"]
    out["بازده ۳۰ روز"] = out["ReturnOf30DaysAgo"]
    out["امتیاز الگوریتم"] = out["Score"]
    out["نماد"] = out["Symbol"]
    display_cols = [
        "نماد", "امتیاز الگوریتم", "قیمت پایانی", "درصد امروز",
        "ورود پول (میلیارد تومان)", "قدرت خریدار", "RSI", "ADX",
        "بازده ۷ روز", "بازده ۳۰ روز",
        "ارزش معاملات (میلیارد تومان)"
    ]
    return out[display_cols]


# ===================== PAGE CONFIG / STYLE =====================
st.set_page_config(
    page_title="IranStockHunter",
    page_icon="🎯",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Vazirmatn:wght@300;400;500;600;700&display=swap');
html, body, [class*="css"], [class*="st-"] {
    font-family: 'Vazirmatn', sans-serif !important;
}
.stApp { background:#0b1120; color:#e5e7eb; }
section[data-testid="stSidebar"] { background:#111827; }
.metric-card {
    background:linear-gradient(135deg,#172033,#1c2940);
    border:1px solid #293650; border-radius:14px;
    padding:17px; text-align:center;
}
.metric-title {color:#9ca3af;font-size:14px;}
.metric-value {color:#f9fafb;font-size:27px;font-weight:bold;margin-top:8px;}
h1,h2,h3 {color:#f8fafc !important;}
.stButton>button {
    background:linear-gradient(90deg,#0d9488,#14b8a6);
    color:white;border:none;border-radius:9px;font-weight:bold;height:45px;width:100%;
}
.stButton>button:hover {background:#0f766e;color:white;}
</style>
""", unsafe_allow_html=True)


# ===================== STATE =====================
if "scored" not in st.session_state:
    st.session_state.scored = []
if "candidates" not in st.session_state:
    st.session_state.candidates = []
if "matching" not in st.session_state:
    st.session_state.matching = 0
if "scanned_at" not in st.session_state:
    st.session_state.scanned_at = None
if "scan_error" not in st.session_state:
    st.session_state.scan_error = None


# ===================== SIDEBAR =====================
st.sidebar.markdown("# 🎯 IranStockHunter")
st.sidebar.caption("سامانه هوشمند غربالگری سهام")
page = st.sidebar.radio("صفحات برنامه", ["📊 داشبورد", "🔎 اسکن بازار", "⭐ واچ‌لیست", "⚙️ تنظیمات الگوریتم"])
st.sidebar.divider()
st.sidebar.markdown("### فیلتر نتایج")
min_power = st.sidebar.slider("حداقل قدرت خریدار", 0.0, 20.0, 1.0, 0.1)
max_rsi = st.sidebar.slider("حداکثر RSI", 40, 100, 78)
min_money_billion = st.sidebar.slider("حداقل ورود پول (میلیارد تومان)", 0, 500, 0)
min_score = st.sidebar.slider("حداقل امتیاز الگوریتم", 0, 100, 60)

# ===================== HEADER =====================
st.title("🎯 شکارچی هوشمند بورس ایران")
st.caption("Iran Stock Hunter | غربالگری و تحلیل فرصت‌های احتمالی نوسان‌گیری")
if st.session_state.scanned_at:
    st.caption(f"آخرین اسکن موفق: {st.session_state.scanned_at}")
else:
    st.caption("هنوز اسکن زنده انجام نشده است.")

# ===================== SCAN =====================
scan_col, info_col = st.columns([1, 3])
with scan_col:
    scan_clicked = st.button("🔎 اسکن زنده بازار", type="primary")
with info_col:
    st.info("این برنامه فقط داده را می‌خواند و غربالگری می‌کند؛ هیچ سفارش خرید یا فروشی ارسال نمی‌کند.")

if scan_clicked:
    try:
        with st.spinner("در حال اتصال به منبع داده و اسکن نمادها... لطفاً صبر کنید"):
            scored, candidates, matching = asyncio.run(fetch_market())
        st.session_state.scored = scored
        st.session_state.candidates = candidates
        st.session_state.matching = matching
        st.session_state.scanned_at = datetime.now().strftime("%Y/%m/%d - %H:%M:%S")
        st.session_state.scan_error = None
        # Export latest scan files
        if scored:
            pd.DataFrame(scored).to_csv("stock_scores.csv", index=False, encoding="utf-8-sig")
        if candidates:
            pd.DataFrame(candidates).to_csv("swing_candidates.csv", index=False, encoding="utf-8-sig")
        st.success("اسکن با موفقیت انجام شد و فایل‌های CSV ذخیره شدند.")
    except Exception as exc:
        st.session_state.scan_error = str(exc)
        st.error("اسکن ناموفق بود. متن خطا:")
        st.exception(exc)

if st.session_state.scan_error:
    st.warning("خطای آخر اسکن: " + st.session_state.scan_error)

# ===================== FILTER =====================
all_scored = st.session_state.scored
if all_scored:
    filtered = [
        r for r in all_scored
        if number(r.get("CustomerPowerByFormula")) >= min_power
        and number(r.get("rsi14")) <= max_rsi
        and rial_to_toman_billion(r.get("MaximumCashFlow")) >= min_money_billion
        and number(r.get("Score")) >= min_score
    ]
    filtered.sort(key=lambda x: number(x.get("Score")), reverse=True)
else:
    filtered = []

# ===================== METRICS =====================
m1, m2, m3, m4 = st.columns(4)
with m1:
    st.markdown(f'<div class="metric-card"><div class="metric-title">نمادهای دریافت‌شده</div><div class="metric-value">{len(all_scored):,}</div><div>از حدود {st.session_state.matching:,} نماد</div></div>', unsafe_allow_html=True)
with m2:
    st.markdown(f'<div class="metric-card"><div class="metric-title">کاندیدهای اولیه</div><div class="metric-value">{len(st.session_state.candidates):,}</div><div>فیلتر اولیه الگوریتم</div></div>', unsafe_allow_html=True)
with m3:
    best_score = max([number(x.get("Score")) for x in filtered], default=0)
    st.markdown(f'<div class="metric-card"><div class="metric-title">بالاترین امتیاز در نتایج</div><div class="metric-value">{best_score:.1f}/100</div><div>پس از فیلترهای کناری</div></div>', unsafe_allow_html=True)
with m4:
    status = "متصل پس از اسکن" if st.session_state.scanned_at else "منتظر اسکن"
    st.markdown(f'<div class="metric-card"><div class="metric-title">وضعیت داده</div><div class="metric-value" style="font-size:20px">{status}</div><div>اتصال فقط خواندنی</div></div>', unsafe_allow_html=True)

st.write("")

# ===================== TABLE =====================
st.subheader("🏆 برترین فرصت‌های غربال‌شده")
if filtered:
    display_df = make_display(pd.DataFrame(filtered))
    st.dataframe(
        display_df,
        use_container_width=True,
        hide_index=True,
        height=430,
        column_config={
            "امتیاز الگوریتم": st.column_config.ProgressColumn("امتیاز الگوریتم", min_value=0, max_value=100, format="%.2f"),
            "درصد امروز": st.column_config.NumberColumn(format="%.2f%%"),
            "بازده ۷ روز": st.column_config.NumberColumn(format="%.2f%%"),
            "بازده ۳۰ روز": st.column_config.NumberColumn(format="%.2f%%"),
            "قدرت خریدار": st.column_config.NumberColumn(format="%.2f"),
            "RSI": st.column_config.NumberColumn(format="%.2f"),
            "ADX": st.column_config.NumberColumn(format="%.2f"),
            "ورود پول (میلیارد تومان)": st.column_config.NumberColumn(format="%.2f"),
            "ارزش معاملات (میلیارد تومان)": st.column_config.NumberColumn(format="%.2f"),
        }
    )
    # Download currently filtered table
    csv_bytes = display_df.to_csv(index=False).encode("utf-8-sig")
    st.download_button("⬇️ دانلود نتایج فیلترشده CSV", csv_bytes, "filtered_stock_results.csv", "text/csv")
else:
    st.warning("هنوز داده‌ای نداریم. ابتدا روی «اسکن زنده بازار» کلیک کنید یا فیلترها را پس از اسکن تغییر دهید.")

# ===================== CHARTS =====================
if filtered:
    chart_left, chart_right = st.columns(2)
    chart_data = make_display(pd.DataFrame(filtered))
    with chart_left:
        st.subheader("رتبه‌بندی ۱۰ نماد برتر")
        fig = px.bar(chart_data.head(10), x="نماد", y="امتیاز الگوریتم", text="امتیاز الگوریتم")
        fig.update_layout(template="plotly_dark", paper_bgcolor="#0b1120", plot_bgcolor="#0b1120", height=350)
        st.plotly_chart(fig, use_container_width=True)
    with chart_right:
        st.subheader("قدرت خریدار در برابر RSI")
        fig2 = px.scatter(
            chart_data, x="RSI", y="قدرت خریدار",
            size="ورود پول (میلیارد تومان)", color="امتیاز الگوریتم",
            hover_name="نماد"
        )
        fig2.update_layout(template="plotly_dark", paper_bgcolor="#0b1120", plot_bgcolor="#0b1120", height=350)
        st.plotly_chart(fig2, use_container_width=True)

# ===================== CANDIDATES =====================
st.subheader("⭐ کاندیدهای فیلتر اولیه")
if st.session_state.candidates:
    cand_df = make_display(pd.DataFrame(st.session_state.candidates))
    st.dataframe(cand_df, use_container_width=True, hide_index=True, height=300)
    st.download_button(
        "⬇️ دانلود کاندیدهای اولیه CSV",
        cand_df.to_csv(index=False).encode("utf-8-sig"),
        "swing_candidates.csv",
        "text/csv",
    )
else:
    st.caption("پس از اسکن زنده، کاندیدهای اولیه در این قسمت نمایش داده می‌شوند.")

# ===================== ALGORITHM INFO =====================
with st.expander("ℹ️ وزن‌ها و منطق امتیاز الگوریتم"):
    st.markdown("""
    - ورود پول حقیقی: **۲۵٪**
    - قدرت خریدار: **۲۰٪**
    - روند و شاخص روند: **۲۰٪**
    - مومنتوم بازده ۷ و ۳۰ روز: **۱۵٪**
    - نقدشوندگی/ارزش معاملات: **۱۰٪**
    - RSI: **۱۰٪**

    امتیازها فعلاً آزمایشی و مبتنی بر رتبه نسبی داده‌های جمع‌آوری‌شده هستند.
    فیلتر اولیه کاندیدها: ورود پول مثبت، قدرت خریدار حداقل ۱، RSI بین ۴۵ تا ۷۸،
    IndicatorAction غیرمنفی و امتیاز حداقل ۶۰.
    این نتایج سیگنال قطعی خرید نیستند و باید با بک‌تست و بررسی نمودار اعتبارسنجی شوند.
    """)

