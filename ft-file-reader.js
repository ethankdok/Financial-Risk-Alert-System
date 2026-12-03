/* Browser-side local attachment extraction. Never posts raw files to a server. */
(function(){
"use strict";
const MAX_BYTES=15*1024*1024,MAX_TEXT=90000;
const zh=(a,b)=>localStorage.getItem("ft-language")==="en"?b:a;
const scripts={pdf:"https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js",xlsx:"https://cdn.jsdelivr.net/npm/xlsx@0.18.5/dist/xlsx.full.min.js",docx:"https://cdn.jsdelivr.net/npm/mammoth@1.8.0/mammoth.browser.min.js",ocr:"https://cdn.jsdelivr.net/npm/tesseract.js@5.1.0/dist/tesseract.min.js"};
const promises={};
function load(name){
 if(promises[name])return promises[name];
 return promises[name]=new Promise((res,rej)=>{
  const script=document.createElement("script");script.src=scripts[name];script.async=true;script.onload=()=>res();script.onerror=()=>rej(Error(zh("無法載入檔案解析模組","Unable to load file parser")));document.head.appendChild(script);
 });
}
async function pdf(file,status){
 await load("pdf");if(!window.pdfjsLib)throw Error("PDF parser unavailable");
 window.pdfjsLib.GlobalWorkerOptions.workerSrc="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
 const doc=await window.pdfjsLib.getDocument({data:new Uint8Array(await file.arrayBuffer())}).promise;
 const pages=[];for(let i=1;i<=Math.min(doc.numPages,30);i++){
  status(zh("讀取 PDF 第 ","Reading PDF page ")+i+" / "+Math.min(doc.numPages,30));
  const page=await doc.getPage(i);const text=await page.getTextContent();
  pages.push(text.items.map(x=>x.str||"").join(" "));
  if(pages.join("\n").length>=MAX_TEXT)break;
 }
 const full=pages.join("\n");
 if(!full.trim())throw Error(zh("PDF 沒有可擷取文字；掃描文件請改用圖片辨識","No selectable PDF text; use image OCR for scans"));
 return {text:full,format:"pdf",notice:doc.numPages>30?zh("僅擷取前 30 頁；其餘頁面尚未處理","Only the first 30 pages were extracted"):""};
}
async function sheets(file){
 await load("xlsx");if(!window.XLSX)throw Error("Spreadsheet parser unavailable");
 const wb=window.XLSX.read(await file.arrayBuffer(),{type:"array",cellDates:true});
 const out=[];let partial=wb.SheetNames.length>8;
 for(const name of wb.SheetNames.slice(0,8)){
  const rows=window.XLSX.utils.sheet_to_csv(wb.Sheets[name],{blankrows:false});
  if(rows.length>40000)partial=true;
  out.push("["+name+"]\n"+rows.slice(0,40000));
  if(out.join("\n").length>MAX_TEXT){partial=true;break;}
 }
 return {text:out.join("\n"),format:"spreadsheet",notice:partial?zh("工作表或列數已截斷，僅部分擷取","Worksheets or rows were truncated; partial extraction only"):""};
}
async function documentText(file){
 await load("docx");if(!window.mammoth)throw Error("Document parser unavailable");
 const r=await window.mammoth.extractRawText({arrayBuffer:await file.arrayBuffer()});
 return r.value||"";
}
async function imageOCR(file,status){
 await load("ocr");if(!window.Tesseract)throw Error("OCR parser unavailable");
 status(zh("正在辨識圖片中的文字…","Recognizing text in image…"));
 const task=await window.Tesseract.recognize(file,"chi_tra+eng");
 return task.data?.text||"";
}
async function extract(file,status){
 if(file.size>MAX_BYTES)throw Error(zh("檔案不能超過 15MB","File exceeds 15 MB"));
 const ext=(file.name.split(".").pop()||"").toLowerCase();
 if(["txt","csv","json","md"].includes(ext))return {text:await file.text(),format:"text"};
 if(ext==="pdf")return await pdf(file,status);
 if(["xls","xlsx"].includes(ext))return await sheets(file);
 if(ext==="docx")return {text:await documentText(file),format:"document"};
 if(["png","jpg","jpeg","webp"].includes(ext))return {text:await imageOCR(file,status),format:"ocr",notice:zh("OCR 可能漏字或誤讀數字，請核對原圖","OCR may omit text or misread numbers; check the original image")};
 throw Error(zh("不支援此格式","Unsupported file type"));
}
function attach(input,textarea,output){
 if(!input||!textarea)return;
 input.addEventListener("change",async()=>{
  const file=input.files?.[0];if(!file)return;
  const processing=window.FTProcessing?.begin(zh("正在讀取檔案："+file.name,"Reading file: "+file.name));
  const notify=s=>{if(output)output.textContent=s;window.FTProcessing?.update(s,processing);};
  const submit=document.getElementById("ft-home-submit")||document.getElementById("ft-run");
  const wasDisabled=Boolean(submit?.disabled);
  if(submit)submit.disabled=true;
  notify(zh("正在擷取文字：","Extracting text: ")+file.name);
  try{
   const result=await extract(file,notify);
   const content=String(result.text||"").trim();
   if(!content)throw Error(zh("沒有讀到文字","No text was extracted"));
   const clipped=content.length>MAX_TEXT;
   textarea.value=(textarea.value.trim()?textarea.value.trim()+"\n\n":"")+content.slice(0,MAX_TEXT);
   const notes=[];
   if(result.notice)notes.push(result.notice);
   if(clipped)notes.push(zh("超過 90,000 字，僅部分匯入","Over 90,000 characters; only partially imported"));
   if(result.format==="pdf")notes.push(zh("僅擷取文字層；圖表、圖片數字未核對","Text layer only; chart and image figures were not verified"));
   notify((notes.length?zh("部分擷取：","Partially extracted: "):zh("已擷取文字：","Text extracted: "))+file.name+(notes.length?" · "+notes.join("；"):"")+zh(" · 尚未執行官方查證"," · Official verification not yet run"));
  }catch(e){notify((e.message||zh("檔案解析失敗","File parsing failed"))+" · "+file.name);}
  finally{window.FTProcessing?.finish(processing);if(submit&&!wasDisabled)submit.disabled=false;input.value="";}
 });
}
window.FTFileReader={attach};
})();