"""Comparison charts and market breadth visualizations for the terminal."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from twquant.technicals import SOURCES, compare_base100, read_screen_history, screen_statistics
from twquant.terminal import GREEN, MINT, PANEL, RED, csv_bytes, hero, plot, symbols


@st.cache_data(show_spinner=False, max_entries=4)
def stats_for_snapshot(path: str, mtime_ns: int):
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        return screen_statistics(read_screen_history(db))


def comparison(db, rows):
    hero("RELATIVE PERFORMANCE", "同圖比股",
         "把不同價位的已收錄標的放在同一張圖。同一天起算為 100，不拿不同起點硬比。",
         ["最多 5 檔","只用共同交易日","未還原價格 · 不含股息"])
    name = symbols(rows)
    defaults=[s for s in ("2330","2357","2317") if s in name]
    a,b=st.columns([3,1])
    codes=a.multiselect("選擇已收錄標的",list(name),default=defaults,
                        format_func=lambda x:f"{x} · {name[x]}",max_selections=5)
    period=b.selectbox("比較區間（共同資料筆數）",["最近 20 筆","最近 60 筆","全部"],index=0)
    if len(codes)<2:
        st.info("選至少 2 檔才能比較。")
        return
    # Placeholders only; selected values never modify the query.
    marks=",".join("?" for _ in codes)
    hist=pd.read_sql_query(f"""SELECT trade_date,code,close FROM prices
        WHERE source IN (?,?) AND code IN ({marks}) AND close IS NOT NULL
        ORDER BY trade_date""",db,params=SOURCES+tuple(codes))
    frame=compare_base100(hist,codes,{"最近 20 筆":20,"最近 60 筆":60,"全部":0}[period])
    if len(frame)<2:
        st.info("所選標的共同日期少於 2 筆，無法比較。請調整清單。")
        return
    fig=go.Figure()
    colors=(MINT,"#FFD27E","#B894FF","#78BDFD","#F891A4")
    for s,c in zip(codes,colors):
        fig.add_trace(go.Scatter(x=frame.index,y=frame[s]-100,mode="lines",name=f"{s} {name[s]}",
                                 line=dict(color=c,width=2),hovertemplate="%{x}<br>%{y:+.2f}%<extra>%{fullData.name}</extra>"))
    fig.add_hline(y=0,line_color="#638097",line_dash="dot")
    fig.update_yaxes(ticksuffix="%")
    plot(fig,430)
    st.caption(f"共同期間 {frame.index[0]} 至 {frame.index[-1]}（{len(frame)} 筆）；圖中顯示相對起始價漲跌幅。"
               "跨市場若某日缺資料，整日排除，不填值。除權息可能使結果和含息績效不同。")
    st.dataframe(pd.DataFrame({"代號":codes,"名稱":[name[s] for s in codes],
                               "區間漲跌 (%)":[round(frame[s].iloc[-1]-100,2) for s in codes]}),
                 hide_index=True,width="stretch")
    st.download_button("匯出比較序列 CSV",csv_bytes((frame-100).reset_index()),"twquant-compare-percent.csv","text/csv")


def heatmap(rows, dates):
    hero("TURNOVER MAP","成交熱圖","方塊大小是成交額，顏色是相對比較基準的漲跌。上市、上櫃分開看。",
         ["台股紅漲綠跌","不是市值或產業權重"])
    market=st.segmented_control("市場",["上市","上櫃"],default="上市") or "上市"
    q=rows[(rows.market==market) & rows.turnover_twd.gt(0)].nlargest(45,"turnover_twd")
    if q.empty:
        st.info("這個市場沒有可用成交額。")
        return
    vals=q.change.fillna(0).clip(-10,10)
    labels=[f"{c} {n}" for c,n in zip(q.code,q.name)]
    custom=[[f"{a/1e8:,.2f} 億",f"{b:+.2f}%" if pd.notna(b) else "缺比較資料",
             d if pd.notna(d) else "—"] for a,b,d in zip(q.turnover_twd,q.change,q.prev_date)]
    # Symmetric scale: neutral center and fixed comparison range across markets.
    fig=go.Figure(go.Treemap(labels=labels,ids=q.code.tolist(),parents=[""]*len(q),values=q.turnover_twd.tolist(),
        marker=dict(colors=vals.tolist(),cmin=-10,cmax=10,colorscale=[[0,GREEN],[.5,"#223148"],[1,RED]],
                    line=dict(width=2,color=PANEL)),
        customdata=custom,hovertemplate="%{label}<br>成交額：%{customdata[0]}<br>比較漲跌：%{customdata[1]}"
                                       "<br>比較基準：%{customdata[2]}<extra></extra>",
        texttemplate="%{label}<br>%{customdata[1]}",textfont=dict(color="#fff",size=13)))
    fig.update_layout(uniformtext=dict(minsize=11,mode="hide"))
    plot(fig,530)
    st.caption(f"{market} {dates.get(market,'待更新')}｜成交額前 {len(q)} 檔。無比較資料顯示中性色。"
               "基準為上一個已保存交易日，缺日時不代表單日漲跌。")


def indicators(f):
    st.caption("RSI 14 使用 Wilder 平滑；MACD 使用 12／26／9。由已保存的盤後收盤價計算，資料不足留空。")
    if f.rsi.dropna().empty and f.macd.dropna().empty:
        st.info("有效樣本不足，尚無可顯示的 RSI 或 MACD。")
        return
    a,b=st.columns(2)
    r=f.rsi.iloc[-1]; m=f.macd.iloc[-1]
    a.metric("RSI · 14",f"{r:.1f}" if pd.notna(r) else "—")
    b.metric("MACD · 12/26/9",f"{m:.2f}" if pd.notna(m) else "—")
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,vertical_spacing=.12,subplot_titles=("RSI","MACD"))
    fig.add_trace(go.Scatter(x=f.date,y=f.rsi,name="RSI 14",line=dict(color="#B894FF")),row=1,col=1)
    fig.add_hline(y=30,row=1,col=1,line_color="#607797",line_dash="dot")
    fig.add_hline(y=70,row=1,col=1,line_color="#607797",line_dash="dot")
    fig.update_yaxes(range=[0,100],row=1,col=1)
    fig.add_trace(go.Bar(x=f.date,y=f["hist"],name="MACD 柱",marker_color=[RED if x>=0 else GREEN for x in f["hist"]],opacity=.53),row=2,col=1)
    fig.add_trace(go.Scatter(x=f.date,y=f.macd,name="MACD",line=dict(color=MINT)),row=2,col=1)
    fig.add_trace(go.Scatter(x=f.date,y=f.signal,name="訊號線",line=dict(color="#FFD27E")),row=2,col=1)
    fig.update_xaxes(type="category",nticks=8)
    plot(fig,440)
