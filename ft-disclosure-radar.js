/* Disclosure risk radar: render the exported index, never recompute or blend it. */
(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
const el=(tag,txt,cls)=>{const n=document.createElement(tag);if(txt!=null)n.textContent=String(txt);if(cls)n.className=cls;return n;};
const levels={low:["較低","Low","近期公告的訊號與過往異常紀錄差異較大。","Recent disclosures differ from past abnormal cases."],medium:["中等","Medium","近期公告有部分訊號與過往異常紀錄相似。","Some recent signals resemble past abnormal cases."],elevated:["偏高","Elevated","近期公告出現與過往財報異常紀錄相似的訊號，建議加強關注。","Recent signals resemble past abnormal financial reporting cases; review closely."],high:["高","High","近期公告出現多項與過往財報異常紀錄相似的訊號，建議優先關注。","Several recent signals resemble past abnormal cases; prioritize review."]};
const levelLabels={low:["未見明顯異常訊號","No clear abnormal signals"],medium:["未見明顯異常訊號","No clear abnormal signals"],elevated:["需留意","Monitor"],high:["高度留意","High attention"]};
const levelText=m=>t(...levelLabels[m.level]);
const names={filing_correction:"更正／補正類公告",governance_change:"財會或稽核主管、董事、會計師異動",financing:"增資、借款、公司債、資金貸與",related_party:"關係人／子公司相關公告",credit_loss:"信用損失、呆帳、減損",revenue:"營收與訂單",investment:"投資併購",legal:"訴訟裁罰",clarification:"澄清媒體報導",market_attention:"注意股處置股",inventory:"存貨跌價",outlook:"展望財測"};
function featureName(key){
 if(window.FTLocale?.language?.()==="en")return key;
 if(key==="risk_event_count")return "風險類事件總數";
 const m=/^(bd_)?w(\d+)_(.+)$/.exec(key);if(!m)return key;
 const [,body,n,kind]=m,p="近 "+n+" 天"+(body?"公告內文":"");
 if(kind.startsWith("topic_")&&names[kind.slice(6)])return p+names[kind.slice(6)];
 const common={n:"重大訊息則數",risk_event_count:"風險類事件數",sentiment_mean:"平均情緒",negative_news_ratio:"負面文字比例",uncertainty_tone:"不確定語氣",litigious_tone:"法律與訴訟語氣",sentiment_change:"情緒變化",sentiment_volatility:"情緒波動"};
 const bd={n_amounts:"提到的金額筆數",amount_log10_max:"提到的最大金額",counterparties:"交易對象數",pct_max:"提到的最大百分比",related_flag:"涉及關係人的公告",cat_related_party:"涉及關係人的公告"};
 return (body?bd[kind]:common[kind])?p+(body?bd[kind]:common[kind]):key;
}
const companyName=(ticker,period,name)=>ticker==="3191"&&/^20\d{2}Q[1-4]$/.test(period)?(period<="2023Q3"?"和進":"雲嘉南"):name;
const fmt=v=>Number.isInteger(v)?String(v):String(Number(v.toFixed(2)));
const validModel=m=>m&&Number.isFinite(m.index)&&m.index>=0&&m.index<=100&&Object.hasOwn(levels,m.level)&&m.level===(m.index>=95?"high":m.index>=80?"elevated":m.index>=50?"medium":"low");
function normalizeScores(data,ticker,mode="historical_backtest"){
 if(!Array.isArray(data?.scores))throw Error("contract");
 const seen=new Set();
 const rows=data.scores.map(r=>{
  if(String(r.ticker)!==ticker||!/^20\d{2}Q[1-4]$/.test(r.target_quarter)||seen.has(r.target_quarter)||(!(mode==="prospective"&&r.eligible===false)&&!validModel(r.headline))||typeof r.cutoff!=="string"||!/^20\d{2}-\d{2}-\d{2}T/.test(r.cutoff))throw Error("contract");
  const target=r.target_quarter,start=target.slice(0,4)+"-"+String(1+3*(Number(target[5])-1)).padStart(2,"0")+"-01";
  if(r.cutoff.slice(0,10)>=start||!Number.isFinite(Date.parse(r.cutoff)))throw Error("contract");
  if(r.content!=null&&!validModel(r.content))throw Error("contract");
  if(mode==="prospective"&&(r.analysis_mode!==mode||typeof r.eligible!=="boolean"||typeof r.preliminary!=="boolean"||typeof r.seen_in_training!=="boolean"||typeof r.as_of!=="string"||(r.eligible===false&&(r.headline!=null||r.content!=null))))throw Error("contract");
  seen.add(target);return r;
 });
 return rows.sort((a,b)=>b.target_quarter.localeCompare(a.target_quarter));
}
async function request(path,signal,method="GET"){
 const r=await fetch("/api/research/risk/"+path,{credentials:"same-origin",cache:"no-store",signal,method});
 if(!r.ok){const e=Error("HTTP "+r.status);e.status=r.status;try{e.detail=(await r.json()).detail;}catch(_){}throw e;}
 const p=await r.json();if(p?.success!==true||!p.data)throw Error("contract");return p.data;
}
async function company(ticker,signal,mode="historical_backtest"){
 if(!/^\d{4,6}$/.test(ticker))throw Error("ticker");
 const d=await request((mode==="prospective"?"forecast/":"companies/")+encodeURIComponent(ticker),signal);
 return {...d,scores:normalizeScores(d,ticker,mode)};
}
const stages={queued:["正在等待查詢…","Waiting for query…"],fetching:["正在取得公開資訊觀測站公告…","Retrieving MOPS disclosures…"],scoring:["正在計算預警指標…","Calculating warning indicators…"],saving:["正在整理結果…","Preparing results…"]};
async function liveCompany(ticker,target,controller){
 const signal=controller.signal;let job,token;
 const stop=()=>{if(job?.job_id)request("forecast/jobs/"+job.job_id+"/cancel",undefined,"POST").catch(()=>{});};
 signal.addEventListener("abort",stop,{once:true});
 try{
  job=await request("forecast/"+encodeURIComponent(ticker)+"/jobs?target_quarter="+encodeURIComponent(target),undefined,"POST");
  if(signal.aborted){stop();throw new DOMException("Cancelled","AbortError");}
  if(job.status!=="completed")token=window.FTProcessing?.begin(t("正在分析公開重大訊息…","Analyzing disclosures…"),{controller});
  const start=Date.now();
  while(["queued","running"].includes(job.status)){
   if(signal.aborted)throw new DOMException("Cancelled","AbortError");
   if(stages[job.stage])window.FTProcessing?.update(t(...stages[job.stage]),token);
   if(Date.now()-start>180000){stop();throw Error("timeout");}
   await new Promise(resolve=>setTimeout(resolve,1000));
   if(signal.aborted)throw new DOMException("Cancelled","AbortError");
   job=await request("forecast/jobs/"+job.job_id,signal);
  }
  if(signal.aborted||job.status==="cancelled")throw new DOMException("Cancelled","AbortError");
  if(job.status!=="completed"){const e=Error(job.message||"Forecast unavailable");e.status=job.error_status||503;e.detail=job.message;throw e;}
  if(job.record?.target_quarter!==target)throw Error("contract");
  return {scores:normalizeScores({scores:[job.record]},ticker,"prospective")};
 }catch(e){if(!signal.aborted&&job?.job_id&&["queued","running"].includes(job.status))stop();throw e;}
 finally{signal.removeEventListener("abort",stop);if(token!=null)window.FTProcessing?.finish(token);}
}
const canShow=(row,mode)=>!!(row&&validModel(row.headline)&&(mode!=="prospective"||(row.analysis_mode==="prospective"&&row.eligible===true&&row.seen_in_training===false)));
const nextQuarter=()=>{const d=new Date(Date.now()+8*3600000),n=d.getUTCFullYear()*4+Math.floor(d.getUTCMonth()/3)+1;return Math.floor(n/4)+"Q"+(n%4+1);};
const rowStatus=(row,mode)=>mode==="prospective"&&row?.seen_in_training===true?t("此公司曾納入模型訓練，請使用歷史回測查看樣本外結果。","Company included in training; use historical out-of-fold results."):mode==="prospective"&&row?.eligible===false?t("資料尚未符合分析條件","Data not eligible for analysis")+(row.reason?"："+row.reason:""):t("尚無可用預警資料","Forecast unavailable");
function gauge(m,small=false){
 const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");svg.setAttribute("viewBox","0 0 320 180");svg.setAttribute("class","radar-gauge"+(small?" radar-gauge-small":""));svg.setAttribute("role","img");svg.setAttribute("aria-label",t("預警等級：","Warning level: ")+levelText(m));
 function add(tag,attrs,txt){const n=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));if(txt!=null)n.textContent=txt;svg.append(n);return n;}
 const point=(v,r)=>[160+r*Math.cos(Math.PI*(1-v/100)),144-r*Math.sin(Math.PI*(1-v/100))];
 const bounds=[0,80,95,100],colors=["#77a7a1","#d2a15f","#b85c50"];
 for(let i=0;i<3;i++){const p=point(bounds[i],116),q=point(bounds[i+1],116);add("path",{d:"M"+p.join(" ")+" A116 116 0 0 1 "+q.join(" "),stroke:colors[i],"stroke-width":17,fill:"none"});}
 const needle=add("line",{x1:160,y1:144,x2:68,y2:144,stroke:"#193d50","stroke-width":4,"stroke-linecap":"round",class:"radar-needle"});
 needle.style.setProperty("--needle-angle",m.index*1.8+"deg");
 add("circle",{cx:160,cy:144,r:6,fill:"#193d50"});return svg;
}
function modelPanel(model,small=false){
 const box=el("section",null,"radar-model"+(small?" radar-secondary":""));
 box.append(el("h2",small?t("公告內文模型（實驗版）","Disclosure body model (experimental)"):t("預警等級","Warning level")),gauge(model,small));
 const badge=el("div",levelText(model),"radar-level radar-"+model.level);box.append(badge);
 const details=accordion(small?t("公告內文模型詳細資料","Body model details"):t("詳細資料","Details"));details.appendContent(el("p",t("排名位置：","Ranking position: ")+fmt(model.index)+" / 100","radar-rank-position"));return [box,details];
}
function driverPanel(model){
 const p=el("section",null,"radar-panel");p.append(el("h2",t("模型注意到的訊號","Signals identified by the model")));
 const drivers=(Array.isArray(model.drivers)?model.drivers:[]).filter(d=>typeof d.feature==="string"&&Number.isFinite(d.push)&&d.push>0).sort((a,b)=>b.push-a.push).slice(0,5);
 if(!drivers.length){p.append(el("p",t("目前無主要推高訊號。","No primary upward signals.")));return p;}
 const max=drivers[0].push;
 for(const d of drivers){const row=el("div",null,"radar-driver");const label=el("span",featureName(d.feature));if(Number.isFinite(d.value))label.append(el("small",t("特徵值：","Feature value: ")+fmt(d.value),"radar-driver-value"));row.append(label);const track=el("div",null,"radar-track"),bar=el("i");bar.style.width=100*d.push/max+"%";track.append(bar);row.append(track);p.append(row);}
 return p;
}

