/* FinTrust real-operation progress dialog. No invented percentages or completion times. */
(function(){
 "use strict";
 let root=null,label=null,desc=null,active=null,sequence=0;
 const zh=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
 function ensure(){
  if(root)return;
  root=document.createElement("div");
  root.className="ft-progress-overlay";
  root.id="ft-processing-dialog";
  root.hidden=true;
  root.setAttribute("role","dialog");
  root.setAttribute("aria-modal","true");
  root.setAttribute("aria-labelledby","ft-processing-title");
  root.setAttribute("aria-describedby","ft-processing-description");
  const pane=document.createElement("section");
  pane.className="ft-progress-panel";
  const spinner=document.createElement("div");spinner.className="ft-progress-spinner";spinner.setAttribute("aria-hidden","true");
  const heading=document.createElement("h2");heading.id="ft-processing-title";heading.textContent=zh("正在處理","Processing");
  desc=document.createElement("p");desc.id="ft-processing-description";desc.textContent=zh("正在整理查核資料…","Preparing verification data…");
  label=document.createElement("div");label.className="ft-progress-stage";label.setAttribute("role","status");label.setAttribute("aria-live","polite");label.textContent=zh("請稍候","Working…");
  pane.append(spinner,heading,desc,label);root.appendChild(pane);document.body.appendChild(root);
 }
 function begin(message){
  ensure();sequence+=1;active=sequence;
  desc.textContent=message||zh("正在分析資料…","Analyzing data…");
  label.textContent=zh("資料處理中","Processing request");
  root.hidden=false;
  return active;
 }
 function update(message,token){
  if(!root||root.hidden||(token!=null&&token!==active))return;
  label.textContent=String(message||"");
 }
 function finish(token){
  if(!root||token!==active)return;
  active=null;root.hidden=true;label.textContent="";
 }
 window.FTProcessing={begin,update,finish};
})();
