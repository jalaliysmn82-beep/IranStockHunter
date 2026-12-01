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
