"""Public Streamlit website. The server never exposes personal-only data."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from twquant.backtest import sim, walk_forward
from twquant.snapshot import LiveSnapshot
from twquant.store import Store
from twquant.strategies import price_frame, signals, weekly_recommendations
from twquant import terminal as ui
from twquant import market_lab as lab
from twquant.technicals import read_screen_history, screen_statistics


st.set_page_config(page_title="台股量化實驗室", page_icon="📊", layout="wide", initial_sidebar_state="auto")
ui.shell()

DB = Path(os.environ.get("TWQUANT_DB", "data/twquant.sqlite3"))


@st.cache_resource
def live_snapshot() -> LiveSnapshot:
    return LiveSnapshot(DB, Path(tempfile.mkdtemp(prefix="twquant-live-")))


@st.cache_resource(max_entries=2)
def connect(path: str, read_only: bool = False) -> Store:
    return Store(path, read_only=read_only)


if "TWQUANT_DB" in os.environ or not DB.is_file():
    store = connect(str(DB))
else:
    path, warning = live_snapshot().get()
    store = connect(str(path), read_only=True)
    if warning:
        st.sidebar.caption(warning)
PAGES = ["盤後總覽", "選股篩選", "個股研究", "同圖比股", "成交熱圖", "自選清單",
         "策略回測", "每週策略清單", "風險工具", "資料說明"]
NAV = {page:f"{i:02d}" for i,page in enumerate(PAGES,1)}
page = st.sidebar.radio("工作台", PAGES, key="qt_nav", format_func=lambda p: f"{NAV[p]}  ·  {p}")
st.sidebar.divider()
market_rows, market_dates = ui.market_rows(store.db)
st.sidebar.caption("官方盤後快照｜非即時行情")
for market in ("上市","上櫃"):
    st.sidebar.caption(f"{market}　{market_dates.get(market, '待更新')}")


def prices() -> pd.DataFrame:
    return price_frame(store, public=True)


def screening_stats():
    if "TWQUANT_DB" in os.environ or not DB.is_file():
        return screen_statistics(read_screen_history(store.db))
    return lab.stats_for_snapshot(str(store.path),store.path.stat().st_mtime_ns)


if page == "盤後總覽":
    ui.overview(market_rows,market_dates,store.db)
elif page == "選股篩選":
    ui.screener(market_rows,screening_stats)
elif page == "個股研究":
    ui.stock(store.db,market_rows)
elif page == "同圖比股":
    lab.comparison(store.db,market_rows)
elif page == "成交熱圖":
    lab.heatmap(market_rows,market_dates)
elif page == "自選清單":
    ui.watchlist(market_rows)
elif page in {"策略回測", "每週策略清單"}:
    if page == "策略回測":
        ui.hero("BACKTEST STUDIO","策略回測","從策略與成交假設出發，檢查收益、回撤和逐筆成交。研究模式不表示可實際成交。",
                ["T+1 成交","保留嚴格模式","不模擬下單"])
    else:
        ui.hero("WEEKLY SIGNALS","每週策略清單","以已保存的官方資料計算策略訊號；結果供研究，並非買賣指示。",
                ["五種策略","公告日不可確認時排除"])
    strategies = ["均線趨勢", "營收動能", "低本益比＋高 ROE", "法人連買", "多因子排名"]
    a,b,c = st.columns([2,1,1])
    strategy = a.selectbox("策略", strategies)
    ma_days = b.number_input("均線日數",5,250,20)
    top_n = c.number_input("最多持股檔數",1,30,5)
    if page == "每週策略清單":
        try:
            rec = weekly_recommendations(store, strategy, top_n=int(top_n), ma_days=int(ma_days))
            last = store.db.execute("SELECT MAX(trade_date) FROM prices WHERE source IN ('TWSE/OpenAPI','TPEX/OpenAPI')").fetchone()[0]
            st.caption(f"訊號基準：{last or '無'} 收盤。僅供下個交易日研究；週五 22:00 台灣時間的排程產生每週清單。")
            st.dataframe(rec, width="stretch", hide_index=True)
            if not rec.empty:
                st.download_button("下載策略清單 CSV",ui.csv_bytes(rec),"twquant-weekly-signals.csv","text/csv")
            if rec.empty:
                st.info("本策略沒有合格股票；基本面及法人資料若缺核實的公布日，會被嚴格排除。")
        except ValueError as exc:
            st.info(str(exc))
    else:
        a,b = st.columns(2)
        execution = a.selectbox("T+1 成交價", ["open", "close"], format_func={"open":"開盤", "close":"收盤"}.get)
        freq = b.selectbox("再平衡", ["D", "W", "W-FRI", "M", "Q"], index=1,
                           format_func={"D":"每日","W":"每週","W-FRI":"週五","M":"每月","Q":"每季"}.get)
        study_mode = st.checkbox("啟用研究模式（未知漲跌停，以可成交估算）")
        with st.expander("交易成本、核實資料與樣本切分", expanded=False):
            a,b = st.columns(2)
            fee_discount = a.slider("手續費折扣係數", 0.0, 1.0, 1.0, .05)
            slippage = b.slider("每次成交滑價", 0.0, .02, .001, .0005, format="%.4f")
            flag_file = st.file_uploader("嚴格模式：上傳成交旗標 CSV（date, code, can_buy, can_sell）", type="csv")
            benchmark_file = st.file_uploader("選用：上傳已核實 0050 含息基準（date, total_return_index）", type="csv", key="benchmark")
            split_enabled = st.checkbox("另顯示樣本內外切分")
            split_date = st.date_input("樣本外起始日", value=pd.Timestamp.today().date(), disabled=not split_enabled)
        if st.button("執行回測", type="primary"):
            st.session_state.pop("qt_backtest_result", None)
            try:
                positions, reason = signals(store, strategy, top_n=int(top_n), ma_days=int(ma_days))
                px = prices()
                if flag_file is not None:
                    raw = pd.read_csv(flag_file, dtype={"code": str})
                    if set(raw.columns) != {"date", "code", "can_buy", "can_sell"} or not raw[["can_buy", "can_sell"]].isin([0, 1, True, False]).all().all():
                        raise ValueError("CSV 欄位／旗標需完整且為 0 或 1")
                    raw["date"] = pd.to_datetime(raw.date)
                    flags = raw.set_index(["date", "code"])[["can_buy", "can_sell"]].reindex(px.index)
                    if flags.isna().any().any():
                        raise ValueError("旗標須覆蓋所有行情列")
                elif study_mode:
                    tradable = px.volume_shares.gt(0) & px.open.notna() & px.close.notna()
                    flags = pd.DataFrame({"can_buy": tradable, "can_sell": tradable}, index=px.index)
                else:
                    raise ValueError("嚴格回測須上傳歷史漲跌停與停牌可成交旗標；或明確啟用研究模式")
                reference = None
                if benchmark_file is not None:
                    bench = pd.read_csv(benchmark_file)
                    if set(bench.columns) != {"date", "total_return_index"}:
                        raise ValueError("0050 含息 CSV 欄位需為 date,total_return_index")
                    bench["date"] = pd.to_datetime(bench.date)
                    reference = bench.set_index("date").total_return_index.astype(float).sort_index()
                    if (reference <= 0).any() or reference.index.has_duplicates:
                        raise ValueError("0050 指數須正值且日期唯一")
                if split_enabled:
                    walk_forward(positions, str(split_date))
                result = sim(positions, px, resample=freq, execution=execution, fee_discount=fee_discount,
                             slippage=slippage, eligibility=flags, benchmark=reference)
                st.session_state["qt_backtest_result"] = (result, reason, strategy, study_mode and flag_file is None, split_enabled, str(split_date))
            except (ValueError, KeyError, TypeError) as exc:
                st.error(str(exc))
        previous = st.session_state.get("qt_backtest_result")
        if previous is not None:
            result, reason, run_strategy, approximate, run_split, boundary = previous
            st.caption(f"上次執行：{run_strategy}。修改條件後請重新執行。")
            st.write(reason)
            if approximate:
                st.warning("研究模式：漲跌停未知，停牌僅由零成交量推測。不可視為可實際成交。")
            ui.performance(result)
            if run_split:
                for label, segment in (("樣本內", result.equity.loc[result.equity.index < boundary]),
                                       ("樣本外", result.equity.loc[result.equity.index >= boundary])):
                    if len(segment)>=2:
                        st.metric(f"{label}區間報酬（固定參數）",f"{segment.iloc[-1]/segment.iloc[0]-1:.2%}")
                st.caption("切分只比較固定參數，不做自動最佳化。")
            for warning in result.warnings:
                st.warning(warning)
            st.caption("除權息與歷史下市樣本不完整；未上傳核實基準時，不做嚴格含息比較。")

elif page == "風險工具":
    ui.hero("RISK DESK","風險工具","用自己的權益序列計算夏普、索提諾與最大回撤；檔案不寫入公開資料庫。",["支援 CSV","年化基準 252 個交易日"])
    st.write("夏普：日平均報酬／日標準差 × √252。索提諾：日平均報酬／下檔偏差 × √252。年化利率基準暫設 0。")
    uploaded = st.file_uploader("上傳每日權益 CSV，欄位 date,equity", type="csv")
    if uploaded:
        try:
            frame = pd.read_csv(uploaded)
            frame["date"] = pd.to_datetime(frame.date)
            s = frame.set_index("date").equity.astype(float).sort_index()
            ret = s.pct_change().dropna()
            if len(ret) < 2 or (s <= 0).any() or s.isna().any() or s.index.has_duplicates or s.index.isna().any():
                raise ValueError("須有至少 3 天正值權益")
            import numpy as np
            std = ret.std()
            downside = np.sqrt((ret.clip(upper=0)**2).mean())
            c = st.columns(3)
            c[0].metric("夏普", f"{ret.mean()/std*252**.5:.2f}" if std > 0 else "—")
            c[1].metric("索提諾", f"{ret.mean()/downside*252**.5:.2f}" if downside > 0 else "—")
            c[2].metric("最大回撤", f"{(s/s.cummax()-1).min():.2%}")
            st.line_chart(s)
        except (KeyError, ValueError, ZeroDivisionError) as exc:
            st.error(str(exc))

else:
    ui.hero("DATA & COVERAGE","資料說明","這是使用官方盤後資料的研究工具。資料不足就標明，不代填、不轉播未授權的即時行情。",
            ["TWSE / TPEx","原始未還原價","非券商交易平台"])
    st.info("公開網站不轉播券商 Shioaji 或 TWSE MIS 的盤中報價。最近的收盤價與成交額可在盤後總覽查看。")
    st.write("每晚排程更新官方資料。上市、上櫃原始來源的更新時間不同，本站分別標示日期與比較基準。")
    st.markdown("[TWSE 官方 OpenAPI](https://openapi.twse.com.tw/) · [TPEx 官方 OpenAPI](https://www.tpex.org.tw/openapi/)")


st.divider()
st.caption("來源：臺灣證券交易所、證券櫃檯買賣中心各 OpenAPI。資料於取得日記錄，不保證不間斷。回測結果不保證未來獲利。")
