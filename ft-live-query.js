/* On-demand official financial and news analysis. Server states drive progress. */
(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
const base="/api/financial/live-query/jobs";
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const states={
 company:()=>t("正在核對上市櫃公司資料…","Verifying official company directory…"),
 download:j=>t("正在下載與解析 "+j.years[j.index]+" 年度合併 XBRL（"+(j.index+1)+"/"+j.years.length+"）…","Downloading and parsing FY "+j.years[j.index]+" XBRL ("+(j.index+1)+"/"+j.years.length+")…"),
 calculate:()=>t("正在計算八大財務面向與歷年指標…","Calculating financial indicators…"),
 news:()=>t("正在擷取外部財經新聞…","Retrieving financial news…"),
 screen:()=>t("正在執行 Cofacts 新聞辨識模型…","Evaluating news with Cofacts…"),
 complete:()=>t("正在整理分析結果…","Preparing results…")
};
async function api(path,method="GET",body,signal){
 const opts={method,headers:{Accept:"application/json"},credentials:"same-origin",cache:"no-store"};
 if(body!==undefined){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body);}
 if(signal)opts.signal=signal;
 const response=await fetch(base+path,opts);
 const payload=await response.json();
 if(!response.ok||payload.success===false){
  throw Error(response.status===429?t("即時查詢忙碌，請稍後再試。","Live query is busy. Try again later."):t("即時分析 API 無法完成請求（","Live analysis request failed (")+response.status+")");
 }
 return payload.data;
}
async function cancelJob(id){
 if(!id)return false;
 try{
  let j=await api("/"+id+"/cancel","POST");
  for(let i=0;i<15&&j.state==="cancelling";i++){
   await delay(1000);j=await api("/"+id);
  }
  return j.state==="cancelled";
 }catch(_){return false;}
}
async function run(ticker,{signal,onProgress=()=>{}}={}){
 let id=null,finished=false,cancelPromise=null;
 const cancel=()=>{if(id&&!cancelPromise&&!finished)cancelPromise=cancelJob(id);};
 const cancelled=async()=>{
  cancel();const confirmed=cancelPromise?await cancelPromise:false;
  const e=new DOMException(confirmed?"Backend task cancelled":"Backend cancellation not confirmed","AbortError");
  e.backendCancelled=confirmed;throw e;
 };
 signal?.addEventListener("abort",cancel,{once:true});
 try{
  if(signal?.aborted)throw new DOMException("Cancelled before start","AbortError");
  onProgress(states.company());
  // Do not abort job creation: capture the server ID even if the user cancels during startup.
  let j=await api("","POST",{ticker:String(ticker),years:3});id=j.id;
  if(signal?.aborted)return await cancelled();
  for(let i=0;i<10&&j.state!=="complete";i++){
   if(signal?.aborted)return await cancelled();
   if(j.state==="failed")throw Error(j.error||t("即時分析未完成","Live analysis failed"));
   if(j.state==="cancelled"||j.state==="cancelling")return await cancelled();
   onProgress(states[j.stage]?.(j)||t("正在處理資料…","Processing…"));
   j=await api("/"+id+"/advance","POST",undefined,signal);
  }
  if(signal?.aborted)return await cancelled();
  if(j.state!=="complete")throw Error(t("即時分析未完成","Live analysis did not complete"));
  finished=true;onProgress(states.complete());return j;
 }catch(e){
  if(signal?.aborted||e.name==="AbortError")return await cancelled();
  // A transport failure must not leave a live server task running.
  cancel();if(cancelPromise)await cancelPromise;throw e;
 }finally{signal?.removeEventListener("abort",cancel);}
}
function table(head,rows){
 const wrapper=el("div",null,"ft-sheet-scroll"),tb=el("table",null,"ft-sheet-table");
 const thead=el("thead"),h=el("tr");head.forEach(x=>h.appendChild(el("th",x)));thead.appendChild(h);tb.appendChild(thead);
 const tbody=el("tbody");rows.forEach(row=>{const tr=el("tr");row.forEach((x,i)=>tr.appendChild(el(i===0?"th":"td",x??"—")));tbody.appendChild(tr);});tb.appendChild(tbody);wrapper.appendChild(tb);return wrapper;
}
const fmt=v=>v===null||v===undefined||!Number.isFinite(Number(v))?"—":Number(v).toLocaleString("zh-TW",{maximumFractionDigits:4});
function hrefSafe(url){
 try{const u=new URL(url);return u.protocol==="https:"?u.href:null;}catch(_){return null;}
}
function sourceLink(url,label){const href=hrefSafe(url);if(!href)return el("span",label);const a=el("a",label,"ft-inline-link");a.href=href;a.target="_blank";a.rel="noopener noreferrer";return a;}
function render(target,j){
 target.replaceChildren();
 const root=el("section",null,"ft-panel"),company=j.company||{},financial=j.financial||{},news=j.news||{};
 root.appendChild(el("h2",t("即時財報與新聞分析","On-demand financial and news analysis")+"｜"+(company.name||j.ticker)));
 const years=[...(j.years||[])].sort((a,b)=>a-b),periods=Array.isArray(j.periods)?j.periods:[];
 root.appendChild(el("p",t("年度合併財報（Q4）｜成功取得 ","Annual consolidated statements (Q4) | Available ")+(financial.available_years||0)+" / "+years.length,"ft-sheet-meta"));
 root.appendChild(table([t("申報期間","Period"),t("取得狀態","Status"),t("來源","Source")],years.map(y=>{
  const p=periods.find(x=>x.fiscal_year===y);
  return [y+" FY",p?.status==="available"?t("取得成功","Available"):p?.status==="missing"?t("欄位不足","Missing fields"):t("取得或解析失敗","Failed"),p?.source_url||"—"];
 })));
 const sources=el("div",null,"ft-snapshot-actions");
 for(const p of periods){if(p.source_url)sources.appendChild(sourceLink(p.source_url,String(p.fiscal_year)+" MOPS"));}
 root.appendChild(sources);
 root.appendChild(el("h3",t("八大財務面向","Eight financial dimensions")));
 const features=Array.isArray(financial.eight_features)?financial.eight_features:[];
 root.appendChild(table([t("面向／指標","Dimension / metric"),...years.map(String),t("單位","Unit")],features.map(f=>[f.dimension+"／"+f.label,...years.map(y=>fmt(f.period_values?.[y+"FY"])),f.unit])));
 const info=el("details",null,"ft-method-details");info.appendChild(el("summary",t("指標計算公式","Financial indicator formulas")));for(const f of features)info.appendChild(el("p",f.label+"："+f.formula,"ft-sheet-meta"));root.appendChild(info);
 const csv=el("button",t("下載即時財務指標 CSV","Download live metrics CSV"),"ft-btn");
 csv.type="button";csv.addEventListener("click",()=>{
  const escape=x=>{let v=String(x??"");if(/^[\s]*[=+@-]/.test(v)&&!/^[-+]?\d[\d,.]*%?$/.test(v.trim()))v="'"+v;return '"'+v.replaceAll('"','""')+'"';};
  const rows=[["面向","指標",...years,"單位","公式"],...features.map(f=>[f.dimension,f.label,...years.map(y=>f.period_values?.[y+"FY"]??""),f.unit,f.formula])];
  const u=URL.createObjectURL(new Blob(["\ufeff"+rows.map(r=>r.map(escape).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"}));const a=el("a");a.href=u;a.download=j.ticker+"_live_financial.csv";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);
 });root.appendChild(csv);
 const ns=el("section",null,"ft-live-section");ns.appendChild(el("h3",t("外部財經新聞辨識","Financial news screening")));
 ns.appendChild(el("p",t("新聞來源：中央通訊社｜RSS 標題與前言","Source: Central News Agency | RSS headline and lead"),"ft-sheet-meta"));
 const articles=Array.isArray(news.articles)?news.articles:[];
 if(news.status!=="ok")ns.appendChild(el("p",t("外部新聞來源目前無法取得。","The external news source is currently unavailable."),"ft-sheet-meta"));
 else if(!articles.length)ns.appendChild(el("p",t("目前 RSS 中沒有符合此公司名稱或代號的新聞。","No matching company news in the current RSS feed."),"ft-sheet-meta"));
 for(const a of articles){
  const card=el("section",null,"ft-mini-card");card.appendChild(sourceLink(a.url,a.title));
  card.appendChild(el("p",(a.source||"中央通訊社")+(a.published_at?" · "+a.published_at.slice(0,10):""),"ft-sheet-meta"));
  if(a.lead)card.appendChild(el("p",a.lead));
  const m=a.model_result||{};
  if(m.status==="screened"){
   card.appendChild(el("h4",t("模型辨識結果","Model classification")));
   card.appendChild(el("strong",m.label==="rumor_like"?t("疑似不實訊息","Potentially false message"):t("疑似真實訊息","Potentially factual message")));
   const reasons=el("details",null,"ft-method-details");reasons.appendChild(el("summary",t("模型判斷依據","Model feature contributions")));
   const es=Array.isArray(m.feature_evidence)?m.feature_evidence:[];
   for(const f of es){reasons.appendChild(el("p","「"+f.term+"」 · "+(Number(f.contribution)>0?"+":"")+Number(f.contribution).toFixed(5)+" · 「"+f.normalized_excerpt+"」","ft-sheet-meta"));}
   reasons.appendChild(el("p",t("分類依據為標題與前言中的文字特徵，不是全文事實查核結果。","Classification uses headline and lead features, not a full-article factual verification."),"ft-sheet-meta"));card.appendChild(reasons);
  }else card.appendChild(el("p",m.status==="insufficient_text"?t("文字不足，無法辨識","Insufficient text"):t("模型暫時無法執行","Model unavailable"),"ft-sheet-meta"));
  ns.appendChild(card);
 }
 root.appendChild(ns);target.appendChild(root);
}
window.FTLiveQuery={run,render};
})();