/* Presentation only: classify within the full feature array of each model. */
function featureEffect(push,max){
 if(max<0.0001)return "minor";
 const threshold=max*0.1;
 // Tolerate floating-point rounding at the exact 10% boundary.
 const boundary=threshold-Number.EPSILON*max;
 return push>=boundary?"raises":push<=-boundary?"lowers":"minor";
}
function featureDetails(row){
 const models=[["headline",row.headline,t("重大訊息標題模型","Disclosure headline model")],["content",row.content,t("公告內文模型","Disclosure body model")]]
  .map(([key,model,label])=>{
   const items=Array.isArray(model?.features)?model.features.filter(f=>f&&typeof f.feature==="string"&&f.feature.length>0&&Number.isFinite(f.push)).slice().sort((a,b)=>Math.abs(b.push)-Math.abs(a.push)):[];
   return {key,label,items,max:items.length?Math.abs(items[0].push):0};
  }).filter(m=>m.items.length);
 if(!models.length)return null;
 const panel=accordion(t("特徵明細","Feature details"));panel.classList.add("radar-feature-details");
 panel.appendContent(el("p",t("影響代表：把這個特徵換成一般水準後，預警指數會下降或上升多少。數值只用於研究驗證，供核對參考。","Effect indicates how much the warning index would decrease or increase if the feature were replaced with its typical value. Values are provided for research validation and reference."),"radar-feature-note"));
 let model=models[0],all=false;
 const controls=el("div",null,"radar-feature-controls");
 const filterLabel=el("label",null,"radar-feature-filter"),filter=el("input");filter.type="checkbox";
 filterLabel.append(filter,el("span",t("只看有影響的","Only meaningful effects")));
 if(models.length>1){
  const label=el("label",null,"radar-feature-model-select"),select=el("select",null,"ft-select");
  label.append(el("span",t("模型","Model")));
  for(const m of models){const option=el("option",m.label);option.value=m.key;select.append(option);}
  select.addEventListener("change",()=>{model=models.find(m=>m.key===select.value)||models[0];all=false;draw();});
  label.append(select);controls.append(label);
 }else controls.append(el("span",model.label,"radar-feature-model-name"));
 controls.append(filterLabel);panel.appendContent(controls);
 const missing=el("details",null,"radar-feature-missing");panel.appendContent(missing);
 const table=el("div",null,"radar-feature-table");table.setAttribute("role","table");table.setAttribute("aria-label",t("特徵明細","Feature details"));
 const footer=el("div",null,"radar-feature-footer"),count=el("span",null,"radar-feature-count"),toggle=el("button",null,"ft-btn radar-feature-toggle");toggle.type="button";
 count.setAttribute("role","status");footer.append(count,toggle);panel.appendContent(table,footer,missing);
 const captions=[t("特徵名稱","Feature"),t("本公司","This company"),t("一般水準","Typical"),t("影響","Effect")];
 const groupKeys=["30","90","365","other"];
 const groupTitle=k=>k==="other"?t("其他","Other"):t("近 "+k+" 天","Last "+k+" days");
 const groupFor=f=>/^(?:bd_)?w(30|90|365)_/.exec(f.feature)?.[1]||"other";
 const number=v=>Number.isFinite(v)?fmt(v):"—";
 function draw(){
  const absent=model.items.filter(f=>f.value===null&&f.typical===null&&f.importance===0);
  const present=model.items.filter(f=>!absent.includes(f));
  missing.replaceChildren();missing.hidden=absent.length===0;missing.open=false;
  if(absent.length){missing.append(el("summary",t("另有 "+absent.length+" 個欄位目前沒有資料",absent.length+" additional fields have no data")));const list=el("ul",null,"radar-feature-missing-list");for(const f of absent)list.append(el("li",featureName(f.feature)+" —"));missing.append(list);}
  const eligible=filter.checked?present.filter(f=>featureEffect(f.push,model.max)!=="minor"):present;
  const visible=all?eligible:eligible.slice(0,12);
  table.replaceChildren();
  if(visible.length){
   const head=el("div",null,"radar-feature-row radar-feature-head");head.setAttribute("role","row");
   for(const label of captions){const cell=el("div",label);cell.setAttribute("role","columnheader");head.append(cell);}table.append(head);
   for(const key of groupKeys){
    const features=visible.filter(f=>groupFor(f)===key);if(!features.length)continue;
    const group=el("div",null,"radar-feature-group");group.setAttribute("role","rowgroup");
    const groupRow=el("div",null,"radar-feature-group-row");groupRow.setAttribute("role","row");
    const heading=el("div",groupTitle(key),"radar-feature-group-title");heading.setAttribute("role","cell");heading.setAttribute("aria-colspan","4");groupRow.append(heading);group.append(groupRow);
    for(const f of features){
     const line=el("div",null,"radar-feature-row radar-feature-item");line.setAttribute("role","row");line.dataset.feature=f.feature;
     const name=el("div",featureName(f.feature),"radar-feature-name");name.setAttribute("role","cell");
     if(f.feature.startsWith("bd_"))name.append(el("small",t("公告內文","Disclosure body"),"radar-feature-body-tag"));
     const cell=(value,label,cls)=>{const n=el("div",null,cls);n.setAttribute("role","cell");n.append(el("span",label,"radar-feature-mobile-label"),el("span",value,"radar-feature-value"));return n;};
     const type=featureEffect(f.push,model.max);
     const effectText=type==="raises"?t("推高","Raises"):type==="lowers"?t("拉低","Lowers"):t("影響很小","Minor");
     const effect=el("div",null,"radar-feature-effect radar-feature-"+type);effect.setAttribute("role","cell");effect.append(el("span",captions[3],"radar-feature-mobile-label"));
     const sign=el("span",type==="raises"?"↑":type==="lowers"?"↓":"−","radar-feature-sign");sign.setAttribute("aria-hidden","true");
     const effectLabel=el("span",null,"radar-feature-effect-label");effectLabel.append(sign,el("span",effectText));effect.append(effectLabel);if(type==="minor"&&Number.isFinite(f.value)&&Number.isFinite(f.typical))effect.append(el("small",t("這項訊號目前影響接近一般水準","This signal has little effect relative to its typical value"),"radar-feature-explanation"));
     if(model.max>=0.0001){const track=el("div",null,"radar-track radar-feature-track"),bar=el("i");track.setAttribute("aria-hidden","true");bar.style.width=(100*Math.abs(f.push)/model.max)+"%";track.append(bar);effect.append(track);}
     line.append(name,cell(number(f.value),captions[1],"radar-feature-number"),cell(number(f.typical),captions[2],"radar-feature-number"),effect);
     group.append(line);
    }
    table.append(group);
   }
  }else table.append(el("p",t("目前沒有符合篩選條件的特徵。","No features match this filter."),"radar-feature-empty"));
  count.textContent=t("顯示 "+visible.length+" / "+eligible.length+" 個特徵","Showing "+visible.length+" / "+eligible.length+" features");
  toggle.hidden=eligible.length<=12;toggle.setAttribute("aria-expanded",String(all));
  toggle.textContent=all?t("收合至前 12 個特徵","Show top 12 features"):t("顯示全部 "+eligible.length+" 個特徵","Show all "+eligible.length+" features");
 }
 filter.addEventListener("change",draw);
 toggle.addEventListener("click",()=>{all=!all;draw();});
 draw();return panel;
}

