/* Member watchlist: disclosure radar export only; RF7 remains a separate model. */
(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
const el=(tag,txt,cls)=>{const n=document.createElement(tag);if(txt!=null)n.textContent=String(txt);if(cls)n.className=cls;return n;};
const byId=id=>document.getElementById(id);
let generation=0,items=[],scores=new Map(),selectedPeriod="",mode="prospective";
const nowQuarter=()=>{const d=new Date(Date.now()+8*3600000);return d.getUTCFullYear()*4+Math.floor(d.getUTCMonth()/3);};
const quarter=n=>Math.floor(n/4)+"Q"+(n%4+1);
const validScore=d=>window.FTDisclosureRadar.canShow(d,mode);
const score=d=>validScore(d)?d.headline.index:-1;
let byCompany=new Map();
function gauge(d){
 if(validScore(d)){
  const wrap=el("div");
  wrap.append(window.FTDisclosureRadar.gauge(d.headline,true));
  wrap.append(el("div",window.FTDisclosureRadar.levelText(d.headline),"radar-level radar-"+d.headline.level));const detail=el("details",null,"ft-accordion"),body=el("div",null,"ft-accordion-body");body.append(el("small",t("排名位置：","Ranking position: ")+window.FTDisclosureRadar.fmt(d.headline.index)+" / 100"));detail.append(el("summary",t("詳細資料","Details")),body);wrap.append(detail);
  return wrap;
 }
 return el("div","—","mw-gauge");
}
function draw(loading=false){
 const root=byId("watchlistItems");if(!root)return;
 const order=byId("mw-sort")?.value||"risk";
 const rows=[...items].sort((a,b)=>order==="ticker"?String(a.ticker).localeCompare(String(b.ticker)):score(scores.get(b.ticker))-score(scores.get(a.ticker))||String(a.ticker).localeCompare(String(b.ticker)));
 root.replaceChildren();
 byId("mw-total").textContent=String(rows.length);byId("mw-available").textContent=String(rows.filter(x=>validScore(scores.get(x.ticker))).length);byId("mw-missing").textContent=loading?"—":String(rows.filter(x=>!validScore(scores.get(x.ticker))).length);
 if(!rows.length){root.append(el("p",t("尚未追蹤公司，請先搜尋並加入。","No monitored companies. Add a company first."),"mw-empty"));return;}
 for(const r of rows){
  const d=scores.get(r.ticker),card=el("article",null,"mw-card"),head=el("div",null,"mw-head");
  const displayName=r.ticker==="3191"?(selectedPeriod<="2023Q3"?"和進":"雲嘉南"):(r.company_name||"");const name=el("strong",r.ticker+" "+displayName);const link=el("a",mode==="prospective"&&!validScore(d)?t("查詢預警 ↗","Query warning ↗"):t("詳細分析 ↗","Details ↗"));link.href="financial-risk-forecast.html?ticker="+encodeURIComponent(r.ticker)+"&period="+encodeURIComponent(selectedPeriod)+"&mode="+encodeURIComponent(mode);head.append(name,link);card.append(head);
  card.append(gauge(d),el("div",t("預警等級","Warning level"),"mw-label"));
  card.append(el("p",selectedPeriod+" · "+(loading?t("讀取中","Loading"):validScore(d)?t("預警等級：","Warning level: ")+window.FTDisclosureRadar.levelText(d.headline):window.FTDisclosureRadar.rowStatus(d,mode)),"mw-meta"));
  if(d){card.append(el("p",t("觀察截止：","Observed through: ")+d.cutoff.slice(0,10)+(mode==="prospective"&&d.preliminary?t("（初步預警）"," (preliminary)"):""),"mw-meta"));}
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
  byCompany=new Map();
  let failures=0;
  for(let i=0;i<items.length;i+=6){
   await Promise.all(items.slice(i,i+6).map(async item=>{
    try{const d=await window.FTDisclosureRadar.company(item.ticker,undefined,mode);if(id===generation)byCompany.set(item.ticker,d.scores);}
    catch(e){if(e.status!==404)failures++;}
   }));
   if(id!==generation)return;
  }
  const p=byId("mw-period"),available=[...new Set([...byCompany.values()].flatMap(rows=>rows.map(x=>x.target_quarter)))].sort().reverse();
  const desired=selectedPeriod||(mode==="prospective"?window.FTDisclosureRadar.nextQuarter():"");
  p.replaceChildren();
  for(const q of available){const o=el("option",q);o.value=q;p.append(o);}
  if(desired&&!available.includes(desired)){const o=el("option",desired+" "+t("（無資料）","(unavailable)"));o.value=desired;p.append(o);}
  selectedPeriod=desired||available[0]||quarter(nowQuarter()+1);p.value=selectedPeriod;
  if(!p.value){const o=el("option",selectedPeriod);o.value=selectedPeriod;p.append(o);p.value=selectedPeriod;}
  scores=new Map([...byCompany].map(([ticker,rows])=>[ticker,rows.find(r=>r.target_quarter===selectedPeriod)]));
  if(failures){draw();status.textContent=t("部分預警資料暫時無法取得","Some warning data unavailable");return;}
  if(id!==generation)return;draw();status.textContent=t("本次查詢：","Checked at: ")+new Date().toLocaleString(t("zh-TW","en-US"),{timeZone:"Asia/Taipei"});
 }catch(_){if(id!==generation)return;draw();status.textContent=t("部分資料暫時無法取得，請重新整理。","Some data unavailable. Refresh to retry.");}
}
function init(){
 const p=byId("mw-period");if(!p)return;
 const modeSelect=byId("mw-mode");modeSelect.value=mode;const o=el("option",window.FTDisclosureRadar.nextQuarter());o.value=window.FTDisclosureRadar.nextQuarter();p.append(o);
 modeSelect.addEventListener("change",()=>{mode=modeSelect.value;p.replaceChildren();refresh();});
 p.addEventListener("change",()=>{selectedPeriod=p.value;scores=new Map([...byCompany].map(([ticker,rows])=>[ticker,rows.find(r=>r.target_quarter===selectedPeriod)]));draw();});byId("mw-refresh").addEventListener("click",refresh);byId("mw-sort").addEventListener("change",()=>draw());
}
window.FTWatchlistRisk={refresh,init};
})();
