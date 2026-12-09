(function(){
"use strict";
const t=(a,b)=>window.FTLocale?.language?.()==="en"?b:a;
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
 const record=()=>{const raw=input.value.trim();const code=raw.match(/^(\d{4,6})(?:\s|$)/)?.[1];return code?(window.FTCompanies?.get(code)||{ticker:code,name:code}):window.FTCompanies?.findInText?.(raw);};
 const reset=()=>window.FTNewsRF7?.pending(record()?.ticker||"",period.value);
 window.FTCompanies?.attachAutocomplete({input,list,choose:r=>{input.value=r.ticker+" "+r.name;reset();}});
 input.addEventListener("input",reset);period.addEventListener("change",reset);
 form.addEventListener("submit",e=>{
  e.preventDefault();const r=record();if(!r){input.setCustomValidity(t("請選擇公司或輸入正確代號","Select a company or enter a valid ticker"));input.reportValidity();input.setCustomValidity("");return;}
  window.FTCompanies?.addRecent(r);input.value=r.ticker+(r.name&&r.name!==r.ticker?" "+r.name:"");
  const url=new URL(location.href);url.searchParams.set("ticker",r.ticker);url.searchParams.set("period",period.value);history.replaceState(null,"",url);
  window.FTNewsRF7?.load(r.ticker,period.value,r.name);
 });
 const code=query.get("ticker");if(/^\d{4,6}$/.test(code||"")){input.value=code;form.requestSubmit();}else reset();
});
})();
