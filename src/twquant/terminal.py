"""Taiwan-equity research UI. All public panels read official stored data only."""
from __future__ import annotations

from html import escape
import math

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from twquant.technicals import bands_and_oscillators, screen_filter

RED, GREEN, MINT, MUTED, PANEL = "#FF6B7F", "#43D9A4", "#76ECD6", "#A3B2CA", "#111A2B"
SOURCES = ("TWSE/OpenAPI", "TPEX/OpenAPI")
CSS = """
<style>
.stApp {background:radial-gradient(ellipse at 81% -8%, #143044 0, #090e19 39%, #090e19 100%);}
header[data-testid=stHeader] {background:#090e19ed;}
[data-testid=stMainBlockContainer] {max-width:1410px; padding:3.45rem clamp(.9rem,3vw,3rem) 3rem;}
[data-testid=stSidebar] {background:#0D1525;border-right:1px solid #23334B;}
[data-testid=stSidebar] label {line-height:1.45;}
[data-testid=stHorizontalBlock] {gap:1rem;}
[data-testid=stMetric] {background:#111A2B;border:1px solid #263650;border-radius:14px;padding:14px 16px;}
[data-testid=stMetricValue] {font-size:1.45rem;font-variant-numeric:tabular-nums;}
[data-testid=stCaptionContainer] {color:#AAB8CF;}
.tq-brand {display:flex;gap:10px;align-items:center;margin:1rem 0 1.45rem;}
.tq-mark {display:grid;place-items:center;width:34px;height:34px;background:#79EFD8;color:#0A1920;border-radius:9px;font-weight:900;font-size:.94rem;flex-shrink:0;}
.tq-brand strong {display:block;font-size:.9rem;letter-spacing:.035em;}
.tq-brand small {color:#8CA0BD;font-size:.67rem;letter-spacing:.1em;}
.tq-hero {position:relative;overflow:hidden;border:1px solid #28435D;border-radius:22px;background:linear-gradient(116deg,#122840,#101A2D 63%,#182A3C);padding:clamp(20px,4vw,44px);margin:0 0 .45rem;}
.tq-hero:after {content:"";position:absolute;width:320px;height:320px;border-radius:50%;right:-70px;top:-190px;background:#75ebd629;box-shadow:0 0 110px #75ebd63e;pointer-events:none;}
.tq-label {font-size:.71rem;font-weight:750;letter-spacing:.15em;color:#82E8D7;display:flex;align-items:center;gap:9px;}
.tq-dot {display:inline-block;width:7px;height:7px;border-radius:50%;background:#79EFD8;}
.tq-hero h1 {font-size:clamp(1.55rem,4vw,2.85rem);line-height:1.13;color:#F5F8FE;padding:.44rem 0;margin:0;letter-spacing:-.035em;}
.tq-hero p {margin:.25rem 0 0;color:#B7C7DB;max-width:52rem;font-size:.93rem;line-height:1.6;}
.tq-pills {display:flex;gap:7px;flex-wrap:wrap;margin-top:14px;}
.tq-pill {border:1px solid #36516A;border-radius:7px;background:#0B1727;padding:4px 8px;color:#B9D0E1;font-size:.75rem;}
.tq-results {font-size:.83rem;color:#AEC0D8;margin:.25rem 0 .45rem;}
@media(max-width:640px) {
  [data-testid=stMainBlockContainer] {padding-top:3rem;}
  [data-testid=stHorizontalBlock] {gap:.5rem;}
  [data-testid=stMetric] {padding:10px 12px;}
  [data-testid=stMetricValue] {font-size:1.2rem;}
}
</style>
"""


def shell():
    st.markdown(CSS, unsafe_allow_html=True)
    st.sidebar.markdown(
        '<div class="tq-brand"><span class="tq-mark">Q</span><div><strong>台股量化實驗室</strong>'
        '<small>TW QUANT LAB</small></div></div>', unsafe_allow_html=True,
    )


def hero(label: str, title: str, text: str, pills=()):
    tags = "".join(f'<span class="tq-pill">{escape(str(v))}</span>' for v in pills)
    st.markdown(
        '<section class="tq-hero"><div class="tq-label"><span class="tq-dot"></span>'
        f'{escape(label)}</div><h1>{escape(title)}</h1><p>{escape(text)}</p>'
        f'<div class="tq-pills">{tags}</div></section>', unsafe_allow_html=True,
    )


