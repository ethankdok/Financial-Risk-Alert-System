#!/usr/bin/env python3
# coding: utf-8
"""Quality audit of crawled FinTrust text; saves only 100-char previews, never fulltext."""
import argparse,csv,re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote
POSITIVE=("成長","年增","獲利","改善","突破","核准","獲獎","收足","營收增加","合作","績優","轉盈","新高")
NEGATIVE=("虧損","淨損","逾期","裁罰","判刑","訴訟","違反","保留意見","信用損失","減損","內控缺失","重編","不實","損失","倒閉","違約")
NEGATIVE_WEAK=("更正","暫停","延期","延長","處置","注意交易","放棄","辭任","減資","催繳","異動","展延","調查")
COMPANY={"8084":"巨虹","2358":"廷鑫","8927":"北基","4132":"國鼎","8935":"邦泰","1806":"冠軍","4950":"牧東","3191":"和進"}
FIELDS=["company_code","source_date","source_title","extracted_title","source_url","final_url","status","text_chars","company_mentioned","title_match","quality_flags","sentiment_score","positive_hits","negative_hits","weak_negative_hits","negative_words","preview_head_100","preview_tail_100"]
# Attach the 192 control aliases when they exist; do not mark unknown controls as absent.
_controls_path=Path(__file__).resolve().with_name("control_manifest_192.csv")
if _controls_path.exists():
    with _controls_path.open(encoding="utf-8-sig",newline="") as _fh:
        COMPANY.update({r.get("ticker",""):r.get("alias","") for r in csv.DictReader(_fh) if r.get("ticker") and r.get("alias")})
def count(t,words):return {w:t.count(w) for w in words if t.count(w)}
def quality(crawl,root):
    output=[]; root=Path(root).resolve()
    with Path(crawl).open(encoding="utf-8-sig",newline="") as f: rows=list(csv.DictReader(f))
    for row in rows:
        a={k:"" for k in FIELDS}
        a.update(company_code=row.get("company_code",""),source_date=row.get("source_date",""),source_title=row.get("source_title",""),extracted_title=row.get("extracted_title",""),source_url=row.get("url",""),final_url=row.get("final_url",""),status=row.get("status",""),text_chars=row.get("text_chars",""))
        flags=[];path=unquote(row.get("final_url") or row.get("url",""))
        title=row.get("extracted_title","")
        if re.search(r"/investor-documents/|/search/list\.aspx|/news-categories",path,re.I):flags.append("generic_index_path")
        if re.search(r"^(私募專區|新聞列表|搜尋結果|最新消息|投資人專區)$",title):flags.append("generic_page_title")
        if not title:flags.append("missing_page_title")
        if row.get("date_conflict"):flags.append("publication_date_mismatch")
        if row.get("status")=="TEXT_EXTRACTED_UNVERIFIED":
            rel=row.get("text_file","");full=(root/rel).resolve()
            if not rel or not full.is_relative_to(root) or not full.is_file():
                flags.append("text_file_missing")
            else:
                text=full.read_text(encoding="utf-8",errors="replace")
                a["preview_head_100"]=re.sub(r"\s+"," ",text[:100])
                a["preview_tail_100"]=re.sub(r"\s+"," ",text[-100:])
                name=COMPANY.get(row.get("company_code",""),"")
                a["company_mentioned"]=int(bool(name and (name in text or name in title)))
                if name and not a["company_mentioned"]:flags.append("company_absent")
                # 2+ Chinese character title blocks / numeric IDs as a simple consistency hint.
                tokens=re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}|\d{2,}",row.get("source_title",""))
                found=sum(x in (title+" "+text[:400]) for x in tokens)
                a["title_match"]=round(found/max(1,len(tokens)),3)
                if tokens and not found:flags.append("title_unmatched")
                norm=re.sub(r"\s+","",text)
                pos,neg,weak=[count(norm,v) for v in (POSITIVE,NEGATIVE,NEGATIVE_WEAK)]
                total=lambda x:sum(x.values())
                a["positive_hits"],a["negative_hits"],a["weak_negative_hits"]=total(pos),total(neg),total(weak)
                a["negative_words"]="|".join(f"{k}:{v}" for k,v in neg.items())
                score=max(-1,min(1,(2*total(pos)-2*total(neg)-total(weak))/3))
                a["sentiment_score"]=round(score,6)
                if abs(score)==1:flags.append("saturated_score")
                if "新聞搜尋" in text[:200]:
                    flags.append("site_search_navigation_present")
                if len(text)<500:flags.append("short_text")
        a["quality_flags"]="|".join(flags)
        output.append(a)
    return output
def main():
    p=argparse.ArgumentParser()
    for k in ("crawl","articles","out"):p.add_argument("--"+k,required=True,type=Path)
    a=p.parse_args();rows=quality(a.crawl,a.articles);a.out.parent.mkdir(parents=True,exist_ok=True)
    with a.out.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader();w.writerows(rows)
    selected=[x for x in rows if x["status"]=="TEXT_EXTRACTED_UNVERIFIED"]
    print("Audited extracted:",len(selected),"flag counts:",dict(Counter(flag for x in selected for flag in x["quality_flags"].split("|") if flag)))
if __name__=="__main__":main()
