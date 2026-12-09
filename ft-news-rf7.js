/* News risk overview; separate from the financial classifier. All data are server supplied. */
(function(){
"use strict";
const t=(zh,en)=>window.FTLocale?.language?.()==="en"?en:zh;
const el=(tag,text,cls)=>{const x=document.createElement(tag);if(text!=null)x.textContent=String(text);if(cls)x.className=cls;return x;};
const labels={
 negative_news_ratio:["負面新聞比例","Negative news ratio","負面報導占比","Share of negative coverage"],
 sentiment_mean:["平均情緒","Average sentiment","整體文字情緒傾向","Overall textual sentiment"],
 uncertainty_tone:["不確定語氣","Uncertainty tone","不確定性語詞密度","Uncertainty-language intensity"],
 litigious_tone:["法律與訴訟語氣","Litigious tone","法律、訴訟相關語詞密度","Legal-language intensity"],
 risk_event_count:["風險事件次數","Risk event count","辨識的風險事件數","Count of risk events"],
 sentiment_change:["情緒變化","Sentiment change","歷史情緒變動","Change in sentiment"],
 sentiment_volatility:["情緒波動","Sentiment volatility","情緒分數離散程度","Variation in sentiment"]
};
const label=k=>labels[k]?t(...labels[k].slice(0,2)):k;
const num=(x,d=1)=>Number.isFinite(x)?x.toFixed(d):"—";
const signed=x=>Number.isFinite(x)?(x>0?"+":"")+x.toFixed(2):"—";
const node=()=>document.getElementById("ft-news-rf7");
let seq=0,last=null;
function section(){
 const box=node();if(!box)return null;box.replaceChildren();
 const head=el("div",null,"rf7-head");head.append(el("h2",t("風險分析結果","Risk analysis results")));box.append(head);return box;
}
function note(box,msg){box.append(el("p",msg,"rf7-note"));}
function gauge(score){
 const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");
 svg.setAttribute("viewBox","0 0 320 208");svg.setAttribute("class","rf7-needle-gauge");
 svg.setAttribute("role","img");svg.setAttribute("aria-label",Number.isFinite(score)?t("風險分數 ","Risk score ")+num(score)+"/100":t("尚無分數","No score available"));
 const add=(tag,attrs,txt)=>{const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));if(txt!=null)e.textContent=txt;svg.append(e);return e;};
 const point=(a,r)=>[160+r*Math.cos(a*Math.PI/180),144-r*Math.sin(a*Math.PI/180)];
 const arc=(a,b)=>{const p=point(a,111),q=point(b,111);return "M"+p.join(" ")+" A111 111 0 0 1 "+q.join(" ");};
 // A continuous score scale, not validated clinical-style risk categories.
 const palette=["#80a6aa","#a2b6a1","#d1b584","#c99161","#b66856"];
 for(let i=0;i<5;i++)add("path",{d:arc(180-i*36,180-(i+1)*36),stroke:palette[i],"stroke-width":17,fill:"none","stroke-linecap":"butt",opacity:Number.isFinite(score)?1:.4});
 for(const v of [1,25,50,75,100]){
  const a=180*(1-(v-1)/99),p=point(a,94),q=point(a,87),l=point(a,78);
  add("line",{x1:p[0],y1:p[1],x2:q[0],y2:q[1],stroke:"#7c8e98","stroke-width":1.2});
  add("text",{x:l[0],y:l[1]+4,"text-anchor":"middle","font-size":11,fill:"currentColor"},String(v));
 }
 if(Number.isFinite(score)){
  const a=180*(1-(Math.max(1,Math.min(100,score))-1)/99),p=point(a,93);
  add("line",{x1:160,y1:144,x2:p[0],y2:p[1],stroke:"#193d50","stroke-width":4,"stroke-linecap":"round"});
  add("circle",{cx:160,cy:144,r:7,fill:"#193d50"});add("circle",{cx:160,cy:144,r:3,fill:"white"});
 }
 add("text",{x:160,y:190,"text-anchor":"middle","font-size":35,"font-weight":700,fill:"currentColor"},Number.isFinite(score)?num(score):"—");
 add("text",{x:160,y:205,"text-anchor":"middle","font-size":11,fill:"#526476"},"/ 100");
 return svg;
}
const displayScore=raw=>Number.isFinite(raw)?1+0.99*raw:null;
function scoreCard(score,data){
 const card=el("section",null,"rf7-forecast-score");
 card.append(el("h3",t("未來財報不實風險分數","Future financial misstatement risk score")),gauge(score));
 const scale=el("div",null,"rf7-forecast-scale");scale.append(el("span",t("較低風險訊號","Lower risk signal")),el("span",t("較高風險訊號","Higher risk signal")));card.append(scale);
 note(card,t("分數越高，風險訊號越強。分數用於輔助查核。","Higher scores indicate stronger risk signals for review."));
 if(data&&Number.isFinite(score))note(card,t("參考基準：","Reference baseline: ")+num(displayScore(data.baseline_score),2)+" · "+t("實際觀測特徵：","Measured features: ")+data.observed_features+"/7");
 return card;
}
function pending(ticker,period){seq++;last=null;const box=section();if(box){note(box,t("請選擇企業及預測目標季度，執行風險預警。","Select a company and target quarter, then assess risk."));box.append(scoreCard(null));sourceDirectory(box,null);}}
function sourceDirectory(box,data){
 const panel=el("section",null,"rf7-card rf7-source-directory");panel.id="ft-rf7-sources";panel.dataset.ftSection="資料來源";panel.dataset.ftSectionEn="Data sources";
 panel.append(el("h3",t("資料來源與擷取紀錄","Data sources and collection records")));
 const groups=new Map();
 for(const e of (Array.isArray(data?.evidence)?data.evidence:[])){
  try{const u=new URL(e.source_url);if(u.protocol!=="https:")continue;
   if(!groups.has(u.hostname))groups.set(u.hostname,{publisher:e.publisher||u.hostname,links:new Map()});
   groups.get(u.hostname).links.set(u.href,e.title||u.href);
  }catch(_){}
 }
 if(groups.size){
  note(panel,t("以下為本次特徵快照附有連結的原始資料，不代表完整下載量。","Linked source records for this feature snapshot, not total collection volume."));
  for(const [host,g] of groups){const row=el("div",null,"rf7-source-row");row.append(el("strong",g.publisher),el("small",host+" · "+g.links.size+t(" 筆已連結資料"," linked records")));
   for(const [href,title] of g.links){const a=el("a",title+" ↗");a.href=href;a.target="_blank";a.rel="noopener noreferrer";row.append(a);}
   panel.append(row);
  }
 }else note(panel,t("尚未取得本次預測的實際原始資料連結。","No actual source links available for this forecast."));
 if(data?.window_end)note(panel,t("資料觀察期間：","Observation window: ")+data.window_start+" – "+data.window_end);
 if(data?.source_set_id)note(panel,t("來源集合版本：","Source set version: ")+data.source_set_id);
 const refs=el("details",null,"rf7-reference-links");refs.append(el("summary",t("官方資料查詢入口（不代表本次已擷取）","Official reference portals (not evidence of collection)")));
 for(const [name,url] of [["公開資訊觀測站 MOPS","https://mops.twse.com.tw/"],["TWSE OpenAPI","https://openapi.twse.com.tw/"],["TPEx OpenAPI","https://www.tpex.org.tw/openapi/"]]){
  const a=el("a",name+" ↗");a.href=url;a.target="_blank";a.rel="noopener noreferrer";refs.append(a);
 }
 panel.append(refs);box.append(panel);
}
function render(data){
 const box=section();if(!box)return;
 const prefix=[data.ticker,data.period].filter(Boolean).join(" · ");
 if(data.status!=="available"||!Number.isFinite(data.score)){
  const reason=data.reason==="no_verified_feature_snapshot"?t("此公司與期間尚未取得符合訓練定義的七項特徵。","No verified seven-feature snapshot for this company and period."):t("模型或經驗證的特徵資料尚未就緒。","Model or verified feature data is not available.");
  note(box,prefix+" · "+reason);box.append(scoreCard(null));sourceDirectory(box,data);return;
 }
 const now=new Date(Date.now()+8*3600000),current=now.getUTCFullYear()*4+Math.floor(now.getUTCMonth()/3);
 const target=Number(data.period.slice(0,4))*4+Number(data.period.slice(-1))-1;
 note(box,[data.company_name,prefix,target>current?t("未來季度預警","Future-quarter forecast"):t("歷史時點回測","Historical as-of assessment")].filter(Boolean).join(" · "));
 note(box,t("新聞與重大訊息觀察期間：","News and disclosure observation window: ")+data.window_start+" – "+data.window_end);
 box.append(scoreCard(Number.isFinite(data.display_score)?data.display_score:displayScore(data.score),data));
 const features=(Array.isArray(data.features)?data.features:[]).map(f=>({...f,contribution:Number.isFinite(f.contribution)?0.99*f.contribution:null}));
 const impacts=el("section",null,"rf7-card rf7-impacts");impacts.id="ft-rf7-drivers";impacts.dataset.ftSection="主要預警訊號";impacts.dataset.ftSectionEn="Key warning signals";
 impacts.append(el("h3",t("主要預警訊號與特徵貢獻","Key warning signals and feature contributions")),el("p",t("正值推高分數，負值降低分數。各項貢獻加總＋中位數基準＝整體分數。","Positive contributions raise the score; negative contributions lower it. Contributions plus the median-reference baseline equal the score."),"rf7-note"));
 const measured=features.filter(f=>!f.imputed);
 const top=measured.filter(f=>f.contribution>1e-9).sort((a,b)=>b.contribution-a.contribution).slice(0,3);
 const chips=el("div",null,"rf7-chips");for(const f of top)chips.append(el("span",label(f.feature)+" "+signed(f.contribution), "rf7-chip"));
 if(top.length)impacts.append(chips);else note(impacts,t("沒有觀測到高於基準的正向分數貢獻。","No observed positive score contribution relative to the reference."));
 const max=Math.max(0.01,...features.map(f=>Math.abs(f.contribution||0)));
 const list=el("div",null,"rf7-feature-list");
 for(const f of features){
  const row=el("div",null,"rf7-feature"),name=el("div",null,"rf7-feature-name");
  name.append(el("strong",label(f.feature)),el("small",(labels[f.feature]?t(labels[f.feature][2],labels[f.feature][3]):"")+" · "+(f.imputed?t("缺值／中位數補值","Missing / median imputed"):t("觀測值 ","Observed ")+num(f.value,4))+" · "+t("基準 ","Ref. ")+num(f.reference_value,4)));
  const track=el("div",null,"rf7-diverging"),bar=el("i");const w=50*Math.abs(f.contribution||0)/max;bar.style.width=w+"%";bar.style.left=(f.contribution<0?50-w:50)+"%";bar.className=f.contribution<0?"rf7-neg":"rf7-pos";track.append(bar);track.setAttribute("aria-label",label(f.feature)+" "+signed(f.contribution));
  row.append(name,track,el("strong",signed(f.contribution),f.contribution>0?"rf7-positive":"rf7-negative"));list.append(row);
 }
 impacts.append(list);box.append(impacts);
 const details=el("section",null,"rf7-card rf7-feature-details");
 details.append(el("h3",t("風險特徵計算明細","Risk feature details")));
 note(details,t("原始特徵值、基準值、實際輸入與對本次分數的影響。缺值以訓練中位數補值時會標示。","Observed feature, reference, effective input and signed contribution. Median imputation is explicitly indicated."));
 const wrap=el("div",null,"rf7-table-scroll"),table=el("table",null,"rf7-detail-table");
 const tr=el("tr");for(const h of [t("分析指標","Feature"),t("觀測值","Observed"),t("參考基準","Reference"),t("實際輸入","Effective input"),t("分數影響","Score impact")])tr.append(el("th",h));
 const thead=el("thead");thead.append(tr);table.append(thead);const tbody=el("tbody");
 for(const key of Object.keys(labels)){
  const f=features.find(x=>x.feature===key);if(!f)continue;
  const r=el("tr"),name=el("td");name.append(el("strong",label(key)),el("small",t(labels[key][2],labels[key][3])));r.append(name);
  for(const v of [f.imputed?t("缺值","Missing"):num(f.value,4),num(f.reference_value,4),num(f.imputed?f.reference_value:f.value,4),signed(f.contribution)])r.append(el("td",v));
  tbody.append(r);
 }
 table.append(tbody);wrap.append(table);details.append(wrap);box.append(details);
 const evidence=el("section",null,"rf7-card rf7-evidence");evidence.id="ft-rf7-evidence";evidence.dataset.ftSection="新聞與重大訊息證據";evidence.dataset.ftSectionEn="News and disclosure evidence";evidence.append(el("h3",t("新聞與重大訊息證據","News and material disclosure evidence")));
 const items=Array.isArray(data.evidence)?data.evidence:[];
 if(!items.length)note(evidence,t("尚未提供與此特徵快照配對的原文證據。","No source excerpts were supplied with this feature snapshot."));
 for(const e of items){
  const a=el("article",null,"rf7-evidence-item");a.append(el("small",[e.published_date,e.publisher,e.source_type==="disclosure"?t("重大訊息","Disclosure"):e.source_type==="news"?t("財經新聞","Financial news"):"",label(e.feature),e.event_type].filter(Boolean).join(" · ")));
  const link=el("a",e.title||t("查看來源","View source"));try{const u=new URL(e.source_url);if(u.protocol==="https:"){link.href=u.href;link.target="_blank";link.rel="noopener noreferrer";}}catch(_){}a.append(link);
  if(e.excerpt)a.append(el("p",e.excerpt));
  if(e.amount_text)a.append(el("small",t("原文金額（非直接模型特徵）：","Source amount (not a direct model feature): ")+e.amount_text));
  evidence.append(a);
 }
 box.append(evidence);sourceDirectory(box,data);
 const method=el("details",null,"rf7-method");method.append(el("summary",t("分數定義與模型資訊","Score definition and model information")),
 el("p",t("顯示分數 = 1 + 99 × Random Forest 未校準的正類模型輸出，特徵貢獻同步按 0.99 換算；不是財報造假機率。個別解釋為固定訓練中位數參考向量的精確 Shapley 分解（128種特徵組合），不代表因果效果。","Displayed score = 1 + 99 × uncalibrated Random Forest positive-class output; contributions are scaled by 0.99. It is not a fraud probability. Exact fixed-median Shapley allocation over 128 coalitions is not causal.")),
 el("p",t("研究模型：179家公司（7個正例、172個暫定負例），4折交叉驗證 Recall 28.57%、F1 33.33%、AP 27.04%。首次公開揭露日期尚未完全核實。","Research model: 179 companies (7 positive, 172 provisional negative), 4-fold CV recall 28.57%, F1 33.33%, AP 27.04%. First public revelation dates remain incompletely verified.")));
 box.append(method);
}
async function load(ticker,period,companyName){
 const id=++seq;last=null;const box=section();if(!box)return;
 if(!/^\d{4,6}$/.test(ticker||"")||!/^20\d{2}Q[1-4]$/.test(period||"")){note(box,t("請選擇公司與目標季度。","Select a company and target quarter."));return;}
 note(box,t("正在讀取預測截止日前的新聞與重大訊息特徵…","Loading pre-cutoff news and disclosure features…"));box.append(scoreCard(null));
 try{
  const r=await fetch("/api/financial/news-rf7/companies/"+encodeURIComponent(ticker)+"/"+encodeURIComponent(period),{credentials:"same-origin",cache:"no-store"});
  if(!r.ok)throw Error("request failed");const p=await r.json();if(!p.success)throw Error("request failed");
  if(id!==seq)return;last={...p.data,company_name:companyName};render(last);
 }catch(_){if(id===seq){last={ticker,period,status:"unavailable"};render(last);}}
}
window.FTNewsRF7={load,pending,render};
document.addEventListener("ft:languagechange",()=>{if(last)render(last);});
})();