def market_rows(db) -> tuple[pd.DataFrame, dict[str, str]]:
    """Current per-market quotes; return only when the previous market session exists."""
    sql = """WITH sessions AS (
        SELECT source, trade_date, ROW_NUMBER() OVER(PARTITION BY source ORDER BY trade_date DESC) AS n
        FROM (SELECT DISTINCT source, trade_date FROM prices WHERE source IN (?,?))
    )
    SELECT cur.code AS code, COALESCE(sec.name,cur.code) AS name, cur.source, cur.trade_date,
           cur.close, cur.volume_shares, cur.turnover_twd, prev.close AS prev_close,
           ps.trade_date AS prev_date
    FROM prices cur
    JOIN sessions cs ON cs.source=cur.source AND cs.trade_date=cur.trade_date AND cs.n=1
    LEFT JOIN sessions ps ON ps.source=cur.source AND ps.n=2
    LEFT JOIN prices prev ON prev.code=cur.code AND prev.source=cur.source AND prev.trade_date=ps.trade_date
    LEFT JOIN securities sec ON sec.code=cur.code AND sec.source=cur.source
    WHERE cur.source IN (?,?) AND cur.close IS NOT NULL
    ORDER BY cur.code"""
    rows = pd.read_sql_query(sql, db, params=SOURCES + SOURCES)
    rows["market"] = rows.source.map({SOURCES[0]: "上市", SOURCES[1]: "上櫃"})
    rows["change"] = ((rows.close / rows.prev_close.where(rows.prev_close.gt(0))) - 1) * 100
    # Never call a multi-session move a daily change. Show the actual reference date, and
    # blank out conspicuously stale reference dates rather than fabricate a prior close.
    gap = (pd.to_datetime(rows.trade_date) - pd.to_datetime(rows.prev_date)).dt.days
    rows.loc[~gap.between(1, 7), "change"] = float("nan")
    dates = {r.market: r.trade_date for r in rows[["market", "trade_date"]].drop_duplicates().itertuples()}
    return rows, dates


def select_market(rows, market="全部", query="", direction="全部", min_turnover=0, min_price=0.0, max_price=0.0):
    sub = rows
    if market != "全部":
        sub = sub[sub.market.eq(market)]
    query = query.strip()
    if query:
        sub = sub[sub.code.str.contains(query, case=False, regex=False) | sub.name.str.contains(query, case=False, regex=False)]
    if direction == "上漲":
        sub = sub[sub.change.gt(0)]
    elif direction == "下跌":
        sub = sub[sub.change.lt(0)]
    elif direction == "持平":
        sub = sub[sub.change.eq(0)]
    if min_turnover > 0:
        sub = sub[sub.turnover_twd.ge(min_turnover * 100_000_000)]
    if min_price > 0:
        sub = sub[sub.close.ge(min_price)]
    if max_price > 0:
        sub = sub[sub.close.le(max_price)]
    return sub


def symbols(rows):
    return dict(zip(rows.code, rows.name))


def goto_stock(code):
    st.session_state["qt_symbol"] = code
    st.session_state["qt_nav"] = "個股研究"


def goto_page(page):
    st.session_state["qt_nav"] = page


def watch_add(code):
    watch = st.session_state.setdefault("qt_watch", [])
    if code not in watch and len(watch) < 30:
        st.session_state["qt_watch"] = watch + [code]


def plot(fig, height=380):
    fig.update_layout(template="plotly_dark", paper_bgcolor=PANEL, plot_bgcolor=PANEL, height=height,
                      margin=dict(l=42, r=36, t=26, b=29), font=dict(color="#C5D2E7", size=12),
                      legend=dict(orientation="h", yanchor="bottom", y=1, x=0),
                      hoverlabel=dict(bgcolor="#182642"))
    fig.update_xaxes(gridcolor="#203049", zerolinecolor="#283955")
    fig.update_yaxes(gridcolor="#203049", zerolinecolor="#283955")
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False, "scrollZoom": False})


