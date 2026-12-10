"use client";

type Stock = {rank:number; code:string; name:string; theme:string; today_open_price?:number|null; today_open_change:string; reason:string; observe_after_930?:string; risk_after_930?:string};
export type CloseResult = {trade_date:string; quote_time:string; top5_close_performance:{code:string; name:string; open_price:number; close_price:number; change_pct:number}[]};

function csvCell(value: unknown) {
  let text = String(value ?? "");
  if (typeof value === "string" && /^[\s]*[=+@-]|^[\t\r\n]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function Top5Overview({day,strong,avoid,close}: {day:string;strong:Stock[];avoid:Stock[];close:CloseResult|null}) {
  const rows = close?.trade_date === day ? close.top5_close_performance : [];
  function download() {
    const data: unknown[][] = [["交易日","类别","排名","代码","名称","题材","开盘价","竞价涨跌幅","原因","观察或风险","收盘价","开盘至收盘涨跌幅(%)"]];
    for (const [kind, stocks] of [["强势",strong], ["回避",avoid]] as const) {
      for (const s of stocks) {
        const r = rows.find(item => item.code === s.code);
        data.push([day,kind,s.rank,s.code,s.name,s.theme,r?.open_price ?? s.today_open_price,s.today_open_change,s.reason,s.observe_after_930 || s.risk_after_930,r?.close_price,r?.change_pct]);
      }
    }
    const blob = new Blob(["\uFEFF"+data.map(row=>row.map(csvCell).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"});
    const url=URL.createObjectURL(blob), a=document.createElement("a");
    a.href=url; a.download="每日TOP5-"+day+".csv"; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <section className="auction-panel top5-overview" aria-label="五只强势股速览">
    <header><h2>五只强势股速览</h2><button type="button" onClick={download}>导出所选日期明细</button></header>
    <ol>{strong.map(s=><li key={s.code}><a href={"#strong-"+s.code}><b>{s.rank}. {s.name}</b> <small>{s.code}</small></a></li>)}</ol>
    {rows.length ? <details open><summary>当日收盘表现 · 开盘至收盘</summary>
      <table><thead><tr>{["早盘名单","开盘价","收盘价","涨跌幅"].map(v=><th key={v}>{v}</th>)}</tr></thead>
      <tbody>{rows.map(r=><tr key={r.code}><th>{r.name}</th><td>{Number(r.open_price).toFixed(2)}</td><td>{Number(r.close_price).toFixed(2)}</td><td>{Number(r.change_pct)>0?"+":""}{Number(r.change_pct).toFixed(2)}%</td></tr>)}</tbody></table>
      <small>行情时间：{close?.quote_time}（北京时间）</small>
    </details> : <p>暂无该日完整收盘结果。交易日 15:10 起核对五只股票，数据齐备后显示。</p>}
  </section>;
}
