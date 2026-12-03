/* Existing FinTrust Cloud Run financial backend -> new UI.
 * All numerical values and verdicts originate from the existing GET APIs.
 * No model inferences run here; Beneish/Dechow snapshots remain separate.
 */
(function(){
"use strict";
const t=(zh,en)=>window.FTLocale?.language?.()==="en"?en:zh;
const el=(tag,txt,cls)=>{const n=document.createElement(tag);if(txt!=null)n.textContent=String(txt);if(cls)n.className=cls;return n;};
const arr=value=>Array.isArray(value)?value:[];
const num=(value,unit)=>{
 if(value===null||value===undefined||value==="")return"—";
 const n=Number(value);if(!Number.isFinite(n))return String(value);
 return n.toLocaleString("zh-TW",{maximumFractionDigits:(unit==="新台幣元"||unit==="NTD")?0:4});
};
const allowUrl=url=>{
 try{const u=new URL(url);
  if(u.protocol!=="https:")return null;
  if(!/(^|\.)twse\.com\.tw$|(^|\.)tpex\.org\.tw$/.test(u.hostname))return null;
  return u.href;
 }catch{return null;}
};
async function api(url,signal){
 const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),14000);
 const abort=()=>ctrl.abort();if(signal?.aborted)abort();else signal?.addEventListener('abort',abort,{once:true});
 try{
  const resp=await fetch(url,{headers:{Accept:"application/json"},credentials:"same-origin",cache:"no-store",signal:ctrl.signal});
  if(!resp.ok)throw Error("HTTP "+resp.status);
  const data=await resp.json();if(data?.success===false)throw Error(String(data.error||"Server error"));
  return data?.data??data;
 }finally{clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}
async function load(ticker,{signal}={}){
 const code=String(ticker||"").trim();
 if(!/^\d{4,6}$/.test(code))throw Error(t("請輸入有效公司代號","Enter a valid ticker"));
 const base="/api/financial/companies/"+encodeURIComponent(code);
 const settled=await Promise.allSettled([
  api(base+"/card",signal),
  api(base+"/metrics?latest_only=false&limit=500",signal),
  api(base+"/material-events",signal),
  api(base+"/historical-evidence",signal)
 ]);
 if(signal?.aborted)throw new DOMException('Cancelled','AbortError');
 const [original,metrics,events,archive]=settled.map(x=>x.status==="fulfilled"?x.value:null);
 const card={...(original||{})};
 if(archive?.company_name){
  if(!card.company_name||card.company_name===code)card.company_name=archive.company_name;
  if(!card.subindustry)card.subindustry=archive.subindustry;
  if(!arr(card.key_metrics).length&&!arr(metrics?.metrics).length)card.key_metrics=archive.key_metrics;
  if(!arr(card.investor_conferences).length)card.investor_conferences=archive.investor_conferences;
  if(!arr(card.material_events).length)card.material_events=archive.material_events;
  if(!arr(card.sources).length)card.sources=archive.sources;
  card.annual_scores=archive.annual_scores;
  card.announcement_comparison=archive.announcement_comparison;
  card.related_news=archive.related_news;
 }
 if(!original&&!metrics&&!archive?.company_name)throw Error(t("本次未取得公司資料","Company data could not be retrieved"));
 return{
  ticker:code,card:card||{},metrics:metrics||{},events:arr(events).length?arr(events):arr(card.material_events),
  fetchedAt:new Date().toISOString(),
  partial:!card||!metrics||!events
 };
}
function sheet(headers,rows){
 const container=el("div",null,"ft-sheet-scroll"),table=el("table",null,"ft-sheet-table");
 const head=el("thead"),tr=el("tr");headers.forEach(v=>tr.appendChild(el("th",v)));head.appendChild(tr);table.appendChild(head);
 const body=el("tbody");
 rows.forEach(row=>{const line=el("tr");row.forEach((v,i)=>line.appendChild(el(i===0?"th":"td",v??"—")));body.appendChild(line);});
 table.appendChild(body);container.appendChild(table);return container;
}
function section(title){
 const sec=el("section",null,"ft-live-section");sec.appendChild(el("h3",title));return sec;
}
function render(container,result,opts={}){
 if(!container)return;
 const {ticker,card,metrics,events}=result;
 const snapshot=card.financial_snapshot||{},analysis=Object.keys(snapshot).length?snapshot:card;
 container.hidden=false;container.replaceChildren();
 const root=el("div",null,"ft-live-report");container.appendChild(root);
 const evidenceRoot=opts.externalTarget||root;
 const top=el("div",null,"ft-live-heading");
 const intro=el("div");const name=card.company_name||snapshot.company_name||window.FTCompanies?.get?.(ticker)?.name||ticker;intro.appendChild(el("h2",name===ticker?ticker:name+"（"+ticker+"）"));
 intro.appendChild(el("p",t("歷史營運指標與官方公告","Historical operating metrics and disclosures")+" · "+(card.subindustry||analysis.subindustry||t("公司資料","Company data")),"ft-sheet-meta"));
 top.appendChild(intro);
 root.appendChild(top);
 const distinctMetricCount=new Set(arr(metrics.metrics).map(item=>String(item.metric_code||item.label||"")).filter(Boolean)).size;
 const triggeredCount=arr(card.rule_cards||analysis.rule_cards).filter(item=>item.triggered===true).length;
 const eventCount=events.length||arr(card.material_events).length;
 const atAGlance=el("div",null,"ft-live-at-a-glance");
 [
  [t("歷史財務指標","Historical metrics"),distinctMetricCount||arr(card.key_metrics).length],
  [t("觸發風險規則","Triggered screening rules"),arr(card.rule_cards||analysis.rule_cards).length?triggeredCount:"—"],
  ...(!opts.externalTarget?[[t("官方重大訊息","Official disclosures"),eventCount]]:[])
 ].forEach(([label,count])=>{
  const cardEl=el("div",null,"ft-live-glance-card");
  cardEl.appendChild(el("strong",String(count)));
  cardEl.appendChild(el("span",label));
  if(count!=="—"&&count>0||count===0&&label===t("觸發風險規則","Triggered screening rules"))atAGlance.appendChild(cardEl);
 });
 if(atAGlance.children.length)root.appendChild(atAGlance);
 const metricsList=arr(card.key_metrics||analysis.key_metrics);
 const metricRows=arr(metrics.metrics);
 const years=["2021FY","2022FY","2023FY","2024FY","2025FY"];
 const matrix=metricsList.length?metricsList.map(item=>[
   item.label||item.code, ...years.map(y=>num(item.period_values?.[y],item.unit)),item.unit||"—"
 ]):[];
 if(!matrix.length&&metricRows.length){
  const groups=new Map();
  metricRows.forEach(r=>{const code=String(r.metric_code||r.label||"");if(!code)return;
   if(!groups.has(code))groups.set(code,{label:r.label||code,unit:r.unit||"",periods:{}});
   groups.get(code).periods[r.period]=r.value;
  });
  for(const g of groups.values())matrix.push([g.label,...years.map(y=>num(g.periods[y],g.unit)),g.unit||"—"]);
 }
 const money=section(t("歷年財務指標","Historical financial metrics"));
 if(matrix.length){
  money.appendChild(sheet([t("項目","Metric"),...years.map(y=>y.slice(0,4)),t("單位","Unit")],matrix.slice(0,50)));
  const dl=el("button",t("下載目前表格","Download displayed table"),"ft-btn");dl.type="button";dl.addEventListener("click",()=>{
    const rows=[[t("項目","Metric"),...years.map(y=>y.slice(0,4)),t("單位","Unit")],...matrix.slice(0,50)];
    const csv="\ufeff"+rows.map(v=>v.map(x=>'"'+String(x??"").replaceAll('"','""')+'"').join(",")).join("\r\n");
    const blob=new Blob([csv],{type:"text/csv;charset=utf-8"});const href=URL.createObjectURL(blob),a=document.createElement("a");
    a.href=href;a.download=ticker+"_live_financial_metrics.csv";a.click();setTimeout(()=>URL.revokeObjectURL(href),500);
  });
  money.appendChild(dl);
 }
 if(matrix.length)root.appendChild(money);
 if(arr(card.annual_scores).length){const scores=section(t("歷年異常分數","Historical anomaly scores"));scores.appendChild(sheet(["期間","M-Score","F-Score"],card.annual_scores.map(r=>[r.period,num(r.m_score),num(r.f_score)])));root.appendChild(scores);}
 const rules=arr(card.rule_cards||analysis.rule_cards);
 if(rules.length){
  const sectionRules=section(t("財務風險規則","Financial screening rules"));
  const triggered=rules.filter(r=>r.triggered===true);
  sectionRules.appendChild(el("p",t("觸發","Triggered")+" "+triggered.length+" / "+rules.length+"　·　"+(analysis.rule_version||"—"),"ft-sheet-meta"));
  const list=triggered.length?triggered:rules.slice(0,8);
  sectionRules.appendChild(sheet([t("篩檢規則","Rule"),t("狀態","Status"),t("對應期間","Period")],list.map(r=>[
   r.name||r.rule_id||"—",r.triggered?t("觸發","Triggered"):t("未觸發","Not triggered"),arr(r.evidence_periods).join(", ")||"—"
  ])));
  const details=el("details");details.appendChild(el("summary",t("查看規則說明與門檻","Inspect rule criteria and thresholds")));
  list.slice(0,12).forEach(r=>{
   const block=el("div",null,"ft-live-rule");
   block.appendChild(el("strong",r.name||r.rule_id));
   if(r.explanation)block.appendChild(el("p",r.explanation));
   if(r.threshold_description)block.appendChild(el("p",r.threshold_description,"ft-sheet-meta"));
   details.appendChild(block);
  });
  sectionRules.appendChild(details);
  sectionRules.appendChild(el("p",t("規則是財務趨勢篩檢，不代表財報造假。","These are financial screening rules, not proof of false reporting."),"ft-sheet-meta"));
  root.appendChild(sectionRules);
 }
 const conferences=opts.includeConferences===false?[]:arr(card.investor_conferences);
 const conferenceSection=section(t("法說會／法人說明會","Investor conferences / IR"));
 if(conferences.length){
  conferenceSection.appendChild(sheet([t("活動日期","Event date"),t("法說會","Conference"),t("內容摘要","Summary")],conferences.slice(0,12).map(c=>[
   c.conference_date||"—",c.title||"—",
   c.document_text_preview||c.text|| (c.document_url?t("官方文件","Official document"):t("公告索引","Disclosure index"))
  ])));
  for(const item of conferences.slice(0,6)){
   const href=allowUrl(item.document_url||item.source_url);
   if(!href)continue;
   const a=el("a",(item.conference_date||t("日期未知","Undated"))+" · "+t("官方法說會","Official conference record"),"ft-inline-link");
   a.href=href;a.target="_blank";a.rel="noopener noreferrer";conferenceSection.appendChild(a);
   for(const [url,label] of [[item.reference_url,"公告內容"],[item.presentation_index,"簡報索引"]]){if(url){const u=new URL(url);if(u.protocol==="https:"){const link=el("a",label,"ft-inline-link");link.href=u.href;link.target="_blank";link.rel="noopener noreferrer";conferenceSection.appendChild(link);}}}
  }
  conferenceSection.appendChild(el("p",t("依公告及活動日期排列。","Listed by disclosure and event dates."),"ft-sheet-meta"));
 }
 if(conferences.length)evidenceRoot.appendChild(conferenceSection);
 if(events.length&&opts.includeDisclosures!==false){
  const eventsSection=section(t("官方重大訊息","Official material disclosures"));
  const table=sheet([t("日期","Date"),t("重大訊息","Announcement"),t("資料來源","Source")],events.slice(0,12).map(v=>[
   v.event_date||v.published_at||"—",(v.title||v.subject||"—")+(v.text?"｜"+v.text:""),v.source_name||"TWSE"
  ]));eventsSection.appendChild(table);
  const sources=[...new Set(events.map(ev=>allowUrl(ev.source_url||ev.official_url||"")).filter(Boolean))].slice(0,3);
  for(const href of sources){const a=el("a",t("查看交易所公開資訊","View exchange disclosure source"),"ft-inline-link");a.href=href;a.target="_blank";a.rel="noopener noreferrer";eventsSection.appendChild(a);}
  evidenceRoot.appendChild(eventsSection);
 }
 const sync=card.material_event_status;
 if(sync&&typeof sync==="object"&&opts.includeDisclosures!==false){
  evidenceRoot.appendChild(el("p",t("重大訊息最後查詢：","Disclosures last checked: ")+(sync.last_checked_at?String(sync.last_checked_at).slice(0,19):"—"),"ft-sheet-meta"));
 }
 const origin=arr(card.sources||analysis.sources);
 if(origin.length){
  const sources=section(t("財報來源","Financial report sources"));
  sources.appendChild(sheet([t("年度","Fiscal year"),t("來源","Document"),t("狀態","Status")],origin.slice(0,16).map(v=>[
   v.period||"—",v.source_name||"MOPS",v.status||"—"
  ])));
  const links=el("div",null,"ft-live-source-links");
  origin.slice(0,8).forEach((v,i)=>{const url=allowUrl(v.source_url);
   if(!url)return;
   const a=el("a",String(v.period||i+1)+" "+t("官方來源","Official source"),"ft-inline-link");
   a.href=url;a.target="_blank";a.rel="noopener noreferrer";links.appendChild(a);
  });
  sources.appendChild(links);root.appendChild(sources);
 }
 if(opts.includeNews!==false&&arr(card.related_news).length){
  const news=section(t("相關歷史財經新聞","Related historical financial news"));
  for(const a of card.related_news){
   const article=el("article",null,"ft-mini-card"),link=el("a",a.title,"ft-inline-link");link.href=a.url;link.target="_blank";link.rel="noopener noreferrer";
   article.append(link,el("p",a.published_at+" · "+a.source,"ft-sheet-meta"),el("p",a.lead));
   const m=a.model_result||{};
   if(m.status==="screened"){
    article.appendChild(el("strong",m.label==="rumor_like"?t("疑似不實訊息","Potentially false message"):t("未辨識為不實訊息","Not classified as false")));
    const d=el("details");d.appendChild(el("summary",t("模型判斷依據","Model evidence")));
    for(const f of arr(m.feature_evidence))d.appendChild(el("p",f.term+" · "+Number(f.contribution).toFixed(5)+" · "+f.normalized_excerpt,"ft-sheet-meta"));
    d.appendChild(el("p",t("分析範圍：新聞摘要","Input: article summary"),"ft-sheet-meta"));article.appendChild(d);
   }
   news.appendChild(article);
  }
  evidenceRoot.appendChild(news);
 }
 if(typeof opts.claim==="string"&&opts.claim.trim()){
  const inquiry=section(t("輸入內容","Submitted claim"));
  inquiry.appendChild(el("p",opts.claim.slice(0,1700)));
  inquiry.appendChild(el("p",t("此區僅提供公司財務與官方公告證據；主張核驗結論以獨立查證結果為準。","This section presents company financial and disclosure evidence only; see the separate claim verification result for the verdict."),"ft-sheet-meta"));
  root.appendChild(inquiry);
 }
 if(typeof analysis.summary==="string"&&analysis.summary.trim()){
  const details=el("details");details.className="ft-live-technical";
  details.appendChild(el("summary",t("查看分析摘要","View analysis summary")));
  details.appendChild(el("p",analysis.summary));
  root.appendChild(details);
 }

}
window.FTLiveFinancial={load,render};
})();