def _quote_table(rows, *, select=False, key="quotes"):
    if rows.empty:
        st.info("沒有符合條件的資料。請調整篩選，或稍後再確認官方資料。")
        return
    extras = [c for c in ("rsi14","ret20","volume_ratio") if c in rows]
    table = rows.assign(成交額億元=rows.turnover_twd / 100_000_000)[
        ["code", "name", "market", "close", "change", "成交額億元"] + extras + ["trade_date", "prev_date"]
    ].rename(columns={"code":"代號","name":"名稱","market":"市場","close":"收盤",
                      "change":"漲跌 %","trade_date":"行情日","prev_date":"比較基準日",
                      "rsi14":"RSI 14","ret20":"近 20 筆 %","volume_ratio":"量比"})
    config = {
        "收盤": st.column_config.NumberColumn("收盤", format="%.2f"),
        "漲跌 %": st.column_config.NumberColumn("漲跌 %", format="%.2f%%",
                                               help="與該市場上一個已保存的交易日比較；缺日時不等於單日報酬。"),
        "成交額億元": st.column_config.NumberColumn("成交額（億元）", format="%.2f"),
        "RSI 14": st.column_config.NumberColumn("RSI 14", format="%.1f"),
        "近 20 筆 %": st.column_config.NumberColumn("較 20 筆前 %", format="%.2f%%"),
        "量比": st.column_config.NumberColumn("成交量倍數", format="%.2f", help="本筆成交量 ÷ 前 20 筆平均。"),
    }
    if select:
        event = st.dataframe(table, key=key, on_select="rerun", selection_mode="single-row",
                             hide_index=True, width="stretch", height=min(361, max(112, 70+35*len(table))), column_config=config)
        if len(table)==1 or (event.selection.rows and event.selection.rows[0]<len(table)):
            code = str(table.iloc[0 if len(table)==1 else event.selection.rows[0]]["代號"])
            st.button(f"查看 {code} 個股", on_click=goto_stock, args=(code,), type="primary", key=key+"_detail")
    else:
        st.dataframe(table, hide_index=True, width="stretch", column_config=config)
    return table


def csv_bytes(table):
    safe = table.copy()
    for name in safe.select_dtypes(include=["object", "string"]).columns:
        safe[name] = safe[name].map(lambda x: "'" + x if isinstance(x, str) and x.startswith(("=", "+", "-", "@", "\t", "\r")) else x)
    return safe.to_csv(index=False).encode("utf-8-sig")


def overview(rows, dates, db):
    hero("MARKET PULSE", "台股盤後工作台", "先看市場強弱與成交熱度，再縮小清單、打開個股或執行回測。",
         [f"上市 {dates.get('上市','待更新')}", f"上櫃 {dates.get('上櫃','待更新')}", "官方盤後資料 · 非即時"])
    nav = st.columns(3)
    for col, label, page in zip(nav, ("開啟選股篩選","查看 2330","進入回測"), ("選股篩選","個股研究","策略回測")):
        if page == "個股研究":
            col.button(label, width="stretch", on_click=goto_stock, args=("2330",), disabled="2330" not in symbols(rows))
        else:
            col.button(label, width="stretch", on_click=goto_page, args=(page,))
    if rows.empty:
        st.info("行情尚未匯入。")
    else:
        cols = st.columns(2)
        for col, market in zip(cols, ("上市","上櫃")):
            q = rows[rows.market.eq(market)]
            positive, negative, flat = (int(q.change.gt(0).sum()),int(q.change.lt(0).sum()),int(q.change.eq(0).sum()))
            with col:
                st.metric(f"{market}｜有收盤價標的", f"{len(q):,}",
                          f"漲 {positive}  ·  跌 {negative}  ·  平 {flat}", delta_color="off")
        if dates.get("上市") != dates.get("上櫃"):
            st.caption("上市、上櫃資料日不同，市場廣度及排行分開呈現。")
        st.subheader("成交額排行")
        for tab, market in zip(st.tabs(["上市", "上櫃"]), ("上市", "上櫃")):
            with tab:
                q = rows[rows.market.eq(market)].nlargest(8,"turnover_twd")
                _quote_table(q, select=True, key="qt_hot_"+market)
    with st.expander("資料涵蓋範圍與回測限制"):
        coverage = []
        for label, table, period in (("月營收","monthly_revenue","period_end"),
                                     ("季財報","quarterly_financials","period_end"),
                                     ("三大法人","institutional_flows","trade_date"),
                                     ("融資融券","margin_balances","trade_date")):
            r = db.execute(f"SELECT max({period}),COUNT(*) FROM {table} WHERE source NOT LIKE 'FinMind/%'").fetchone()
            coverage.append({"資料集":label,"最近期間":r[0] or "待更新","資料列":r[1]})
        st.dataframe(coverage, hide_index=True)
        st.caption("涵蓋區間依保存的交易日而異；漲跌幅比較上一個已保存交易日。缺少未還原價調整、歷史下市與可成交旗標時，不應視為嚴格回測。")


