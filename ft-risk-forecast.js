(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
// 3191: company registration changed on 2023-07-17. Use the name at the start of the target quarter.
const periodName=(ticker,quarter,name)=>String(ticker)==="3191"&&/^20\d{2}Q[1-4]$/.test(quarter)?(quarter<="2023Q3"?"和進":"雲嘉南"):name;
window.FTForecastCompanyName=periodName;
document.addEventListener("DOMContentLoaded",()=>{
 const form=document.getElementById("ft-forecast-form");if(!form)return;
 const input=document.getElementById("ft-forecast-company"),period=document.getElementById("ft-forecast-period"),list=document.getElementById("ft-forecast-suggestions");
 const query=new URLSearchParams(location.search);
 const now=new Date(Date.now()+8*3600000),current=now.getUTCFullYear()*4+Math.floor(now.getUTCMonth()/3),next=current+1;
 for(let n=next;n>=2019*4;n--){
  const value=Math.floor(n/4)+"Q"+(n%4+1),opt=document.createElement("option");opt.value=value;
  opt.textContent=value+(n===next?t("（下一季）"," (next quarter)"):t("（歷史回測）"," (historical cutoff)"));
  period.append(opt);
 }
 const requested=query.get("period");if([...period.options].some(o=>o.value===requested))period.value=requested;
 const record=()=>{const raw=input.value.trim();const code=raw.match(/^(\d{4,6})(?:\s|$)/)?.[1]||(/^(和進|和進電子|和進電子股份有限公司|雲嘉南|雲嘉南科技|雲嘉南科技股份有限公司|雲科)$/.test(raw)?"3191":null);return code?(window.FTCompanies?.get(code)||{ticker:code,name:code}):window.FTCompanies?.findInText?.(raw);};
 const displayRecord=r=>{const name=periodName(r.ticker,period.value,r.name);input.value=r.ticker+(name&&name!==r.ticker?" "+name:"");return name;};
 const reset=()=>window.FTNewsRF7?.pending(record()?.ticker||"",period.value);
 window.FTCompanies?.attachAutocomplete({input,list,
  displayName:r=>periodName(r.ticker,period.value,r.name),
  lookup:(raw,industry,limit)=>{
   const matches=window.FTCompanies.search(raw,industry,limit);
   if(/^(?:3191\s*)?(?:和進(?:電子(?:股份有限公司)?)?|雲科|雲嘉南(?:科技(?:股份有限公司)?)?)$/.test(raw.trim())){
    const r=window.FTCompanies.get("3191")||{ticker:"3191",name:"雲嘉南"};
    return [r,...matches.filter(x=>String(x.ticker)!=="3191")].slice(0,limit);
   }
   return matches;
  },choose:r=>{displayRecord(r);reset();}});
 input.addEventListener("input",reset);period.addEventListener("change",()=>{const r=record();if(r)displayRecord(r);reset();});
 form.addEventListener("submit",e=>{
  e.preventDefault();const r=record();if(!r){input.setCustomValidity(t("請選擇公司或輸入正確代號","Select a company or enter a valid ticker"));input.reportValidity();input.setCustomValidity("");return;}
  window.FTCompanies?.addRecent(r);const name=displayRecord(r);
  const url=new URL(location.href);url.searchParams.set("ticker",r.ticker);url.searchParams.set("period",period.value);history.replaceState(null,"",url);
  window.FTNewsRF7?.load(r.ticker,period.value,name);
 });
 const follow=document.getElementById("ft-forecast-follow"),feedback=document.getElementById("ft-forecast-follow-status");
 follow?.addEventListener("click",async()=>{
  const r=record();if(!r){feedback.textContent=t("請先選擇公司","Select a company first");return;}
  follow.disabled=true;feedback.textContent=t("正在儲存…","Saving…");
  try{
   const member=await window.MemberAuth.getMember();
   if(!member){location.href="login.html?next="+encodeURIComponent("financial-risk-forecast.html");return;}
   const existing=await window.MemberAuth.api("/api/member/watchlist");
   if(!(existing.items||[]).some(item=>String(item.ticker)===String(r.ticker))){
    await window.MemberAuth.api("/api/member/watchlist",{method:"POST",body:JSON.stringify({ticker:r.ticker,alert_enabled:true})});
   }
   feedback.textContent=t("已加入追蹤，可在會員中心查看","Added to watchlist. View in My account.");
  }catch(_){feedback.textContent=t("無法儲存追蹤，請重試","Could not save watchlist. Try again.");}
  finally{follow.disabled=false;}
 });
 const code=query.get("ticker");if(/^\d{4,6}$/.test(code||"")){input.value=code;form.requestSubmit();}else reset();
});
})();
