/* FinTrust progress dialog: real stages and explicit cancellation. */
(function(){
 "use strict";
 const SHOW_DELAY_MS=300;
 let root,label,desc,close,confirmBox,question,active=null,sequence=0,previousFocus=null,showTimer=null;
 const zh=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
 function beep(){
  try{const C=window.AudioContext||window.webkitAudioContext;if(!C)return;
   const ctx=new C(),osc=ctx.createOscillator(),gain=ctx.createGain();
   osc.frequency.value=520;gain.gain.setValueAtTime(.065,ctx.currentTime);
   gain.gain.exponentialRampToValueAtTime(.001,ctx.currentTime+.18);
   osc.connect(gain);gain.connect(ctx.destination);osc.start();osc.stop(ctx.currentTime+.2);osc.onended=()=>ctx.close().catch(()=>{});
  }catch(_){}
 }
 function button(text,cls,handler){const b=document.createElement("button");b.type="button";b.textContent=text;b.className=cls;b.addEventListener("click",handler);return b;}
 function ask(){
  if(!active?.controller||active.controller.signal.aborted)return;
  beep();confirmBox.hidden=false;question.textContent=zh("確定要取消這次查詢？","Cancel this request?");
  confirmBox.querySelector("button").focus();
 }
 function ensure(){
  if(root)return;
  root=document.createElement("div");root.className="ft-progress-overlay";root.id="ft-processing-dialog";root.hidden=true;
  root.setAttribute("role","dialog");root.setAttribute("aria-modal","true");root.setAttribute("aria-labelledby","ft-processing-title");root.setAttribute("aria-describedby","ft-processing-description");
  const pane=document.createElement("section");pane.className="ft-progress-panel";pane.style.position="relative";
  close=button("×","ft-progress-close",ask);close.setAttribute("aria-label",zh("取消評估","Cancel evaluation"));
  Object.assign(close.style,{position:"absolute",right:"14px",top:"10px",border:"0",background:"transparent",fontSize:"25px",cursor:"pointer",color:"inherit"});
  const spinner=document.createElement("div");spinner.className="ft-progress-spinner";spinner.setAttribute("aria-hidden","true");
  const heading=document.createElement("h2");heading.id="ft-processing-title";heading.textContent=zh("正在處理","Processing");
  desc=document.createElement("p");desc.id="ft-processing-description";
  label=document.createElement("div");label.className="ft-progress-stage";label.setAttribute("role","status");label.setAttribute("aria-live","polite");
  confirmBox=document.createElement("div");confirmBox.hidden=true;confirmBox.style.marginTop="16px";
  question=document.createElement("p");
  const continueBtn=button(zh("繼續評估","Continue"),"ft-btn ft-btn-primary",()=>{confirmBox.hidden=true;close.focus();});
  const cancelBtn=button(zh("確認取消","Confirm cancel"),"ft-btn",()=>{
   if(!active?.controller)return;active.controller.abort();confirmBox.hidden=true;close.hidden=true;
   label.textContent=zh("正在取消本次查詢…","Cancelling this request…");
  });
  confirmBox.append(question,continueBtn,cancelBtn);
  pane.append(close,spinner,heading,desc,label,confirmBox);root.appendChild(pane);document.body.appendChild(root);
  root.addEventListener("keydown",e=>{
   if(e.key==="Escape"&&active?.controller){e.preventDefault();if(confirmBox.hidden)ask();else{confirmBox.hidden=true;close.focus();}}
   if(e.key==="Tab"){const items=[...root.querySelectorAll("button")].filter(x=>!x.hidden&&!x.closest("[hidden]"));
    if(!items.length){e.preventDefault();root.tabIndex=-1;root.focus();return;}const i=items.indexOf(document.activeElement);
    if(i<0||(!e.shiftKey&&i===items.length-1)||(e.shiftKey&&i===0)){e.preventDefault();items[e.shiftKey?items.length-1:0].focus();}}
  });
 }
 function reveal(token){
  showTimer=null;if(!active||active.token!==token)return;
  previousFocus=document.activeElement;root.hidden=false;
  if(!close.hidden)close.focus();else{root.tabIndex=-1;root.focus();}
 }
 function begin(message,options={}){
  ensure();clearTimeout(showTimer);
  // A newer request replaces the dialog text only; it never cancels an earlier one, which carries its own guard.
  active={token:++sequence,controller:options.controller||(options.cancelable?new AbortController():null)};
  desc.textContent=message||zh("正在分析資料…","Analyzing data…");
  label.textContent=zh("資料處理中","Processing request");confirmBox.hidden=true;close.hidden=!active.controller;
  // Very fast (cached) work finishes before the delay, so the dialog never flashes.
  if(root.hidden)showTimer=setTimeout(reveal,SHOW_DELAY_MS,active.token);
  return active.token;
 }
 function signal(token){return active?.token===token?active.controller?.signal:undefined;}
 function update(message,token){if(!root||!active||(token!=null&&token!==active.token)||active.controller?.signal.aborted)return;label.textContent=String(message||"");}
 function finish(token){if(!root||token!==active?.token)return;clearTimeout(showTimer);showTimer=null;active=null;root.hidden=true;label.textContent="";if(previousFocus?.isConnected)previousFocus.focus();previousFocus=null;}
 window.FTProcessing={begin,update,finish,signal};
})();