def screener(rows, stats_loader=None):
    hero("MARKET SCREENER", "選股篩選器", "用同一張可排序的表比較收盤、漲跌與成交額，找到標的後直接打開個股。", ["依市場、代號、名稱篩選","匯出 CSV"])
    a,b,c = st.columns([2,1,1])
    query = a.text_input("搜尋代號或名稱", placeholder="例如：2330、台積電、華碩")
    market = b.selectbox("市場", ["全部","上市","上櫃"])
    direction = c.selectbox("漲跌方向", ["全部","上漲","下跌","持平"])
    with st.expander("價格與成交額條件"):
        a,b,c = st.columns(3)
        min_price = a.number_input("最低收盤價（元）", min_value=0.0, value=0.0)
        max_price = b.number_input("最高收盤價（元，0 不限）", min_value=0.0, value=0.0)
        min_turn = c.number_input("最低成交額（億元）", min_value=0.0, value=0.0, step=0.1)
    if max_price and max_price < min_price:
        st.warning("最高收盤價不可低於最低收盤價。")
        return
    q = select_market(rows, market, query, direction, min_turn, min_price, max_price)
    technical = st.toggle("啟用技術面篩選", value=False)
    if technical and stats_loader is not None:
        with st.expander("技術面條件", expanded=True):
            t,u,v=st.columns([2,2,1])
            preset=t.selectbox("條件",["不限","收盤高於 MA20","創近 20 筆收盤新高","RSI ≤ 30","RSI ≥ 70"])
            lo,hi=u.slider("RSI 14 範圍",0,100,(0,100))
            vol=v.number_input("最低成交量倍數",min_value=0.0,step=0.1)
            st.caption("以已保存資料筆數計算；呈現原始價格的條件，不是買賣訊號。資料不足者不符合指定條件。")
        q = q.merge(stats_loader(),on=["source","code","trade_date"],how="left",validate="one_to_one")
        q = screen_filter(q,preset,lo,hi,vol)
    options=["成交額由高到低","漲幅由高到低","跌幅由大到小","代號"]
    if "rsi14" in q:
        options+=["20 筆漲幅","成交量倍數","RSI 由低到高"]
    by = st.selectbox("預設排序", options)
    field, asc = {"成交額由高到低":("turnover_twd",False),"漲幅由高到低":("change",False),
                  "跌幅由大到小":("change",True),"代號":("code",True),
                  "20 筆漲幅":("ret20",False),"成交量倍數":("volume_ratio",False),"RSI 由低到高":("rsi14",True)}[by]
    q = q.sort_values([field,"code"] if field!="code" else ["code"], ascending=[asc,True] if field!="code" else [asc])
    st.markdown(f'<div class="tq-results">符合條件：{len(q):,} 檔</div>', unsafe_allow_html=True)
    t = _quote_table(q, select=True, key="qt_screen")
    if t is not None:
        st.download_button("下載篩選結果 CSV", csv_bytes(t), "twquant-screener.csv", "text/csv")
    st.caption("跨市場時各自採最近保存行情，比較基準日見表。")


def chart_frame(frame, days, lines):
    f = frame.sort_values("date").copy()
    for period in lines:
        f[f"MA{period}"] = f.close.rolling(period).mean()
    return f.tail(days) if days else f


