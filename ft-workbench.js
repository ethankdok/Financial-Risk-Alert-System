/* Workbench renders actual calculations from a bounded synthetic model API. */
(function(){
"use strict";
const $=id=>document.getElementById(id), n=(tag,txt,cls)=>{const e=document.createElement(tag);if(txt!=null)e.textContent=String(txt);if(cls)e.className=cls;return e;};
const pct=v=>(100*v).toFixed(1)+"%", fmt=v=>v==null||v===""||!Number.isFinite(Number(v))?"—":Number(v).toFixed(4);
let last=null,busy=false;
function append(host,...items){host.append(...items);return host;}
function title(text){return n("h3",text);}
function note(text){return n("p",text,"ft-sheet-meta");}
function kpi(label,value,detail){return append(n("div",null,"ft-wb-kpi"),n("span",label),n("strong",value),note(detail||""));}
function grid(...items){return append(n("div",null,"ft-wb-kpis"),...items);}
function table(head,rows){const sc=n("div",null,"ft-sheet-scroll"),t=n("table",null,"ft-sheet-table"),h=n("thead"),b=n("tbody");h.append(append(n("tr"),...head.map(x=>n("th",x))));rows.forEach(r=>b.append(append(n("tr"),...r.map((x,i)=>n(i?"td":"th",x)))));return append(sc,append(t,h,b));}
function bar(label,value,max=1,display=null){const row=n("div",null,"ft-wb-bar"),track=n("div",null,"ft-wb-track"),fill=n("div",null,"ft-wb-fill");fill.style.width=Math.min(100,Math.max(0,Math.abs(value)/max*100))+"%";if(value<0)fill.classList.add("negative");return append(row,n("span",label),append(track,fill),n("strong",display??fmt(value)));}
function matrix(cm){const box=n("div",null,"ft-wb-matrix");box.append(n("span","實際 ↓ ／ 預測 →"),n("strong","N"),n("strong","Y"));for(let i=0;i<2;i++){box.append(n("strong",i?"Y":"N"));for(let j=0;j<2;j++){const cell=n("div",null,"ft-wb-matrix-cell "+(i===j?"correct":"incorrect"));cell.append(n("strong",cm[i][j]),n("span",[["TN 正常辨識","FP 假陽性"],["FN 假陰性","TP 異常辨識"]][i][j]));box.append(cell);}}return box;}
function render(d){
 const tr=d.training,p=d.prediction,tx=d.text_analysis,news=tx.news,prob=p.prediction;
 const level=prob>=.5?"高風險":prob>=.3?"中風險":"低風險";
 $("wb-overview").replaceChildren(kpi("財報分類模型",pct(prob),level+" · 展示企業 "+d.scenario),kpi("文字分布差異",fmt(tx.jsd),"Jensen–Shannon Divergence"),kpi("文字相似度",fmt(tx.cosine),"TF-IDF cosine"),kpi("新聞詞彙風險",news.score+"/100",news.matched+" 個命中詞"));
 $("wb-dimensions").replaceChildren(title("四項獨立分析指標"),bar("財報分類機率",prob,1,pct(prob)),bar("文字差異 JSD",tx.jsd),bar("文字相似度",tx.cosine),bar("新聞字典分數",news.score,100,news.score+"/100"),note("不同指標保留原始尺度，不合併成未驗證的單一風險機率。"));
 const m=tr.metrics,cm=tr.confusion_matrix;
 $("wb-training").replaceChildren(grid(kpi("訓練樣本",tr.train_count,"原始訓練集"),kpi("獨立測試樣本",tr.test_count,"未經 SMOTE"),kpi("PR-AUC",fmt(m.pr_auc),"Average precision"),kpi("ROC-AUC",fmt(m.roc_auc))),
 title("訓練資料與 Y/N 標籤"),table(["樣本",...tr.feature_names,"Y/N"],tr.training_preview.map(x=>[x.sample,...x.features.map(fmt),x.label])),
 title("類別不平衡處理"),table(["類別","訓練原始","訓練處理後","獨立測試"],[["N",tr.training_before[0],tr.training_after[0],tr.test_distribution[0]],["Y",tr.training_before[1],tr.training_after[1],tr.test_distribution[1]]]),
 title("混淆矩陣"),matrix(cm),grid(kpi("Accuracy",pct(m.accuracy)),kpi("Precision",pct(m.precision)),kpi("Recall",pct(m.recall)),kpi("F1",pct(m.f1))),
 title("演算法比較"),table(["模型","Accuracy","Precision","Recall","F1","PR-AUC","ROC-AUC"],d.comparison.map(x=>[{lr:"Logistic",dt:"Decision Tree",rf:"Random Forest"}[x.algorithm],...["accuracy","precision","recall","f1","pr_auc","roc_auc"].map(k=>fmt(x[k]))])));
 $("wb-prediction").replaceChildren(grid(kpi("個案","展示企業 "+d.scenario),kpi("Y 類別機率",pct(prob)),kpi("預測標籤",prob>=tr.threshold?"Y":"N","分類門檻 "+tr.threshold),kpi("介面風險等級",level,"0.3 / 0.5 展示分級")),table(["特徵","輸入數值"],p.contributions.map(v=>[v.feature,fmt(v.value)])),note("分類器使用固定展示企業特徵；下方文字探勘使用可編輯文本，兩者不是同一份公司財報。"));
 const max=Math.max(.01,...p.contributions.map(x=>Math.abs(x.shap)));
 $("wb-shap").replaceChildren(grid(kpi("基準機率",pct(p.base_value)),kpi("模型輸出",pct(prob))),title("SHAP 特徵貢獻（機率尺度）"),...p.contributions.slice().sort((a,b)=>Math.abs(b.shap)-Math.abs(a.shap)).map(x=>bar(x.feature,x.shap,max,(x.shap>=0?"+":"")+fmt(x.shap))),note(p.method),note("正值提高模型輸出，負值降低模型輸出；並非因果關係。"));
 const cloud=n("div",null,"ft-wb-cloud");tx.word_counts.forEach(x=>{let v=n("span",x.term);v.style.fontSize=(12+Math.min(20,x.count*3))+"px";cloud.append(v);});
 $("wb-text-result").replaceChildren(grid(kpi("JSD",fmt(tx.jsd)),kpi("Cosine",fmt(tx.cosine)),kpi("最佳分群",tx.cluster_count+" 群"),kpi("Silhouette",fmt(tx.silhouette))),title("詞彙分布與文字雲"),cloud,title("前後期變動詞彙"),table(["詞彙","前期","本期","比例變化"],tx.terms.map(x=>[x.term,x.prior,x.current,fmt(x.change)])),title("主題模型 NMF"),table(["主題","高權重詞彙","前期權重","本期權重"],tx.topics.map(x=>[x.topic,x.terms.join("、"),fmt(x.prior_weight),fmt(x.current_weight)])),title("分群評估（Cosine Silhouette）"),table(["K","Silhouette"],tx.cluster_options.map(x=>[x.k,fmt(x.silhouette)])),title("文字分群結果"),table(["群別","文件","內容"],tx.clusters.map(x=>[x.cluster+1,x.document,x.text])),note(tx.method));
 $("wb-news-result").replaceChildren(grid(kpi("詞彙風險分數",news.score+"/100"),kpi("命中詞彙",news.matched+" / "+news.dictionary_size)),title("風險字典分類"),table(["類別","命中詞彙","數量"],news.hits.map(h=>[h.category,h.matches.join("、")||"無",h.matches.length])));
}
async function scoreLiveNews(){
 const btn=$("wb-news-live-run"),host=$("wb-news-live-result"),input=$("wb-news-input");
 if(!btn||!host||!input)return;
 const phrase=input.value.trim();
 if(phrase.length<2){$("wb-news-ml-result")?.replaceChildren(note("請輸入新聞內容或投資言論。"));return;}
 btn.disabled=true;host.replaceChildren();const mlHost=$("wb-news-ml-result");mlHost?.replaceChildren(note("正在辨識新聞文字…"));
 try{
  const response=await fetch("/api/analyze",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:phrase})});
  const payload=await response.json();
  if(!response.ok||!payload||typeof payload!=="object")throw Error(payload?.error||"HTTP "+response.status);
  const matched=Array.isArray(payload.matched_features)?payload.matched_features:[];
  const max=Number(payload.max_score)||0,raw=Number(payload.raw_score)||0,score=Number(payload.score??payload.risk_score??0);
  const summary=grid(kpi("規則風險分數",max>0?score+"/100":"無啟用規則","非新聞可信度機率"),kpi("命中規則",matched.length+" 項","原始權重 "+raw+" / "+max),kpi("風險分級",max>0?(payload.risk_level||"—"):"未啟用","原型門檻，非真偽判定"));
  const items=[summary,note("依文字風險規則權重計分，並非新聞真偽機率。")];
  if(matched.length)items.push(table(["規則特徵","權重","命中詞彙","解釋"],matched.map(x=>[x.name||"未命名",String(x.weight??"—"),(Array.isArray(x.matched_keywords)?x.matched_keywords:[]).join("、")||"—",x.explain||x.definition||"—"])));
  else items.push(note(max>0?"未命中既有話術特徵；不代表新聞內容可靠。":"目前沒有啟用可計分的規則，無法提供分數。"));
  host.replaceChildren(...items);

 }catch(error){host.replaceChildren(note("文字風險規則暫時無法分析。"));}
 try{
  const mlResponse=await fetch("/api/news/intelligence",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:phrase})});
  const ml=await mlResponse.json();
  if(!mlResponse.ok||ml.success!==true)throw Error("News screening failed");
  if(mlHost){mlHost.replaceChildren();window.FTNewsML?.render(mlHost,ml);}
 }catch(error){mlHost?.replaceChildren(note("新聞辨識未完成，請重新查詢。"));}
 finally{btn.disabled=false;}
}
async function run(){
 if(busy)return;busy=true;const ids=["wb-run","wb-text-run","wb-news-run"];ids.forEach(i=>$(i).disabled=true);$("wb-status").textContent="正在進行模型訓練與文字分析…";
 const body={algorithm:$("wb-model").value,scenario:$("wb-scenario").value,smote:$("wb-smote").checked};
 if(last){body.prior_text=$("wb-prior").value;body.current_text=$("wb-current").value;body.news=$("wb-demo-news").value;}
 try{const r=await fetch("/api/workbench/demo",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});const j=await r.json();if(!r.ok||!j.success)throw Error(j.error||"HTTP "+r.status);last=j.data;render(last);$("wb-prior").value=last.inputs.prior_text;$("wb-current").value=last.inputs.current_text;$("wb-demo-news").value=last.inputs.news;$("wb-export").disabled=false;$("wb-status").textContent="分析完成 · "+new Date().toLocaleString("zh-TW");}catch(e){$("wb-status").textContent="分析未完成："+e.message;}finally{busy=false;ids.forEach(i=>$(i).disabled=false);}
}
async function real(){try{const years=[2021,2022,2023,2024,2025];const results=await Promise.all(years.map(async y=>{const r=await fetch("/api/research/annual-model-results/6505/"+y);const j=await r.json();if(!r.ok||!j.success)throw Error("HTTP "+r.status);return j.data;}));const latest=results[4],x=latest.record;
const rows=results.map(d=>[d.year,d.record.beneish.M_score,d.record.dechow.F_score]);
$("wb-real").replaceChildren(note(latest.company+"（6505） · "+latest.year+" Q4"),grid(kpi("Beneish M-Score",fmt(x.beneish.M_score),"篩檢門檻 −1.78"),kpi("Dechow F-Score",fmt(x.dechow.F_score),"篩檢門檻 1")),title("歷年財務異常指標"),trend(rows,1,"M-Score",-1.78),trend(rows,2,"F-Score",1),table(["年度","M-Score","F-Score"],rows.map(r=>[r[0],...r.slice(1).map(v=>v==null?"—":fmt(v))])),note("資料來源：公開資訊觀測站年度合併財報。"));}catch(e){$("wb-real").textContent="歷史財報結果暫時無法取得，請重新整理。";}}
function trend(rows,key,label,threshold){const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");svg.setAttribute("viewBox","0 0 620 175");svg.setAttribute("role","img");svg.setAttribute("aria-label",label+" 歷年趨勢");svg.classList.add("ft-wb-trend");const valid=rows.filter(r=>r[key]!=null);let min=Math.min(threshold,...valid.map(r=>r[key])),max=Math.max(threshold,...valid.map(r=>r[key]));if(max===min)max=min+1;const y=v=>125-(v-min)/(max-min)*95,x=i=>55+i*130;function add(tag,attrs,text){const el=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,v));if(text!=null)el.textContent=text;svg.append(el);}add("text",{x:10,y:16,fill:"#334b5e","font-size":13},label);add("line",{x1:42,x2:586,y1:y(threshold),y2:y(threshold),stroke:"#ac8c57","stroke-dasharray":"5 5"});add("text",{x:10,y:y(threshold)-5,fill:"#8a6b34","font-size":10},"門檻 "+threshold);let prev=null;rows.forEach((r,i)=>{add("text",{x:x(i),y:157,"text-anchor":"middle","font-size":12,fill:"#536a7b"},r[0]);if(r[key]==null){prev=null;return;}if(prev)add("line",{x1:prev[0],y1:prev[1],x2:x(i),y2:y(r[key]),stroke:"#487b87","stroke-width":2.5});add("circle",{cx:x(i),cy:y(r[key]),r:4,fill:"#487b87"});add("text",{x:x(i),y:y(r[key])-8,"text-anchor":"middle","font-size":11,fill:"#334b5e"},fmt(r[key]));prev=[x(i),y(r[key])];});return svg;}
document.addEventListener("DOMContentLoaded",()=>{if(!$("wb-run"))return;["wb-run","wb-text-run","wb-news-run"].forEach(i=>$(i).addEventListener("click",run));$("wb-news-live-run")?.addEventListener("click",scoreLiveNews);$("wb-export").addEventListener("click",()=>{if(!last)return;const u=URL.createObjectURL(new Blob([JSON.stringify(last,null,2)],{type:"application/json"}));const a=n("a");a.href=u;a.download="synthetic-model-workbench.json";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);});const research=$("wb-research");if(research){research.addEventListener("toggle",()=>{if(research.open&&!last&&!busy)run();});document.querySelector('a[href="#wb-research"]')?.addEventListener("click",()=>{research.open=true;});if(research.open)run();}else run();real();});
})();