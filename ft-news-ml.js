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
 const direction=el("section",null,"ft-mini-card");
 direction.append(el("h3","投資方向"),el("strong",summary.investment_direction||"—"),
  el("p",summary.financial_claim_candidate?"含可核對的財務敘述":"新聞文字分析"));
 grid.appendChild(direction);root.appendChild(grid);
 const hitSignals=signals.filter(s=>arr(s.matched_cues).length);
 if(hitSignals.length){
  const details=el("details",null,"ft-method-details");
  details.appendChild(el("summary","查看命中文字與分析依據"));
  for(const s of hitSignals){
   details.appendChild(el("h3",label[s.key]||s.name));
   for(const hit of arr(s.matched_cues))details.appendChild(el("p",hit.label+" · "+hit.excerpt,"ft-sheet-meta"));
  }
  root.appendChild(details);
 }
 const method=el("details",null,"ft-method-details");
 method.appendChild(el("summary","模型資訊與判讀方式"));
 method.appendChild(el("p","採用 TF-IDF 字元特徵、Logistic Regression 與可追溯風險規則。","ft-sheet-meta"));
 if(result.model?.training_source==="illustrative_bootstrap"){
  method.appendChild(el("p","目前採用初期範例語料；可在蒐集人工標註新聞後以獨立測試集評估及重訓。","ft-sheet-meta"));
 }
 method.appendChild(el("p","文字訊號用來辨識投資引導與傳聞特徵；新聞真假結論由官方資料核對另行產生。","ft-sheet-meta"));
 root.appendChild(method);target.appendChild(root);
}
window.FTNewsML={render};
})();