def stock(db, rows):
    hero("STOCK WORKSPACE", "個股研究", "同頁查看價格、量能、財報與籌碼。換股或調整均線，不用離開圖表。", ["原始未還原價","成交量以股計"])
    names = symbols(rows)
    if not names:
        st.info("目前沒有官方行情。")
        return
    if st.session_state.get("qt_symbol") not in names:
        st.session_state["qt_symbol"] = "2330" if "2330" in names else next(iter(names))
    a,b = st.columns([4,1], vertical_alignment="bottom")
    code = a.selectbox("搜尋股票代號或名稱", list(names), format_func=lambda c:f"{c} · {names[c]}", key="qt_symbol")
    watch = st.session_state.get("qt_watch", [])
    b.button("已在自選" if code in watch else "＋加入自選", on_click=watch_add, args=(code,),
             disabled=code in watch or len(watch)>=30, width="stretch")
    p = pd.read_sql_query("""SELECT trade_date AS date, open, high, low, close, volume_shares
                              FROM prices WHERE code=? AND source IN (?,?) ORDER BY trade_date""", db,
                          params=(code,)+SOURCES)
    if p.empty:
        st.info("該標的沒有行情。")
        return
    quote = rows[rows.code.eq(code)].iloc[0]
    c = st.columns(4)
    for col, label, val in zip(c, ("收盤價", "較比較基準", "成交量（股）", "資料日期"),
                               (f"{quote.close:,.2f}", f"{quote.change:+.2f}%" if pd.notna(quote.change) else "—",
                                f"{quote.volume_shares:,.0f}" if pd.notna(quote.volume_shares) else "—", quote.trade_date)):
        col.metric(label,val)
    if pd.notna(quote.prev_date):
        st.caption(f"價差比較基準：{quote.prev_date}。若中間缺少交易日，不是單日報酬。")
    from twquant.market_lab import indicators
    p = bands_and_oscillators(p)
    tech,osci,fund,flow = st.tabs(["K 線與均線","RSI／MACD","財務","法人與融資券"])
    with tech:
        a,b,c = st.columns([2,3,1.6])
        period = a.segmented_control("顯示區間", ["20 筆","40 筆","全部"], default="全部") or "全部"
        lines = b.multiselect("均線", [5,10,20,60], default=[5,20], format_func=lambda x:f"MA{x}")
        bb = c.checkbox("布林通道")
        f = chart_frame(p, {"20 筆":20,"40 筆":40,"全部":0}[period], lines)
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=.035,row_heights=[.77,.23])
        fig.add_trace(go.Candlestick(x=f.date,open=f.open,high=f.high,low=f.low,close=f.close,
            increasing_line_color=RED, decreasing_line_color=GREEN, name="K 線"),row=1,col=1)
        for n,color in zip(lines, ("#FFD078","#7BD4FF","#B894FF","#FF9C70")):
            fig.add_trace(go.Scatter(x=f.date,y=f[f"MA{n}"],mode="lines",name=f"MA{n}",
                line=dict(color=color,width=1.55)),row=1,col=1)
        if bb:
            if f.band_middle.notna().any():
                fig.add_trace(go.Scatter(x=f.date,y=f.band_upper,name="布林上緣",line=dict(color="#86D0FF",width=1)),row=1,col=1)
                fig.add_trace(go.Scatter(x=f.date,y=f.band_lower,name="布林下緣",fill="tonexty",
                                         fillcolor="rgba(100,180,255,.13)",line=dict(color="#86D0FF",width=1)),row=1,col=1)
                fig.add_trace(go.Scatter(x=f.date,y=f.band_middle,name="布林中線",line=dict(color="#86D0FF",width=1,dash="dot")),row=1,col=1)
            else:
                st.caption("收盤價少於 20 筆，尚不能計算布林通道。")
        fig.add_trace(go.Bar(x=f.date,y=f.volume_shares,showlegend=False,
            marker_color=[RED if c>=o else GREEN for c,o in zip(f.close,f.open)],opacity=.55),row=2,col=1)
        fig.update_xaxes(type="category", rangeslider_visible=False, nticks=8)
        fig.update_yaxes(tickformat=".2s", row=2,col=1)
        plot(fig,440)
        with st.expander("原始行情與 CSV"):
            st.dataframe(f.sort_values("date",ascending=False),hide_index=True,width="stretch")
            st.download_button("下載原始行情 CSV",csv_bytes(p),f"{code}-daily.csv","text/csv")
    with osci:
        indicators(p.tail(80))
    with fund:
        _history(db, "月營收", """SELECT period_end AS 期間,revenue_twd AS 營收新台幣,published_at AS 公布日
                 FROM monthly_revenue WHERE code=? AND source LIKE '%/OpenAPI/monthly_revenue'
                 ORDER BY period_end DESC LIMIT 36""", code)
        _history(db,"季財務指標","""SELECT period_end AS 期間,metric AS 指標,value AS 數值,published_at AS 公布日
                 FROM quarterly_financials WHERE code=? AND (source LIKE '%/OpenAPI/financials/%' OR source='DERIVED/OfficialOpenAPI')
                 ORDER BY period_end DESC,metric LIMIT 80""",code)
    with flow:
        _history(db,"三大法人（目前以櫃買逐股來源為主）","""SELECT trade_date AS 日期,institution AS 法人,buy_shares AS 買進股數,sell_shares AS 賣出股數
                 FROM institutional_flows WHERE code=? AND source='TPEX/OpenAPI/three_institutions'
                 ORDER BY trade_date DESC,institution LIMIT 90""",code)
        _history(db,"融資融券（上市推定日期仍待核驗）","""SELECT trade_date AS 日期,margin_balance_lots AS 融資張數,short_balance_lots AS 融券張數,source AS 來源
                 FROM margin_balances WHERE code=? AND source LIKE '%/OpenAPI/margin_balance%'
                 ORDER BY trade_date DESC LIMIT 30""",code)


