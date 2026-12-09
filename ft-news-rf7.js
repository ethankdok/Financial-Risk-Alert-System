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
 const head=el("div",null,"rf7-head");head.append(el("h2",t("新聞風險總覽","News risk overview")),el("span",t("Random Forest · 7X · 研究模型","Random Forest · 7X · Research model"),"rf7-tag"));box.append(head);return box;
}
function note(box,msg){box.append(el("p",msg,"rf7-note"));}
function pending(ticker,period){seq++;last=null;const box=section();if(box)note(box,t("已選擇 "+ticker+" · "+(period||"—")+"，請執行分析或等待資料讀取。","Selected "+ticker+" · "+(period||"—")+". Run analysis or wait for data."));}
function render(data){
 const box=section();if(!box)return;
 const prefix=[data.ticker,data.period].filter(Boolean).join(" · ");
 if(data.status!=="available"||!Number.isFinite(data.score)){
  const reason=data.reason==="no_verified_feature_snapshot"?t("此公司與期間尚未取得符合訓練定義的七項特徵。","No verified seven-feature snapshot for this company and period."):t("模型或經驗證的特徵資料尚未就緒。","Model or verified feature data is not available.");
  note(box,prefix+" · "+reason);return;
 }
 note(box,prefix+" · "+data.industry+" · "+t("預測目標季度","Target quarter")+" · "+t("觀察期間：","Observation window: ")+data.window_start+" – "+data.window_end);
 const grid=el("div",null,"rf7-summary"),score=el("div",null,"rf7-card"),peer=el("div",null,"rf7-card");
 score.append(el("h3",t("整體新聞風險分數","Overall news risk score")));
 const gauge=el("div",null,"rf7-gauge");gauge.style.setProperty("--rf7-angle",Math.max(0,Math.min(100,data.score))*1.8+"deg");
 const gaugeValue=el("div",null,"rf7-gauge-value");gaugeValue.append(el("strong",num(data.score)),el("span"," / 100"));gauge.append(gaugeValue);score.append(gauge);
 const scale=el("div",null,"rf7-scale");scale.append(el("span",t("0 較低訊號","0 Lower signal")),el("span",t("100 較高訊號","100 Higher signal")));score.append(scale);
 score.append(el("p",t("未校準的風險代理分數，並非財報造假機率。","Uncalibrated risk proxy, not a probability of fraud."),"rf7-note"));
 score.append(el("p",t("訓練中位數基準：","Median-reference baseline: ")+num(data.baseline_score)+" · "+t("已觀測特徵：","Measured features: ")+data.observed_features+"/7","rf7-note"));
 peer.append(el("h3",t("同產業風險位置","Industry-relative risk")));
 const p=data.peer||{};
 if(p.status==="available"){
  peer.append(el("div","P"+num(p.percentile),"rf7-big"),el("p",t("樣本排名（高至低）：","Sample rank (high to low): ")+p.rank+" / "+p.n+(p.ties>1?t("（並列 "+p.ties+" 家）"," ("+p.ties+" tied)"):""),"rf7-rank"));
  const rail=el("div",null,"rf7-percentile");const dot=el("span");dot.style.left=Math.max(0,Math.min(100,p.percentile))+"%";rail.append(dot);peer.append(rail);
  const ends=el("div",null,"rf7-scale");ends.append(el("span","P0"),el("span","P100"));peer.append(ends);
  peer.append(el("p",t("同業樣本中位數：","Peer sample median: ")+num(p.median)+" · "+t("僅比較同期間、同資料來源、七項特徵完整的公司。","Comparable complete-feature companies in the same window and source set."),"rf7-note"));
 }else{peer.append(el("div","—","rf7-big"),el("p",t("暫無可比較排名","Comparable ranking unavailable"),"rf7-rank"),el("p",t("須有完整七項特徵且至少五家可比較公司；不以財報模型排名替代。","Requires seven observed features and at least five comparable companies; financial-model rankings are not substituted."),"rf7-note"));}
 grid.append(score,peer);box.append(grid);
 const features=Array.isArray(data.features)?data.features:[];
 const impacts=el("section",null,"rf7-card rf7-impacts");
 impacts.append(el("h3",t("哪些訊號影響分數？","What drives the score?")),el("p",t("正值推高分數，負值降低分數。各項貢獻加總＋中位數基準＝整體分數。","Positive contributions raise the score; negative contributions lower it. Contributions plus the median-reference baseline equal the score."),"rf7-note"));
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
 const evidence=el("details",null,"rf7-card rf7-evidence");evidence.append(el("summary",t("訊號來源與新聞證據","Signal sources and news evidence")));
 const items=Array.isArray(data.evidence)?data.evidence:[];
 if(!items.length)note(evidence,t("尚未提供與此特徵快照配對的原文證據。","No source excerpts were supplied with this feature snapshot."));
 for(const e of items){
  const a=el("article",null,"rf7-evidence-item");a.append(el("small",e.published_date+" · "+label(e.feature)+(e.event_type?" · "+e.event_type:"")));
  const link=el("a",e.title||t("查看來源","View source"));try{const u=new URL(e.source_url);if(u.protocol==="https:"){link.href=u.href;link.target="_blank";link.rel="noopener noreferrer";}}catch(_){}a.append(link);
  if(e.excerpt)a.append(el("p",e.excerpt));
  if(e.amount_text)a.append(el("small",t("原文金額（非直接模型特徵）：","Source amount (not a direct model feature): ")+e.amount_text));
  evidence.append(a);
 }
 box.append(evidence);
 const method=el("details",null,"rf7-method");method.append(el("summary",t("分數定義與模型資訊","Score definition and model information")),
 el("p",t("分數為 Random Forest 未校準的風險代理輸出 × 100，並非財報造假機率。個別解釋為固定訓練中位數參考向量的精確 Shapley 分解（128種特徵組合），不代表因果效果。","Score = uncalibrated Random Forest proxy × 100, not fraud probability. Exact fixed-median Shapley allocation over 128 coalitions is not causal.")),
 el("p",t("研究模型：179家公司（7個正例、172個暫定負例），4折交叉驗證 Recall 28.57%、F1 33.33%、AP 27.04%。首次公開揭露日期尚未完全核實。","Research model: 179 companies (7 positive, 172 provisional negative), 4-fold CV recall 28.57%, F1 33.33%, AP 27.04%. First public revelation dates remain incompletely verified.")));
 box.append(method);
}
async function load(ticker,period){
 const id=++seq;last=null;const box=section();if(!box)return;
 if(!/^\d{4,6}$/.test(ticker||"")||!/^20\d{2}Q[1-4]$/.test(period||"")){note(box,t("請選擇公司與目標季度。","Select a company and target quarter."));return;}
 note(box,t("正在取得新聞風險特徵與同業資料…","Loading news risk features and peers…"));
 try{
  const r=await fetch("/api/financial/news-rf7/companies/"+encodeURIComponent(ticker)+"/"+encodeURIComponent(period),{credentials:"same-origin",cache:"no-store"});
  if(!r.ok)throw Error("request failed");const p=await r.json();if(!p.success)throw Error("request failed");
  if(id!==seq)return;last=p.data;render(last);
 }catch(_){if(id===seq){last={ticker,period,status:"unavailable"};render(last);}}
}
window.FTNewsRF7={load,pending,render};
document.addEventListener("ft:languagechange",()=>{if(last)render(last);});
})();
