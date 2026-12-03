/* Scroll-spy contents: real rendered section IDs, no dependency on data API success. */
(function(){
"use strict";
document.addEventListener("DOMContentLoaded",()=>{
 const main=document.querySelector(".ft-section-layout"),content=document.querySelector("#ft-section-content"),links=document.querySelector("#ft-section-links"),side=document.querySelector(".ft-section-sidebar");
 if(!main||!content||!links||!side)return;
 let items=[],scheduled=0,refreshNeeded=true,active=null,lock=null,lockUntil=0;
 const headerHeight=()=>Math.ceil(document.querySelector(".ft-header")?.getBoundingClientRect().height||76);
 const offset=()=>headerHeight()+14+(matchMedia("(max-width: 820px)").matches?side.getBoundingClientRect().height:0);
 const visible=e=>!e.hidden&&!e.closest("[hidden]")&&e.getClientRects().length>0&&!e.closest("details:not([open]) > :not(summary)");
 function refresh(){
  const english=window.FTLocale?.language?.()==="en";
  items=[...content.querySelectorAll("[data-ft-section][id]")].filter(visible).map(target=>({target,label:english?target.dataset.ftSectionEn||target.dataset.ftSection:target.dataset.ftSection}));
  const signature=items.map(x=>x.target.id+":"+x.label).join("|");
  if(signature!==links.dataset.signature){
   links.dataset.signature=signature;links.replaceChildren();
   for(const item of items){
    const a=document.createElement("a");a.href="#"+item.target.id;a.textContent=item.label;links.appendChild(a);
   }
   active=null;
  }
 }
 function update(){
  scheduled=0;main.style.setProperty("--ft-header-offset",(headerHeight()+8)+"px");main.style.setProperty("--ft-section-offset",offset()+"px");
  if(refreshNeeded){refreshNeeded=false;refresh();}
  const line=offset()+18;
  let selected=items[0];
  for(const item of items){if(item.target.getBoundingClientRect().top<=line)selected=item;else break;}
  if(window.scrollY>0&&window.innerHeight+window.scrollY>=document.documentElement.scrollHeight-4)selected=items.at(-1)||selected;
  if(lock&&performance.now()<lockUntil){selected=items.find(i=>i.target.id===lock)||selected;if(selected&&Math.abs(selected.target.getBoundingClientRect().top-offset())<25)lock=null;}
  else lock=null;
  const id=selected?.target.id;
  if(active===id)return;active=id;
  for(const a of links.querySelectorAll("a")){
   const current=a.getAttribute("href")==="#"+id;
   if(current){a.setAttribute("aria-current","location");if(matchMedia("(max-width: 820px)").matches){const left=a.offsetLeft-links.offsetLeft;const center=left+(a.offsetWidth-links.clientWidth)/2;links.scrollTo({left:Math.max(0,center),behavior:"auto"});}}
   else a.removeAttribute("aria-current");
  }
 }
 function schedule(refresh=false){refreshNeeded=refreshNeeded||refresh;if(!scheduled)scheduled=requestAnimationFrame(update);}
 links.addEventListener("click",event=>{
  const a=event.target.closest("a");if(!a)return;
  const id=a.hash.slice(1),target=document.getElementById(id);if(!target)return;
  event.preventDefault();
  if(target.tagName==="DETAILS")target.open=true;
  for(let parent=target.parentElement;parent;parent=parent.parentElement)if(parent.tagName==="DETAILS")parent.open=true;
  lock=id;lockUntil=performance.now()+1000;
  history.replaceState(history.state,"",location.pathname+location.search+"#"+id);
  target.scrollIntoView({block:"start",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});schedule(true);
 });
 window.addEventListener("scroll",()=>schedule(),{passive:true});
 window.addEventListener("resize",()=>schedule(true),{passive:true});
 new MutationObserver(()=>schedule(true)).observe(content,{subtree:true,childList:true,attributes:true,attributeFilter:["hidden","open"]});
 new MutationObserver(()=>schedule(true)).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
 if(typeof ResizeObserver==="function")new ResizeObserver(()=>schedule(true)).observe(content);
 schedule(true);
});
})();
