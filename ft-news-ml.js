/* Financial-news intent signals. Grounded excerpts, distinct from official fact-check verdicts. */
(function(){
"use strict";
const el=(tag,value,cls)=>{const n=document.createElement(tag);if(value!=null)n.textContent=String(value);if(cls)n.className=cls;return n;};
const arr=x=>Array.isArray(x)?x:[];
function render(target,payload){
 const result=payload||{},summary=result.summary||{},signals=arr(result.signals);
 const root=el("section",null,"ft-panel ft-news-ml");
 root.appendChild(el("h2","新聞內容與投資導向分析"));
 const grid=el("div",null,"ft-result-cards");
 const label={investment_inducement:"投資誘導訊號",unverified_claim_cues:"傳聞／來源訊號"};
 for(const s of signals){
  const card=el("section",null,"ft-mini-card");
  card.append(el("h3",label[s.key]||s.name||"文字訊號"),el("strong",s.level||"—"),
   el("p",arr(s.matched_cues).length+" 項文字線索"));
  grid.appendChild(card);
 }
 const screening=result.cofacts_screening||{};
 if(screening.status==="screened"){
  const card=el("section",null,"ft-mini-card");
  card.append(el("h3","模型辨識結果"),
   el("strong",screening.label==="rumor_like"?"疑似不實新聞":"未辨識為不實訊息"),
   el("p","Cofacts｜TF-IDF + Linear SVM"));
  grid.prepend(card);
 }else if(screening.status==="insufficient_text"){
  const card=el("section",null,"ft-mini-card");
  card.append(el("h3","模型辨識結果"),el("strong","文字不足，無法辨識"));grid.prepend(card);
 }else if(screening.status==="unavailable"){
  const card=el("section",null,"ft-mini-card");card.append(el("h3","模型辨識結果"),el("strong","本次未產生分類"));grid.prepend(card);
 }
 const direction=el("section",null,"ft-mini-card");
 direction.append(el("h3","投資方向"),el("strong",summary.investment_direction||"—"),
  el("p",summary.financial_claim_candidate?"含可核對的財務敘述":"新聞文字分析"));
 grid.appendChild(direction);root.appendChild(grid);
 if(screening.status==="screened"){
  const evidence=el("section",null,"ft-finding");
  evidence.appendChild(el("h3","模型判斷依據"));
  const entries=arr(screening.feature_evidence);
  const groups=screening.label==="rumor_like"?["rumor_like","non_rumor_like"]:["non_rumor_like","rumor_like"];
  for(const group of groups){
   const features=entries.filter(x=>x.direction===group);
   if(!features.length)continue;
   evidence.appendChild(el("strong",group==="rumor_like"?"偏向不實訊息的文字特徵":"偏向非不實類別的文字特徵"));
   for(const f of features){
    const line=el("p",null,"ft-sheet-meta");
    line.append(el("strong","「"+f.term+"」"),document.createTextNode(" · 出現 "+f.count+" 次 · 分類貢獻 "+(f.contribution>0?"+":"")+Number(f.contribution).toFixed(5)));
    evidence.append(line,el("p","文字片段（正規化後）：「"+f.normalized_excerpt+"」","ft-sheet-meta"));
   }
  }
  evidence.appendChild(el("p","依本篇文字的 TF-IDF 特徵權重與 SVM 係數計算；正值偏向不實訊息、負值偏向非不實類別。文字特徵的貢獻不等同事實證據。","ft-sheet-meta"));
  root.appendChild(evidence);
 }
 const hitSignals=signals.filter(s=>arr(s.matched_cues).length);
 if(hitSignals.length){
  const details=el("details",null,"ft-method-details");
  details.appendChild(el("summary","投資誘導與來源風險：規則命中原因"));
  for(const s of hitSignals){
   details.appendChild(el("h3",label[s.key]||s.name));
   for(const hit of arr(s.matched_cues))details.appendChild(el("p",hit.label+" · "+hit.excerpt,"ft-sheet-meta"));
  }
  root.appendChild(details);
 }
 const method=el("details",null,"ft-method-details");
 method.appendChild(el("summary","模型資訊與判讀方式"));
 method.appendChild(el("p","投資導向與來源風險：TF-IDF、Logistic Regression 與可追溯規則。","ft-sheet-meta"));
 if(result.model?.training_source==="illustrative_bootstrap"){
  method.appendChild(el("p","目前採用初期範例語料；可在蒐集人工標註新聞後以獨立測試集評估及重訓。","ft-sheet-meta"));
 }
 if(screening.status==="screened"){
  method.appendChild(el("p","Cofacts：字元 2–3 gram TF-IDF、Linear SVM；訓練 "+screening.train_count+" 筆，金融訊息測試 "+screening.test_count+" 筆。決策邊際 "+screening.decision_margin+"；門檻 "+screening.threshold+"（非機率）。","ft-sheet-meta"));
  if(screening.truncated)method.appendChild(el("p","本模型使用正規化後前 1,500 字；全文官方查證另行處理。","ft-sheet-meta"));
  const link=el("a","資料來源：Cofacts 真的假的（CC BY-SA 4.0）","ft-inline-link");
  link.href="https://huggingface.co/datasets/Cofacts/line-msg-fact-check-tw";link.target="_blank";link.rel="noopener noreferrer";method.appendChild(link);
 }
 method.appendChild(el("p","文字訊號用來辨識投資引導與傳聞特徵；新聞真假結論由官方資料核對另行產生。","ft-sheet-meta"));
 root.appendChild(method);target.appendChild(root);
}
window.FTNewsML={render};
})();