function accordion(title){const d=el("details",null,"radar-panel radar-collapse ft-accordion");d.append(el("summary",title));const body=el("div",null,"ft-accordion-body");d.append(body);d.appendContent=(...nodes)=>body.append(...nodes);return d;}

function disclosureLink(url,label){
 if(typeof url!=="string"||!url)return null;
 try{const u=new URL(url);if(u.protocol!=="https:"||u.username||u.password)return null;const link=el("a",label);link.href=u.href;link.target="_blank";link.rel="noopener noreferrer";return link;}catch(_){return null;}
}
function semanticSignals(row){
 const data=row.semantic;
 if(!data||!Array.isArray(data.axes)||!data.axes.length)return null;
 const threshold=Number.isFinite(data.threshold)&&data.threshold>=0&&data.threshold<=1?data.threshold:null;
 const panel=accordion(t("語意訊號","Semantic signals"));panel.classList.add("radar-semantic");
 panel.appendContent(el("p",t("比對近一年重大訊息標題與 8 類風險概念的語意相似度，僅用來說明，不影響預警指數。","Compares the semantic similarity of disclosure titles from the past year with eight risk concepts for explanation only; it does not affect the warning index."),"radar-semantic-note"));
 if(data.axes.every(a=>a.n_close===0))panel.appendContent(el("p",t("近一年的公告中，沒有與這 8 類概念特別接近的標題。","No disclosure titles in the past year closely match these eight concepts."),"radar-semantic-empty"));
 if(threshold!==null){const legend=el("div",null,"radar-semantic-legend");legend.append(el("span",null,"radar-semantic-legend-mark"),el("span",t("相似度門檻：","Similarity threshold: ")+threshold.toFixed(2)));panel.appendContent(legend);}
 const list=el("div",null,"radar-semantic-list");
 data.axes.forEach((axis,i)=>{
  const entry=el("div",null,"radar-semantic-entry"),line=el("div",null,"radar-semantic-row");
  line.append(el("span",t(axis.label_zh||axis.axis,axis.label_en||axis.axis),"radar-semantic-label"));
  const similarity=axis.similarity_365,valid=Number.isFinite(similarity)&&similarity>=0&&similarity<=1;
  const measure=el("div",null,"radar-semantic-measure");
  if(valid){
   const track=el("div",null,"radar-semantic-track"),bar=el("span",null,"radar-semantic-bar");
   bar.style.width=(similarity*100)+"%";if(threshold!==null&&similarity>=threshold)bar.classList.add("is-close");
   track.append(bar);
   if(threshold!==null){const mark=el("span",null,"radar-semantic-mark");mark.style.left=(threshold*100)+"%";track.append(mark);}
   track.setAttribute("aria-hidden","true");measure.append(track);
  }
  measure.append(el("span",valid?similarity.toFixed(2):"—","radar-semantic-value"));line.append(measure);
  const tail=el("div",null,"radar-semantic-tail");
  const count=Number.isInteger(axis.n_close)&&axis.n_close>0?axis.n_close:0;
  if(count){
   const button=el("button",null,"radar-semantic-toggle");button.type="button";
   const label=el("span",t("相關公告","Related disclosures")),chevron=el("span","⌄","radar-semantic-chevron");chevron.setAttribute("aria-hidden","true");button.append(label,chevron);
   const matches=el("div",null,"radar-semantic-matches");matches.id="radar-semantic-matches-"+i;matches.hidden=true;
   button.setAttribute("aria-expanded","false");button.setAttribute("aria-controls",matches.id);
   for(const m of (Array.isArray(axis.matches)?axis.matches.slice(0,3):[])){
    const item=el("div",null,"radar-semantic-match");
    item.append(el("span",m.title||"","radar-semantic-title"),el("time",typeof m.published_at==="string"?m.published_at.slice(0,10):"—"));
    const link=disclosureLink(m.source_url,t("公開資訊觀測站","MOPS"));if(link)item.append(link);matches.append(item);
   }
   button.addEventListener("click",()=>{const open=button.getAttribute("aria-expanded")==="true";button.setAttribute("aria-expanded",String(!open));matches.hidden=open;});
   tail.append(button);
   if(count>3)tail.append(el("small",t("另有 "+(count-3)+" 則",(count-3)+" more"),"radar-semantic-more"));
   line.append(tail);entry.append(line,matches);
  }else{tail.append(el("span",t("無接近的公告","No close disclosures"),"radar-semantic-none"));line.append(tail);entry.append(line);}
  list.append(entry);
 });
 panel.appendContent(list);return panel;
}