def _history(db, label, sql, code):
    st.markdown(f"**{label}**")
    table = pd.read_sql_query(sql,db,params=(code,))
    if table.empty:
        st.caption("沒有已保存的官方資料。")
    else:
        st.dataframe(table,hide_index=True,width="stretch")


def watchlist(rows):
    hero("WATCHLIST", "自選清單", "比對關注標的的收盤和成交額。清單只保存在這個瀏覽工作階段，不寫入公開資料庫。", ["最多 30 檔"])
    names = symbols(rows)
    current = [c for c in st.session_state.get("qt_watch", []) if c in names]
    chosen = st.multiselect("編輯自選",list(names),default=current,
                            format_func=lambda c:f"{c} · {names[c]}",max_selections=30)
    st.session_state["qt_watch"] = chosen
    if chosen:
        _quote_table(rows[rows.code.isin(chosen)],select=True,key="qt_watchlist")
    else:
        st.info("尚未加入標的。可在上方搜尋，或由個股頁加入。")


def performance(result):
    st.subheader("回測報告")
    total = result.equity.iloc[-1]/result.equity.iloc[0]-1 if len(result.equity)>1 else float("nan")
    # Match the existing simulator's wealth values; never manufacture a benchmark.
    drawdown = result.equity / result.equity.cummax() - 1
    cols = st.columns(3)
    cols[0].metric("區間報酬", f"{total:.2%}" if math.isfinite(total) else "—")
    cols[1].metric("區間最大回撤", f"{drawdown.min():.2%}" if len(drawdown) else "—")
    cols[2].metric("成交紀錄",f"{len(result.orders):,}")
    eq, dd, orders = st.tabs(["權益曲線","回撤與指標","成交明細"])
    with eq:
        chart = go.Figure(go.Scatter(x=result.equity.index,y=result.equity,name="策略權益",line=dict(color=MINT,width=2.8)))
        if result.benchmark is not None:
            chart.add_trace(go.Scatter(x=result.benchmark.index,y=result.benchmark,name="0050 含息指數（上傳）",line=dict(color="#FFD078",width=2)))
        plot(chart,360)
        st.markdown("**各年績效**")
        st.dataframe(result.yearly.rename("報酬率"),width="stretch")
    with dd:
        chart=go.Figure(go.Scatter(x=drawdown.index,y=drawdown,name="回撤",line=dict(color=RED,width=1.8),fill="tozeroy"))
        chart.update_yaxes(tickformat=".0%")
        plot(chart,290)
        st.dataframe(pd.DataFrame([result.metrics]).T,width="stretch")
    with orders:
        st.dataframe(result.orders,width="stretch")
        if not result.orders.empty:
            st.download_button("下載成交紀錄 CSV",csv_bytes(result.orders.reset_index(drop=True)),"twquant-backtest-orders.csv","text/csv")
