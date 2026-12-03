#!/usr/bin/env node
// Reproducible text-only Chinese rumor benchmark; never a Taiwan investment-fraud verdict.
// Usage: node scripts/research/train_weibo_rumor_pilot.mjs path/to/weibo_data.csv
import fs from "node:fs";
import {createHash} from "node:crypto";
const path=process.argv[2];
if(!path){console.error("Usage: node train_weibo_rumor_pilot.mjs <weibo_data.csv>");process.exit(2)}
const source=fs.readFileSync(path,"utf8");
const digest=createHash("sha256").update(source).digest("hex");
const norm=s=>s.toLowerCase().replace(/https?:\/\/\S+/g,"").replace(/@[\p{L}\p{N}_-]+/gu,"").replace(/[^\p{L}\p{N}]/gu,"");
const hash=x=>{let h=2166136261;for(let i=0;i<x.length;i++){h^=x.charCodeAt(i);h=Math.imul(h,16777619)}return h>>>0};
const map=new Map();let malformed=0,short=0,dups=0,conflicts=0;
const rows=source.split(/\r?\n/).slice(1);
for(const line of rows){
 if(!line.trim())continue;
 const m=line.match(/^(.*?),\s*([mf]),\s*(\d+),\s*(.*?),\s*(\d+),\s*(\d+),\s*(.*?),\s*(\d+),\s*(\d+),\s*([01])\s*$/);
 if(!m){malformed++;continue}
 const text=m[1].trim(),n=norm(text),label=+m[10];
 if(n.length<12){short++;continue}
 if(map.has(n)){dups++;if(map.get(n).label!==label){map.get(n).bad=true;conflicts++}}
 else map.set(n,{text,n,label});
}
const data=[...map.values()].filter(x=>!x.bad),size=data.length;
const root=Array.from({length:size},(_,i)=>i),find=i=>{while(root[i]!==i){root[i]=root[root[i]];i=root[i]}return i};
function union(a,b){a=find(a);b=find(b);if(a!==b)root[Math.max(a,b)]=Math.min(a,b)}
const six=s=>{const z=new Set();for(let i=0;i+6<=s.length;i++)z.add(s.slice(i,i+6));return z};
const sh=data.map(x=>six(x.n)),index=new Map();let merged=0;
for(let i=0;i<size;i++){
 const q=sh[i],freq=new Map();
 for(const token of q){const ids=index.get(token)||[];if(ids.length<=300){for(const j of ids)freq.set(j,(freq.get(j)||0)+1)}}
 for(const [j,c] of freq){const jac=c/(q.size+sh[j].size-c);if(jac>=.8){union(i,j);merged++}}
 for(const token of q){let z=index.get(token);if(!z){z=[];index.set(token,z)}z.push(i)}
}
const groups=new Map;
for(let i=0;i<size;i++){const r=find(i);if(!groups.has(r))groups.set(r,[]);groups.get(r).push(i)}
const tr=[],dv=[],ts=[];
for(const [,indices] of groups){const h=hash(data[indices[0]].n)%100,target=h<70?tr:h<85?dv:ts;for(const i of indices)target.push(data[i])}
const extract=x=>{const s=x.n.slice(0,400),st=new Set();for(let k=2;k<=4;k++)for(let i=0;i+k<=s.length;i++)st.add(s.slice(i,i+k));return [...st]};
const trT=tr.map(extract),df=new Map();for(const tok of trT)for(const t of tok)df.set(t,(df.get(t)||0)+1);
const terms=[...df.entries()].filter(x=>x[1]>=2&&x[1]<=tr.length*.9).map(x=>x[0]).sort(),vocab=new Map(terms.map((t,i)=>[t,i])),d=terms.length,N=tr.length;
function encode(samples){return samples.map(x=>{const out=[];let ss=0;for(const tok of extract(x)){const id=vocab.get(tok);if(id===undefined)continue;const v=1+Math.log((N+1)/((df.get(tok)||0)+1));out.push([id,v]);ss+=v*v}ss=Math.sqrt(ss)||1;return out.map(([id,v])=>[id,v/ss])})}
const X=encode(tr),Xv=encode(dv),Xt=encode(ts);
const count=[tr.filter(x=>x.label===0).length,tr.filter(x=>x.label===1).length];
if(!count[0]||!count[1]||!dv.length||!ts.length)throw Error("Not enough samples in train / val / test");
const W=new Float64Array(d),bias={v:0};
let seed=42;const rng=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296};
const dot=x=>x.reduce((a,[id,v])=>a+W[id]*v,bias.v);
const sigmoid=z=>z>=0?1/(1+Math.exp(-z)):Math.exp(z)/(1+Math.exp(z));
const predict=x=>x.map(z=>sigmoid(dot(z)));
function score(samples,probs,threshold=.5){
 let tp=0,fp=0,fn=0,tn=0,rank=[];
 samples.forEach((x,i)=>{const guess=probs[i]>=threshold; if(x.label){if(guess)tp++;else fn++}else{if(guess)fp++;else tn++}rank.push({prob:probs[i],y:x.label})});
 const precision=tp/(tp+fp||1),recall=tp/(tp+fn||1),f1=2*precision*recall/(precision+recall||1),accuracy=(tp+tn)/(samples.length||1);
 rank.sort((a,b)=>b.prob-a.prob);let hits=0,sum=0;for(let i=0;i<rank.length;i++){if(rank[i].y){hits++;sum+=hits/(i+1)}}
 const round=x=>+x.toFixed(4);
 return {accuracy:round(accuracy),precision:round(precision),recall:round(recall),f1:round(f1),average_precision:round(sum/(hits||1)),confusion_matrix:[[tn,fp],[fn,tp]],support:samples.length,positive:tp+fn};
}
const weights=count.map(c=>N/(2*c));
for(let epoch=0;epoch<22;epoch++){
 const order=Array.from({length:N},(_,i)=>i);
 for(let i=N-1;i>0;i--){const j=Math.floor(rng()*(i+1));[order[i],order[j]]=[order[j],order[i]]}
 const rate=1.5/(1+.13*epoch);
 for(const i of order){const x=X[i],y=tr[i].label,p=sigmoid(dot(x)),g=(p-y)*weights[y];bias.v-=rate*g*.22;for(const [id,v]of x)W[id]-=rate*g*v}
}
const vP=predict(Xv),tP=predict(Xt);
const best=[.3,.35,.4,.45,.5,.55,.6,.65,.7].map(t=>({t,m:score(dv,vP,t)})).sort((a,b)=>b.m.f1-a.m.f1)[0];
const finance=/(?:投资|金融|股票|股市|基金|银行|央行|证券|炒股|货币|股价|理财|外汇|汇率|人民币|保险|上市|期货|房地产|资本|财报|网贷|借贷|借款|股民|融资|债券|原油|财经)/;
const financial_ts=ts.map((x,i)=>({x,p:tP[i]})).filter(z=>finance.test(z.x.text));
const out={
 purpose:"general_Chinese_social_media_rumor_detection_not_Taiwan_financial_news",
 source:"https://github.com/Ivan12138/weiboRumor-dataset",
 source_sha256:digest,labels:{"0":"non-rumor","1":"rumor"},
 cleaning:{source_records:rows.filter(x=>x.trim()).length,malformed,too_short:short,exact_duplicates:dups,label_conflicts:conflicts,usable:size,near_duplicate_links:merged,similarity_clusters:groups.size},
 split:{train:tr.length,validation:dv.length,test:ts.length,train_positive:count[1],validation_positive:dv.filter(x=>x.label).length,test_positive:ts.filter(x=>x.label).length},
 model:{features:"character TF-IDF 2-4 grams, min_doc_frequency=2",algorithm:"balanced binary logistic SGD",epochs:22,seed:42,similarity_group_threshold:.8,threshold_selected_by:"highest validation F1",threshold:best.t},
 validation:best.m,test:score(ts,tP,best.t),out_of_domain_financial_sample_count:financial_ts.length,
 caution:"Research benchmark only: event-level paraphrases may remain across groups. The finance-keyword subset is far too small to claim Taiwan financial-news quality."
};
console.log(JSON.stringify(out,null,2));
