"""Text comparison on actual submitted documents or dated archived summaries."""
from collections import Counter
import math
import re
from sklearn.feature_extraction.text import TfidfVectorizer


def tokens(s):
    result=[]
    for word in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+",str(s).lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+",word):
            result.extend([word[i:i+2] for i in range(len(word)-1)] or [word])
        else:
            result.append(word)
    return result


def compare_texts(prior,current):
    if not isinstance(prior,str) or not isinstance(current,str) or max(len(prior),len(current))>20000:
        raise ValueError("兩份文字各限 20,000 字")
    a,b=Counter(tokens(prior)),Counter(tokens(current))
    if not a or not b:
        raise ValueError("請提供兩份可分析文字")
    sa,sb=sum(a.values()),sum(b.values())
    jsd=0.
    changes=[]
    for term in sorted(a.keys()|b.keys()):
        p,q=a[term]/sa,b[term]/sb
        m=(p+q)/2
        jsd+=.5*((p*math.log2(p/m) if p else 0)+(q*math.log2(q/m) if q else 0))
        changes.append({"term":term,"prior":a[term],"current":b[term],"change":q-p})
    matrix=TfidfVectorizer(analyzer=tokens).fit_transform([prior,current])
    cosine=float((matrix[0]@matrix[1].T).toarray()[0,0])
    return {"jsd":round(max(0,min(1,jsd)),6),"cosine":round(max(0,min(1,cosine)),6),
            "token_counts":[sa,sb],"terms":sorted(changes,key=lambda x:abs(x["change"]),reverse=True)[:12],
            "method":"中文雙字詞／英數詞；base-2 JSD；TF-IDF Cosine","scope":"輸入文字的描述性比較"}
