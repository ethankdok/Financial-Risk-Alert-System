/* On-demand official financial and news analysis. Server states drive progress. */
(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
const base="/api/financial/live-query/jobs";
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;};
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const states={
 company:()=>t("正在核對上市櫃公司資料…","Verifying official company directory…"),
 download:j=>t("正在下載與解析 "+j.required_periods[j.index]+" 合併 XBRL（"+(j.index+1)+"/"+j.required_periods.length+"）…","Downloading and parsing "+j.required_periods[j.index]+" XBRL ("+(j.index+1)+"/"+j.required_periods.length+")…"),
 calculate:()=>t("正在計算八大財務面向與歷年指標…","Calculating financial indicators…"),
 model:()=>t("正在進行特徵離散化及 DT／SVM 風險辨識…","Grading features and evaluating DT/SVM risk…"),
 news:()=>t("正在擷取外部財經新聞…","Retrieving financial news…"),
 screen:()=>t("正在執行 Cofacts 新聞辨識模型…","Evaluating news with Cofacts…"),
 disclosures:()=>t("正在擷取官方重大訊息…","Retrieving official disclosures…"),
 conferences:()=>t("正在核對法說會及官方文件…","Retrieving investor conferences and documents…"),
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
async function run(ticker,{period,reportType="quarter",signal,onProgress=()=>{}}={}){
 let id=null,finished=false,cancelPromise=null;
 const cancel=()=>{if(id&&!cancelPromise&&!finished)cancelPromise=cancelJob(id);};
 const cancelled=async()=>{
  cancel();const confirmed=cancelPromise?await cancelPromise:false;
  const e=new DOMException(confirmed?"Backend task cancelled":"Backend cancellation not confirmed","AbortError");
  e.backendCancelled=confirmed;throw e;
 };
 signal?.addEventListener("abort",cancel,{once:true});
 const closePage=()=>{if(id&&!finished)navigator.sendBeacon?.(base+"/"+id+"/cancel","");};
 window.addEventListener("pagehide",closePage);
 try{
  if(signal?.aborted)throw new DOMException("Cancelled before start","AbortError");
  onProgress(states.company());
  // Do not abort job creation: capture the server ID even if the user cancels during startup.
  let j=await api("","POST",{ticker:String(ticker),period:period||null,report_type:reportType});id=j.id;
  if(signal?.aborted)return await cancelled();
  for(let i=0;i<20&&j.state!=="complete";i++){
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
 }finally{signal?.removeEventListener("abort",cancel);window.removeEventListener("pagehide",closePage);}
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
function renderModels(target,models,period,reportType="quarter"){
 const rows=Array.isArray(models)?models:[],valid=rows.filter(m=>m.report_type===reportType&&m.status==="ok"&&["Y","N"].includes(m.prediction));
 const block=el("section",null,"ft-live-section ft-dual-model");block.id="ft-dual-model-risk";block.dataset.ftSection="財報不實風險預測";block.dataset.ftSectionEn="Misstatement risk prediction";
 block.appendChild(el("h3",t("財報不實風險預測","Financial misstatement risk prediction")));
 block.appendChild(el("p",period+" · "+t("依訓練完成的分類模型預測","Trained classifier output"),"ft-sheet-meta"));
 const labels={operating_margin:"營業利益率",debt_ratio:"負債比率",cash_conversion_ratio:"現金轉換比率",Significant_Estimates:"重大會計估計",Foreign_Currencies:"外幣換算",Revenue_Recognition:"收入認列",Auditor_Report:"會計師報告",M_Score:"M-Score",F_Score:"F-Score"};
 const label=k=>{const name=k.replace(/_(JSD|Cosine)$/,"");return t(labels[name]||name,name)+k.slice(name.length).replace("_"," ");};
 const modelName=m=>m.report_type==="annual"?t("年報 Decision Tree","Annual Decision Tree"):t("季報 SVM","Quarterly SVM");
 const cards=el("div",null,"ft-result-cards ft-primary-classification");
 for(const kind of [reportType]){
  const m=valid.find(r=>r.report_type===kind),card=el("section",null,"ft-mini-card ft-model-classification "+(m?(m.prediction==="Y"?"ft-model-alert":"ft-model-neutral"):"ft-model-unavailable"));
  card.appendChild(el("h4",modelName({report_type:kind})));
  if(m){
   const y=m.prediction==="Y";
   card.append(el("strong",m.prediction,"ft-primary-yn"),el("p",y?t("模型預測有財報不實風險","Model flags misstatement risk"):t("模型未預測出財報不實風險","Model does not flag misstatement risk"),"ft-classification-verdict"),
   el("p",(m.reporting_period||period)+" · "+(m.source==="archived_research_features"?t("歷史特徵重新推論","Inference on archived features"):t("本次財報特徵","Current filing features")),"ft-sheet-meta"),
   el("p",t("實際觀測特徵：","Measured features: ")+m.observed_feature_count+"/"+m.feature_count,"ft-sheet-meta"));
  }else card.append(el("strong","—","ft-primary-yn"),el("p",t("未取得足夠特徵，無法分類","Insufficient measured features for classification"),"ft-sheet-meta"));
  cards.appendChild(card);
 }
 block.appendChild(cards);

 block.appendChild(el("p",t("Y 為模型警示；N 為未觸發模型警示，均非財報真偽的確定結論。","Y is a model flag; N is no model flag. Neither establishes whether a filing is false."),"ft-sheet-meta"));
 if(valid.length){
  const evidence=el("section",null,"ft-model-evidence");evidence.id="ft-model-evidence";evidence.dataset.ftSection="模型判斷依據";evidence.dataset.ftSectionEn="Model decision evidence";
  evidence.appendChild(el("h3",t("模型判斷依據","Model decision evidence")));
  const gradeSection=el("section",null,"ft-model-grades");gradeSection.id="ft-model-grades";gradeSection.dataset.ftSection="各特徵異常程度";gradeSection.dataset.ftSectionEn="Feature anomaly grades";
  gradeSection.append(el("h3",t("各特徵異常程度","Feature anomaly grades")),el("p",t("0／1／2 為訓練資料學得的低／中／高異常分級，非個別舞弊機率；補值另行標示。","0/1/2 are training-derived low/medium/high anomaly grades, not fraud probabilities. Imputed inputs are marked."),"ft-sheet-meta"));
  const gradeGrid=el("div",null,"ft-dual-feature-grid");
  for(const m of valid){
   const exp=m.explanation||{},name=modelName(m),e=el("section",null,"ft-fin-explain-card");e.appendChild(el("h4",name));
   if(exp.method==="decision_tree_path"){
    e.appendChild(el("p",t("實際決策路徑（依序套用以下條件）","Actual decision path (in traversal order)")));
    const path=Array.isArray(exp.path)?exp.path:[];
    if(path.length)e.appendChild(table([t("特徵","Feature"),t("模型輸入級別","Model input grade"),t("分裂條件","Split condition")],path.map(r=>[label(r.feature),fmt(r.grade)+(r.imputed?t("（補值）"," (imputed)"):""),(r.operator==="<="?"≤":">")+" "+fmt(r.threshold)])));
    e.appendChild(el("p",t("最終分類：","Final classification: ")+m.prediction+" · "+t("葉節點訓練樣本：","Training samples at leaf: ")+exp.leaf_samples,"ft-sheet-meta"));
   }else if(exp.method==="svm_grade_sensitivity"){
    e.append(el("p",t("SVM 決策邊際：","SVM decision margin: ")+fmt(exp.decision_margin), "ft-classification-verdict"),el("p",t("保持其他分級不變，逐一替換單一特徵的級別，依決策邊際最大變化量排序。正邊際傾向 Y，負邊際傾向 N。","Vary one feature grade at a time, holding all others fixed. Sorted by maximum change in margin. Positive margin favors Y, negative favors N."),"ft-sheet-meta"));
    e.appendChild(table([t("特徵","Feature"),t("目前級別","Current grade"),t("最大邊際變化","Max margin change"),"0","1","2"],(exp.features||[]).map(r=>[label(r.feature),fmt(r.grade)+(r.imputed?t("（補值）"," (imputed)"):""),fmt(r.max_margin_change),...r.alternatives.map(x=>x.prediction+" ("+fmt(x.margin)+")")])));
    e.appendChild(el("p",t("此為局部敏感度分析，不是 SHAP、因果關係或風險機率。","Local sensitivity, not SHAP, causation or probability."),"ft-sheet-meta"));
   }else e.appendChild(el("p",t("本次分類已取得，未取得模型解釋。","Classification obtained; explanation unavailable."),"ft-sheet-meta"));
   evidence.appendChild(e);
   const section=el("section",null,"ft-fin-explain-card");section.appendChild(el("h4",name));
   const grid=el("div",null,"ft-grade-grid");
   const grades=exp.effective_grades||Object.fromEntries(Object.entries(m.adaptive_grades||{}).map(([k,v])=>[k.replace(/__grade012$/,""),v]));
   for(const [feature,grade] of Object.entries(grades)){
    const missing=(m.imputed_features||[]).includes(feature),raw=m.features?.[feature],line=el("div",null,"ft-grade-row"),tag=el("span",null,"ft-grade-label");
    const level=grade===0?t("低","Low"):grade===1?t("中","Medium"):grade===2?t("高","High"):t("補值級別","Imputed grade");
    tag.append(el("strong",label(feature)),el("small",missing?t("訓練規則補值","Training-rule imputation"):fmt(raw)));
    const meter=el("span",null,"ft-grade-meter");meter.setAttribute("aria-label",String(grade)+" / 2");
    for(let n=0;n<3;n++)meter.appendChild(el("span",null,n<=grade?"ft-grade-on ft-grade-"+Math.floor(grade):""));
    line.append(tag,meter,el("span",fmt(grade)+" · "+level,"ft-grade-value"));grid.appendChild(line);
   }
   section.appendChild(grid);gradeGrid.appendChild(section);
  }
  gradeSection.appendChild(gradeGrid);block.append(evidence,gradeSection);
 }
 target.appendChild(block);return valid.length>0;
}
async function archivedModels(ticker,period,signal,reportType="quarter"){
 const response=await fetch("/api/financial/python/v1/company/"+encodeURIComponent(ticker)+"/"+encodeURIComponent(period)+"?report_type="+encodeURIComponent(reportType),{signal,cache:"no-store"});
 if(!response.ok)return [];
 const payload=await response.json();return payload.data?.risk_models||[];
}
function render(target,j,{externalTarget=null}={}){
 target.replaceChildren();
 const root=el("section",null,"ft-panel"),company=j.company||{},financial=j.financial||{},news=j.news||{};
 root.appendChild(el("h2",t("財報風險總覽","Financial risk overview")+"｜"+(company.name||j.ticker)+"（"+j.ticker+"）"));
 const periods=Array.isArray(j.periods)?j.periods:[],required=j.required_periods||[];
 const statusLabels={available:t("取得成功","Available"),missing:t("查無財報","Not found"),blocked:t("來源拒絕請求","Source refused"),network:t("連線失敗","Network error"),not_attempted:t("未繼續下載","Not attempted"),identity_rejected:t("身分／期間驗證未通過","Identity rejected"),extraction_error:t("解析失敗","Parse error"),missing_fields:t("欄位不足","Missing fields"),timeout_or_error:t("逾時／失敗","Timeout/error")};
 root.appendChild(el("p",j.period+"｜"+(j.report_type==="annual"?t("年報","Annual report"):t("季報","Quarterly report"))+"｜MOPS","ft-sheet-meta"));
 renderModels(root,j.risk_models,j.period,j.report_type||"quarter");
 const auxiliary=el("section",null,"ft-live-section");auxiliary.id="ft-current-financial-screening";auxiliary.dataset.ftSection="財務指標輔助篩檢";auxiliary.dataset.ftSectionEn="Supplementary financial screening";auxiliary.appendChild(el("h3",t("Beneish／Dechow 財務指標輔助篩檢","Beneish / Dechow supplementary screening")));root.appendChild(auxiliary);
 const modelValues=[{value:financial.beneish?.M_Score,cut:-1.78},{value:financial.dechow?.F_Score,cut:1}];
 const computable=modelValues.filter(m=>m.value!==null&&m.value!==undefined&&Number.isFinite(Number(m.value)));
 const flagged=computable.filter(m=>Number(m.value)>m.cut).length;
 const overview=el("div",null,"ft-fin-risk-overall "+(flagged?"alert":"neutral"));
 const title=computable.length<2?t("資料不足｜未完成雙模型判斷","Incomplete dual-model assessment"):flagged===2?t("兩項財務篩檢指標超標","Both financial screening indicators exceed cutoff"):flagged===1?t("一項財務篩檢指標超標","One financial screening indicator exceeds cutoff"):t("兩項財務篩檢指標未超標","Neither financial screening indicator exceeds cutoff");
 overview.append(el("div",title,"ft-fin-risk-level"),el("strong",flagged+" / "+computable.length),el("span",t("超標／可計算模型（共 2 組）","Flagged / computable models (2 total)"),"ft-sheet-meta"));
 if(computable.length)auxiliary.appendChild(overview);
 const scoreRow=el("div",null,"ft-result-cards ft-current-model-cards");
 for(const [name,model,field,cut] of [["Beneish M-Score",financial.beneish||{},"M_Score",-1.78],["Dechow F-Score",financial.dechow||{},"F_Score",1]]){
  const card=el("section",null,"ft-mini-card");card.append(el("h3",name),el("strong",fmt(model[field])),el("p",t("篩檢門檻：","Screening cutoff: ")+cut,"ft-sheet-meta"),el("p",model[field]==null?t("所需指標不完整","Required indicators incomplete"):Number(model[field])>cut?t("高於篩檢門檻","Above screening cutoff"):t("未高於篩檢門檻","Not above screening cutoff"),"ft-sheet-meta"));
  if(typeof model[field]==="number"&&Number.isFinite(model[field])){
   const value=model[field],pad=Math.max(Math.abs(value-cut)*.22,name.startsWith("Beneish")?.35:.2);
   let lo=Math.min(value,cut)-pad,hi=Math.max(value,cut)+pad;if(name.startsWith("Dechow"))lo=Math.max(0,lo);
   const pos=v=>100*(v-lo)/(hi-lo),gauge=el("div",null,"ft-fin-risk-gauge"),scale=el("div",null,"ft-fin-risk-scale"),marker=el("span",null,"ft-fin-risk-marker"),threshold=el("span",null,"ft-fin-risk-cut");
   scale.style.setProperty("--cut",pos(cut)+"%");marker.style.left=pos(value)+"%";marker.classList.add("ft-animated-marker");marker.style.setProperty("--ft-marker-target",pos(value)+"%");threshold.style.left=pos(cut)+"%";scale.append(marker,threshold);
   const bounds=el("div",null,"ft-fin-risk-bounds");bounds.append(el("span",fmt(lo)),el("span",t("門檻 ","Cutoff ")+cut),el("span",fmt(hi)));
   gauge.append(scale,bounds,el("p",t("與門檻差距：","Distance from cutoff: ")+(value>cut?"+":"")+fmt(value-cut),"ft-sheet-meta"));card.appendChild(gauge);
  }
  const details=el("details",null,"ft-method-details");details.appendChild(el("summary",t("查看各指標","View components")));
  details.appendChild(table([t("指標","Metric"),t("數值","Value")],Object.entries(model).map(([k,v])=>[k,fmt(v)])));card.appendChild(details);scoreRow.appendChild(card);
 }
 if(computable.length)auxiliary.appendChild(scoreRow);
 const historical=j.historical_financial?.scores||[];
 if(computable.length<2&&historical.length){const h=el("section",null,"ft-live-section");const latest=[...historical].reverse().find(r=>r.m_score!=null||r.f_score!=null);h.appendChild(el("h3",t("歷史財報異常分數","Historical financial anomaly scores")));if(latest){h.appendChild(el("p",latest.period+" · MOPS","ft-sheet-meta"));const cards=el("div",null,"ft-result-cards ft-current-model-cards");for(const [label,v,cut] of [["Beneish M-Score",latest.m_score,-1.78],["Dechow F-Score",latest.f_score,1]]){const c=el("section",null,"ft-mini-card");c.append(el("h3",label),el("strong",fmt(v)),el("p",t("篩檢門檻：","Screening cutoff: ")+cut,"ft-sheet-meta"));cards.appendChild(c);}h.appendChild(cards);}h.appendChild(table([t("財報期間","Reporting period"),"M-Score","F-Score"],historical.map(r=>[r.period,fmt(r.m_score),fmt(r.f_score)])));root.appendChild(h);}
 if(!computable.length&&!historical.length)root.appendChild(el("p",t("本次未能計算財務異常分數。","Financial anomaly scores could not be calculated."),"ft-sheet-meta"));
 const actions=el("div",null,"ft-snapshot-actions");
 const feedback=el("p",null,"ft-sheet-meta");feedback.setAttribute("role","status");
 const excel=el("a",t("下載 Excel 分析報告","Download Excel report"),"ft-btn ft-btn-primary");excel.href=base+"/"+encodeURIComponent(j.id)+"/excel";actions.appendChild(excel);
 const memberAction=(title,url,body,success)=>{const b=el("button",title,"ft-btn");b.type="button";b.addEventListener("click",async()=>{b.disabled=true;feedback.textContent=t("正在儲存…","Saving…");try{const r=await fetch(url,{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(r.status===401){feedback.replaceChildren(el("span",t("請先登入會員。","Please sign in. ")));const a=el("a",t("前往登入","Sign in"),"ft-inline-link");a.href="login.html?next="+encodeURIComponent("financial-audit.html?ticker="+j.ticker+"&period="+j.period+"&report_type="+(j.report_type||"quarter"));feedback.appendChild(a);return;}if(!r.ok)throw Error("Save failed");feedback.textContent=success;}catch(_){feedback.textContent=t("儲存未完成，請重試。","Could not save. Please retry.");}finally{b.disabled=false;}});actions.appendChild(b);};
 memberAction(t("儲存分析摘要","Save analysis summary"),"/api/member/analysis-history",{job_id:j.id},t("已儲存至我的分析紀錄。","Saved to My analyses."));
 memberAction(t("追蹤公司","Follow company"),"/api/member/watchlist",{ticker:j.ticker,alert_enabled:true},t("已加入追蹤公司。","Added to watchlist."));
 root.append(actions,feedback);
 const features=Array.isArray(financial.eight_features)?financial.eight_features:[];
 const featureArea=el("section",null,"ft-live-section");featureArea.id="ft-current-features";featureArea.dataset.ftSection="當期特徵風險分析";featureArea.dataset.ftSectionEn="Current feature risk analysis";
 featureArea.appendChild(el("h3",t("當期模型特徵分析","Current model feature analysis")));
 const specs=[
  {name:"Beneish",model:financial.beneish||{},weights:{DSRI:.920,GMI:.528,AQI:.404,SGI:.892,DEPI:.115,SGAI:-.172,LVGI:-.327,TATA:4.679}},
  {name:"Dechow",model:financial.dechow||{},weights:{RSST:.790,dAR:2.518,dInventory:1.191,soft_assets:1.979,dCash_sales:.171,dROA:-.932,actual_issuance:1.029}}
 ];
 const featureLabels={DSRI:"應收帳款指數",GMI:"毛利率指數",AQI:"資產品質指數",SGI:"銷售成長指數",DEPI:"折舊指數",SGAI:"銷管費用指數",LVGI:"財務槓桿指數",TATA:"總應計項目／資產",RSST:"RSST 應計項目",dAR:"應收帳款變動",dInventory:"存貨變動",soft_assets:"軟性資產比率",dCash_sales:"現金銷售變動",dROA:"資產報酬率變動",actual_issuance:"證券發行"};
 for(const spec of specs){
  const rows=Object.entries(spec.weights).map(([key,weight])=>{const raw=spec.model[key],value=typeof raw==="number"&&Number.isFinite(raw)?raw:null;return {key,weight,value,term:value===null?null:value*weight};});
  if(!rows.some(r=>r.value!==null))continue;
  const card=el("section",null,"ft-fin-explain-card");card.appendChild(el("h4",spec.name+" · "+t("特徵加權項","Weighted feature terms")));
  const scale=Math.max(.000001,...rows.map(r=>Math.abs(r.term||0)));
  const bars=el("div",null,"ft-fin-contributions");
  for(const row of rows.sort((a,b)=>Math.abs(b.term||0)-Math.abs(a.term||0))){
   const line=el("div",null,"ft-fin-contribution ft-static-contribution"),label=el("span",null,"ft-fin-term");
   label.append(el("strong",row.key),el("small",t(featureLabels[row.key]||row.key,row.key)+" · "+fmt(row.value)));
   const track=el("span",null,"ft-fin-contribution-track"),fill=el("span",null,"ft-fin-contribution-fill "+(row.term>=0?"up":"down"));
   fill.style.width=(Math.abs(row.term||0)/scale*50)+"%";if(row.term!==null)track.appendChild(fill);
   line.append(label,track,el("span",row.term===null?"—":(row.term>0?"+":"")+fmt(row.term),"ft-fin-contribution-value"));bars.appendChild(line);
  }
  card.appendChild(bars);
  card.appendChild(el("p",spec.name==="Dechow"?t("加權項以 F-Score 轉換前的 logit 表示。","Weighted terms are on the pre-transformation logit scale."):t("加權項為原始指標 × 模型係數。","Weighted term = feature × model coefficient."),"ft-sheet-meta"));
  featureArea.appendChild(card);
 }
 if(features.some(f=>f.value!==null&&f.value!==undefined)){featureArea.appendChild(el("h3",t("八大財務面向","Eight financial dimensions")));featureArea.appendChild(table([t("面向／指標","Dimension / metric"),j.period,t("單位","Unit")],features.map(f=>[f.dimension+"／"+f.label,fmt(f.value),f.unit])));}
 if(featureArea.children.length>1){featureArea.appendChild(el("p",t("特徵加權項是模型分數的組成，不是個別特徵的舞弊機率。","Weighted terms are score components, not individual fraud probabilities."),"ft-sheet-meta"));root.appendChild(featureArea);}
 const info=el("details",null,"ft-method-details");info.appendChild(el("summary",t("指標計算公式與財報來源","Financial formulas and filing sources")));for(const f of features)info.appendChild(el("p",f.label+"："+f.formula,"ft-sheet-meta"));
 info.appendChild(table([t("申報期間","Period"),t("取得狀態","Status"),"SHA-256"],required.map(per=>{const p=periods.find(x=>x.period===per);return [per,statusLabels[p?.status]||"—",p?.sha||"—"];})));
 const sources=el("div",null,"ft-snapshot-actions");for(const p of periods){if(p.source_url)sources.appendChild(sourceLink(p.source_url,p.period+" MOPS"));}info.appendChild(sources);
 if(financial.absent_line_assumption)info.appendChild(el("p",t("科目未列示時的零值假設，詳見欄位來源。","See field provenance for assumptions about absent statement lines."),"ft-sheet-meta"));
 const provenance=el("details",null,"ft-method-details");provenance.appendChild(el("summary",t("原始財務科目與欄位來源","Raw financial facts and provenance")));
 for(const p of periods.filter(x=>x.status==="available")){provenance.appendChild(el("h4",p.period));provenance.appendChild(table(["Field","Value","Tag","Method"],(p.provenance||[]).map(r=>[r.field,fmt(r.value),r.tag,r.method])));}
 info.appendChild(provenance);root.appendChild(info);
 const csv=el("button",t("下載即時財務指標 CSV","Download live metrics CSV"),"ft-btn");
 csv.type="button";csv.addEventListener("click",()=>{
  const escape=x=>{let v=String(x??"");if(/^[\s]*[=+@-]/.test(v)&&!/^[-+]?\d[\d,.]*%?$/.test(v.trim()))v="'"+v;return '"'+v.replaceAll('"','""')+'"';};
  const rows=[["公司",j.ticker,"期間",j.period,"基礎",financial.basis],["面向","指標","數值","單位","公式"],...features.map(f=>[f.dimension,f.label,f.value??"",f.unit,f.formula]),[],["Beneish","數值"],...Object.entries(financial.beneish||{}),[],["Dechow","數值"],...Object.entries(financial.dechow||{}),[],["財報期間","SHA256","狀態","來源"],...periods.map(p=>[p.period,p.sha,p.status,p.source_url])];
  const u=URL.createObjectURL(new Blob(["\ufeff"+rows.map(r=>r.map(escape).join(",")).join("\r\n")],{type:"text/csv;charset=utf-8"}));const a=el("a");a.href=u;a.download=j.ticker+"_"+j.period+"_live_financial.csv";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);
 });root.appendChild(csv);
 const ns=el("section",null,"ft-live-section ft-current-news");ns.id="ft-live-news";ns.appendChild(el("h3",t("相關財經新聞","Related financial news")));
 ns.appendChild(el("p",news.archive_used?t("中央通訊社｜歷史新聞摘要","Central News Agency | Historical article summaries"):t("中央通訊社｜RSS 標題與前言","Central News Agency | RSS headline and lead"),"ft-sheet-meta"));
 const articles=Array.isArray(news.articles)?news.articles:[];
 if(news.status!=="ok"&&!articles.length)ns.appendChild(el("p",t("外部新聞來源目前無法取得。","The external news source is currently unavailable."),"ft-sheet-meta"));
 else if(!articles.length)ns.appendChild(el("p",t("目前 RSS 中沒有符合此公司名稱或代號的新聞。","No matching company news in the current RSS feed."),"ft-sheet-meta"));
 for(const a of articles){
  const card=el("section",null,"ft-mini-card");card.appendChild(sourceLink(a.url,a.title));
  card.appendChild(el("p",(a.source||"中央通訊社")+(a.published_at?" · "+a.published_at.slice(0,10):""),"ft-sheet-meta"));
  if(a.lead)card.appendChild(el("p",a.lead));
  const m=a.model_result||{};
  if(m.status==="screened"){
   card.appendChild(el("h4",t("模型辨識結果","Model classification")));
   card.appendChild(el("strong",m.label==="rumor_like"?t("疑似不實訊息","Potentially false message"):t("未辨識為不實訊息","Not classified as false")));
   const reasons=el("details",null,"ft-method-details");reasons.appendChild(el("summary",t("模型判斷依據","Model feature contributions")));
   const es=Array.isArray(m.feature_evidence)?m.feature_evidence:[];
   for(const f of es){reasons.appendChild(el("p","「"+f.term+"」 · "+(Number(f.contribution)>0?"+":"")+Number(f.contribution).toFixed(5)+" · 「"+f.normalized_excerpt+"」","ft-sheet-meta"));}
   reasons.appendChild(el("p",t("分類依據：","Classification input: ")+(a.content_scope||"RSS 標題與前言"),"ft-sheet-meta"));card.appendChild(reasons);
  }else card.appendChild(el("p",m.status==="insufficient_text"?t("文字不足，無法辨識","Insufficient text"):t("模型暫時無法執行","Model unavailable"),"ft-sheet-meta"));
  ns.appendChild(card);
 }
 if(articles.length||!externalTarget)(externalTarget||root).appendChild(ns);
 const official=el("section",null,"ft-live-section");official.id="ft-live-official";official.appendChild(el("h3",t("官方重大訊息與法說會","Official disclosures and conferences")));
 for(const [key,title] of [["disclosures",t("重大訊息","Material disclosures")],["conferences",t("法說會","Investor conferences")]]){
  const data=j[key]||{},section=el("section",null,"ft-current-news");section.appendChild(el("h4",title));
  if(data.archive_used)section.appendChild(el("p",t("歷史公開公告","Historical public disclosures"),"ft-sheet-meta"));else if(key==="disclosures")section.appendChild(el("p",t("每日重大訊息及近 90 日可取得紀錄","Daily disclosures and available records in the past 90 days"),"ft-sheet-meta"));
  const rows=Array.isArray(data.items)?data.items:[];
  if(!rows.length&&data.source_url)section.appendChild(sourceLink(data.source_url,t("查看官方公告","View official disclosures")));
  for(const r of rows){const card=el("article",null,"ft-mini-card");card.appendChild(sourceLink(r.source_url,r.title));card.appendChild(el("p",[r.date,r.source,r.kind==="conference_announcement"?t("法說會公告","Conference announcement"):r.kind==="conference_listing"?t("法說會資料","Conference listing"):""].filter(Boolean).join(" · "),"ft-sheet-meta"));if(r.text)card.appendChild(el("p",r.text));if(r.reference_url)card.appendChild(sourceLink(r.reference_url,t("公告內容","Announcement details")));if(r.presentation_index)card.appendChild(sourceLink(r.presentation_index,t("法說會簡報索引","Presentation index")));if(r.document_url)card.appendChild(sourceLink(r.document_url,t("官方簡報／附件","Official presentation / attachment")));section.appendChild(card);}
  if(data.source_url)section.appendChild(sourceLink(data.source_url,t("官方查詢來源","Official source")));official.appendChild(section);
 }
 (externalTarget||root).appendChild(official);target.appendChild(root);
}
window.FTLiveQuery={run,render,renderModels,archivedModels};
})();