/* Member watchlist: same forecast API, no fabricated scores or trends. */
(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
const el=(tag,txt,cls)=>{const n=document.createElement(tag);if(txt!=null)n.textContent=String(txt);if(cls)n.className=cls;return n;};
const byId=id=>document.getElementById(id);
let generation=0,items=[],scores=new Map(),selectedPeriod="";
const nowQuarter=()=>{const d=new Date(Date.now()+8*3600000);return d.getUTCFullYear()*4+Math.floor(d.getUTCMonth()/3);};
const quarter=n=>Math.floor(n/4)+"Q"+(n%4+1);
const validScore=d=>d?.status==="available"&&Number.isFinite(d.display_score)&&d.display_score>=1&&d.display_score<=100;
function gauge(d){
 const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");svg.setAttribute("viewBox","0 0 150 100");svg.setAttribute("class","mw-gauge");svg.setAttribute("role","img");svg.setAttribute("aria-label",validScore(d)?t("風險分數 ","Risk score ")+d.display_score.toFixed(1):t("無分數","No score"));
 const add=(tag,attrs,txt)=>{const n=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(txt!=null)n.textContent=txt;svg.append(n);};
 const point=(deg,r)=>[75+r*Math.cos(deg*Math.PI/180),64-r*Math.sin(deg*Math.PI/180)];
 const colors=["#80a6aa","#a2b6a1","#d1b584","#c99161","#b66856"];
 for(let i=0;i<5;i++){const a=point(180-i*36,56),b=point(144-i*36,56);add("path",{d:"M"+a.join(" ")+" A56 56 0 0 1 "+b.join(" "),stroke:colors[i],"stroke-width":9,fill:"none",opacity:validScore(d)?1:.35});}
 if(validScore(d)){const p=point(180*(1-(d.display_score-1)/99),47);add("line",{x1:75,y1:64,x2:p[0],y2:p[1],stroke:"#193d50","stroke-width":3,"stroke-linecap":"round"});add("circle",{cx:75,cy:64,r:4,fill:"#193d50"});}
 add("text",{x:75,y:91,"text-anchor":"middle","font-size":21,"font-weight":700,fill:"currentColor"},validScore(d)?d.display_score.toFixed(1):"—");
 return svg;
}
function draw(loading=false){
 const root=byId("watchlistItems");if(!root)return;
 const order=byId("mw-sort")?.value||"risk";
 const rows=[...items].sort((a,b)=>order==="ticker"?String(a.ticker).localeCompare(String(b.ticker)):(validScore(scores.get(b.ticker))?scores.get(b.ticker).display_score:-1)-(validScore(scores.get(a.ticker))?scores.get(a.ticker).display_score:-1)||String(a.ticker).localeCompare(String(b.ticker)));
 root.replaceChildren();
 byId("mw-total").textContent=String(rows.length);byId("mw-available").textContent=String(rows.filter(x=>validScore(scores.get(x.ticker))).length);byId("mw-missing").textContent=loading?"—":String(rows.filter(x=>!validScore(scores.get(x.ticker))).length);
 if(!rows.length){root.append(el("p",t("尚未追蹤公司，請先搜尋並加入。","No monitored companies. Add a company first."),"mw-empty"));return;}
 for(const r of rows){
  const d=scores.get(r.ticker),card=el("article",null,"mw-card"),head=el("div",null,"mw-head");
  const displayName=r.ticker==="3191"?(selectedPeriod<="2023Q3"?"和進":"雲嘉南"):(r.company_name||"");const name=el("strong",r.ticker+" "+displayName);const link=el("a",t("詳細分析 ↗","Details ↗"));link.href="financial-risk-forecast.html?ticker="+encodeURIComponent(r.ticker)+"&period="+encodeURIComponent(selectedPeriod);head.append(name,link);card.append(head);
  card.append(gauge(d),el("div",t("未來財報不實風險分數 / 100","Future financial misstatement risk / 100"),"mw-label"));
  card.append(el("p",selectedPeriod+" · "+(loading?t("讀取中","Loading"):validScore(d)?t("觀測特徵 ","Measured features ")+d.observed_features+"/7":t("尚無可用預警資料","Forecast unavailable")),"mw-meta"));
  if(validScore(d)){card.append(el("p",t("觀察截止：","Observed through: ")+d.window_end,"mw-meta"));if(["selected_historical_records","selected_prospective_records"].includes(d.analysis_scope))card.append(el("p",t("選錄資料試算","Selected-record calculation"),"mw-meta"));}
  const actions=el("div",null,"mw-actions"),toggle=el("button",Number(r.alert_enabled)?t("關閉提醒","Disable alerts"):t("開啟提醒","Enable alerts"),"mini-btn"),remove=el("button",t("取消追蹤","Unfollow"),"mini-btn danger");
  toggle.type=remove.type="button";
  const mutate=async(method,body)=>{toggle.disabled=remove.disabled=true;try{await window.MemberAuth.api("/api/member/watchlist/"+encodeURIComponent(r.ticker),{method,...(body?{body:JSON.stringify(body)}:{})});await window.FTWatchlistRisk.refresh();}catch(_){byId("mw-status").textContent=t("更新失敗，請重試。","Update failed. Try again.");toggle.disabled=remove.disabled=false;}};
  toggle.addEventListener("click",()=>mutate("PATCH",{alert_enabled:!Number(r.alert_enabled)}));remove.addEventListener("click",()=>mutate("DELETE"));actions.append(toggle,remove);card.append(actions);root.append(card);
 }
}
async function refresh(){
 const id=++generation;const status=byId("mw-status");selectedPeriod=byId("mw-period").value;scores=new Map();
 status.textContent=t("正在讀取追蹤資料…","Loading watchlist…");
 try{
  const d=await window.MemberAuth.api("/api/member/watchlist");if(id!==generation)return;
  items=(d.items||[]).filter(x=>/^\d{4,6}$/.test(String(x.ticker))).map(x=>({...x,ticker:String(x.ticker)}));draw(true);
  for(let i=0;i<items.length;i+=50){
   const res=await window.MemberAuth.api("/api/financial/news-rf7/watchlist",{method:"POST",body:JSON.stringify({tickers:items.slice(i,i+50).map(x=>x.ticker),period:selectedPeriod})});
   if(id!==generation)return;
   for(const row of res.data?.items||[])if(row.period===selectedPeriod)scores.set(row.ticker,row);
   draw(true);
  }
  if(id!==generation)return;draw();status.textContent=t("本次查詢：","Checked at: ")+new Date().toLocaleString(t("zh-TW","en-US"),{timeZone:"Asia/Taipei"});
 }catch(_){if(id!==generation)return;draw();status.textContent=t("部分資料暫時無法取得，請重新整理。","Some data unavailable. Refresh to retry.");}
}
function init(){
 const p=byId("mw-period");if(!p)return;
 const current=nowQuarter();for(let n=current+1;n>=2019*4;n--){const o=el("option",quarter(n)+(n===current+1?t("（下一季）"," (next quarter)"):""));o.value=quarter(n);p.append(o);}
 p.addEventListener("change",refresh);byId("mw-refresh").addEventListener("click",refresh);byId("mw-sort").addEventListener("change",()=>draw());
}
window.FTWatchlistRisk={refresh,init};
})();