function cardPanel(){
 const d=accordion(t("預警等級如何判定？","How is this warning index calculated?"));
 d.appendContent(el("p",t("預警等級依研究驗證分數的相對位置判定，供查核參考。","Warning levels are based on relative validation scores and support further review.")),el("div",null,"radar-card-info"));
 return d;
}
function renderCard(root,card){
 const out=root.querySelector(".radar-card-info");if(!out)return;out.replaceChildren();
 // The model card schema was not supplied. Read only named fields; never fill missing metrics with invented numbers.
 const list=el("dl",null,"radar-card-list");
 const add=(label,v)=>{if(v===null||v===undefined)return;const display=Array.isArray(v)?v.join(" – "):typeof v==="object"?JSON.stringify(v):String(v);list.append(el("dt",label),el("dd",display));};
 const scalar=(obj,keys)=>keys.map(k=>obj?.[k]).find(v=>v!==undefined&&v!==null);
 add(t("驗證方式","Validation"),typeof card?.validation==="string"&&card.validation.startsWith("leave-one-industry-out")?t("留一產業交叉驗證（樣本外預測）","Leave-one-industry-out (out-of-fold)"):scalar(card,["validation","validation_method","cv_method"]));
 for(const [key,title] of [["headline",t("標題主模型","Headline model")],["content",t("公告內文模型","Body model")]]){
  const m=card?.[key]||card?.models?.[key],metric=m?.metrics??card?.metrics?.[key]??(key==="headline"?card?.metrics:null);
  add(title+" · "+t("回測 AUC","Backtest AUC"),scalar(metric,["macro_roc_auc","auc","roc_auc","roc_auc_score"]));
  add(title+" · "+t("信賴區間","Confidence interval"),scalar(metric,["auc_ci","auc_ci95","roc_auc_ci","confidence_interval","ci95"]));
 }
 if(list.children.length)out.append(list);else out.append(el("p",t("模型資訊尚未提供。","Model card information is not available.")));
}
let generation=0,controller=null,lastData=null,lastTicker="",lastName="",card=null,selected="",root,mode="prospective";
function sourcePanel(row){
 const d=accordion(t("資料來源與擷取紀錄","Sources and collection records"));
 d.appendContent(el("p",t("公開資訊觀測站重大訊息｜觀察截止：","MOPS disclosures | cutoff: ")+row.cutoff.slice(0,10)));
 if(Number.isInteger(row.n_events))d.appendContent(el("p",t("重大訊息資料筆數：","Disclosure records: ")+row.n_events));
 const a=el("a","公開資訊觀測站 MOPS ↗");a.href="https://mops.twse.com.tw/";a.target="_blank";a.rel="noopener noreferrer";d.appendContent(a);
 // The specified export has no article-level evidence. Only display exact records if provided.
 const records=Array.isArray(row.evidence)?row.evidence.filter(e=>{const at=e.published_at||e.published_date;return typeof at==="string"&&Number.isFinite(Date.parse(at))&&Date.parse(at)<=Date.parse(row.cutoff);}):[];
 if(records.length){
  const e=accordion(t("顯示最近 "+records.length+" 筆，共 "+(Number.isInteger(row.n_events)?row.n_events:records.length)+" 筆","Showing "+records.length+" of "+(Number.isInteger(row.n_events)?row.n_events:records.length)+" disclosures"));
  const list=el("div",null,"radar-source-list"),years=new Map();
  for(const r of records){const year=(r.published_at||r.published_date).slice(0,4);if(!years.has(year))years.set(year,[]);years.get(year).push(r);}
  for(const [year,items] of years){
   const heading=el("h4",year,"radar-source-year");
   const link=items.map(r=>disclosureLink(r.source_url,t("公開資訊觀測站年度列表","MOPS annual disclosure list"))).find(Boolean);
   if(link)heading.append(link);list.append(heading);
   for(const r of items){const item=el("div",null,"radar-source");item.append(el("small",r.published_at||r.published_date||""),el("span",r.title||""));list.append(item);}
  }
  e.appendContent(list);d.appendContent(e);
 }
 return d;
}
function render(row){
 if(!root)return;root.replaceChildren();
 const name=companyName(lastTicker,row.target_quarter,lastData?.company_name||lastName);
 const input=document.getElementById("ft-radar-company");if(input)input.value=lastTicker+(name&&name!==lastTicker?" "+name:"");
 const meta=el("div",null,"radar-meta");meta.append(el("strong",[lastTicker,name&&name!==lastTicker?name:"",row.target_quarter].filter(Boolean).join(" · ")),el("span",t("資訊截止日：","Information cutoff: ")+row.cutoff.slice(0,10)+" "+t("（該季開始前）","(before quarter start)")));root.append(meta);
 const scope=el("p",mode==="prospective"?(row.preliminary?t("截至 "+row.as_of+" 的初步預警","Preliminary warning as of "+row.as_of):t("截至 "+row.as_of+" 的預警","Warning as of "+row.as_of)):t("資料範圍：研究樣本歷史回測","Scope: historical research backtest"),"radar-provisional");root.append(scope);
 if(canShow(row,mode)){root.append(...modelPanel(row.headline),driverPanel(row.headline));if(row.content)root.append(...modelPanel(row.content,true));const features=featureDetails(row);if(features)root.append(features);const semantic=semanticSignals(row);if(semantic)root.append(semantic);}
 else root.append(el("p",rowStatus(row,mode),"radar-state"));
 root.append(sourcePanel(row),cardPanel());
 if(card)renderCard(root,card);
 const url=new URL(location.href);url.searchParams.set("ticker",lastTicker);url.searchParams.set("period",row.target_quarter);url.searchParams.set("mode",mode);history.replaceState(null,"",url);
}
function status(message,retry=false){
 root.replaceChildren();const p=el("div",null,"radar-state");p.append(el("p",message));if(retry){const b=el("button",t("重試","Retry"),"ft-btn ft-btn-primary");b.type="button";b.addEventListener("click",()=>load(lastTicker,selected,lastName));p.append(b);}root.append(p);
}
function skeleton(){root.replaceChildren();const d=el("div",null,"radar-skeleton");d.setAttribute("aria-busy","true");for(let i=0;i<3;i++)d.append(el("div",null,"radar-placeholder"));d.append(el("p",t("讀取預警資料…","Loading warning data…")));root.append(d);}
function updateQuarter(requested){
 const p=document.getElementById("ft-radar-quarter"),field=document.getElementById("ft-radar-quarter-field");p.replaceChildren();
 for(const r of lastData.scores){const o=el("option",r.target_quarter);o.value=r.target_quarter;p.append(o);}
 const exact=lastData.scores.find(r=>r.target_quarter===requested);
 if(requested&&!exact){selected=requested;field.hidden=false;const o=el("option",requested+" "+t("（無資料）","(unavailable)"));o.value=requested;p.append(o);p.value=requested;status(t("研究樣本中沒有這家公司的該季度預警資料","No research score for this company and quarter"));return;}
 const row=exact||lastData.scores[0];field.hidden=lastData.scores.length<=1;
 if(row){p.value=row.target_quarter;selected=row.target_quarter;render(row);}else status(t("研究樣本中沒有這家公司的預警資料","No warning data for this company in the research sample"));
}
async function load(ticker,period,name){
 const id=++generation;controller?.abort();controller=new AbortController();lastTicker=ticker;lastName=name||ticker;selected=period||"";lastData=null;card=null;document.getElementById("ft-radar-quarter-field").hidden=true;skeleton();
 try{
  const d=mode==="prospective"?await liveCompany(ticker,nextQuarter(),controller):await company(ticker,controller.signal,mode);if(id!==generation)return;lastData=d;
  updateQuarter(mode==="prospective"?nextQuarter():period);
  request("model-card",controller.signal).then(x=>{if(id===generation){card=x;renderCard(root,x);}}).catch(()=>{if(id===generation)renderCard(root,{});});
 }catch(e){if(id!==generation)return;if(e.name==="AbortError"){status(t("已取消本次查詢","Query cancelled"),true);return;}status(e.status===503?(mode==="prospective"?(e.detail||t("目前無法取得公告資料，請稍後再試","Disclosures temporarily unavailable. Try again.")):t("模型尚未匯出","Model not exported")):e.status===429?t("查詢次數過多，請稍後再試","Too many queries. Please try again shortly."):e.status===404?(mode==="prospective"?t("這家公司尚無未來季度預警資料","No future-quarter warning data"):t("研究樣本中沒有這家公司的預警資料","No warning data for this company in the research sample")):e.message==="contract"?t("預警資料格式尚未更新","Warning data format needs updating"):t("暫時無法讀取預警資料","Could not load warning data"),mode==="prospective"||![404,503].includes(e.status));}
}
function init(){
 root=document.getElementById("ft-disclosure-radar");if(!root)return;
 const form=document.getElementById("ft-radar-form"),input=document.getElementById("ft-radar-company"),list=document.getElementById("ft-radar-suggestions"),period=document.getElementById("ft-radar-quarter");
 const params=new URLSearchParams(location.search);
 const modeSelect=document.getElementById("ft-radar-mode");mode=params.get("mode")==="historical_backtest"?"historical_backtest":"prospective";modeSelect.value=mode;
 modeSelect.addEventListener("change",()=>{mode=modeSelect.value;if(lastTicker)load(lastTicker,null,lastName);});
 const record=()=>{const raw=input.value.trim();const code=raw.match(/^(\d{4,6})(?:\s|$)/)?.[1]||(/^(和進|和進電子|雲嘉南|雲嘉南科技|雲科)$/.test(raw)?"3191":null);return code?(window.FTCompanies?.get(code)||{ticker:code,name:code}):window.FTCompanies?.findInText?.(raw);};
 window.FTCompanies?.attachAutocomplete({input,list,choose:r=>{input.value=r.ticker+" "+r.name;}});
 form.addEventListener("submit",e=>{e.preventDefault();const r=record();if(!r){input.setCustomValidity(t("請輸入正確股票代號","Enter a valid ticker"));input.reportValidity();input.setCustomValidity("");return;}input.value=r.ticker+(r.name!==r.ticker?" "+r.name:"");window.FTCompanies?.addRecent(r);load(r.ticker,null,r.name);});
 period.addEventListener("change",()=>{if(lastData)updateQuarter(period.value);});
 document.getElementById("ft-forecast-follow").addEventListener("click",async()=>{const r=record(),s=document.getElementById("ft-forecast-follow-status");if(!r){s.textContent=t("請先選擇公司","Select a company first");return;}try{if(!await window.MemberAuth.getMember()){location.href="login.html?next="+encodeURIComponent("financial-risk-forecast.html?ticker="+r.ticker);return;}const d=await window.MemberAuth.api("/api/member/watchlist");if(!(d.items||[]).some(x=>String(x.ticker)===r.ticker))await window.MemberAuth.api("/api/member/watchlist",{method:"POST",body:JSON.stringify({ticker:r.ticker,company_name:r.name,alert_enabled:true})});s.textContent=t("已加入追蹤","Added to watchlist");}catch(_){s.textContent=t("儲存失敗，請重試","Could not save; retry");}});
 const code=params.get("ticker");if(/^\d{4,6}$/.test(code||"")){const r=window.FTCompanies?.get(code);input.value=code+(r?.name?" "+r.name:"");load(code,params.get("period"),r?.name||code);}else status(t("輸入股票代號，查看各季度財報公布前的預警指數","Enter a stock ticker to see pre-quarter warning indices"));
 document.addEventListener("ft:languagechange",()=>{if(lastData)updateQuarter(selected);});
}
window.FTDisclosureRadar={company,normalizeScores,validModel,featureName,gauge,levels,fmt,companyName,canShow,nextQuarter,rowStatus,levelText,liveCompany};
document.addEventListener("DOMContentLoaded",init);
})();
