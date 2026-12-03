"""User-supplied trained Python pipelines, not native JCAATs.
Source feature contracts are preserved; only server-derived features enter company jobs.
"""
from pathlib import Path
from functools import lru_cache
import sys
import os
import json
import math
import zlib
import base64

ROOT=Path(os.getenv("FINTRUST_DUAL_RUNTIME",str(Path(__file__).resolve().parents[2]/"dual_runtime")))
FINANCE=["operating_margin","debt_ratio","cash_conversion_ratio"]
TEXT=["Significant_Estimates","Foreign_Currencies","Revenue_Recognition","Auditor_Report"]
FIELDS={"quarter":FINANCE+[f"{s}_{m}" for s in TEXT for m in ("JSD","Cosine")]}
FIELDS["annual"]=FIELDS["quarter"]+["M_Score","F_Score"]


def core():
    if not (ROOT/"python_predict_core.py").is_file():
        raise FileNotFoundError("Dual model runtime not installed")
    if str(ROOT) not in sys.path:
        sys.path.insert(0,str(ROOT))
    from python_predict_core import infer
    return infer


def runtime_ready():
    try:
        infer=core()
        return all(infer(json.loads((ROOT/"examples"/f"{kind}_request.json").read_text()))["status"]=="ok" for kind in FIELDS)
    except Exception:
        return False


@lru_cache(maxsize=1)
def archive():
    return json.loads((ROOT/"archived_raw_features.json").read_text())


def num(v):
    return float(v) if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) else None


def ratio(a,b,mult=1):
    a,b=num(a),num(b)
    return mult*a/b if a is not None and b not in (None,0) else None


def extract_text(raw,filename,code,period):
    # Same archived source parser, same tag identities, whitespace and bigram method.
    # Store bounded compressed official text only inside the job; never truncate before scoring.
    try:
        core()
        from source_text.parser import parse_document
        src,_,texts,_=parse_document(raw,filename,{})
        if src["公司代號"]!=code or f'{src["年度"]}Q{src["季別"]}'!=period or src["財報口徑"]!="合併CR":
            return {}
        from source_text.metrics import SECTIONS
        result={}
        for key,label in zip(TEXT,list(SECTIONS)[:4]):
            txt=texts.get(label)
            if not txt or len(txt)>100000:
                continue
            packed=base64.b64encode(zlib.compress(txt.encode("utf-8"))).decode("ascii")
            if len(packed)<=45000:
                result[key]=packed
        return result
    except (ValueError,ImportError,OSError,TypeError,KeyError):
        return {}


def live_features(kind,period,periods):
    values={k:None for k in FIELDS[kind]}
    by={r["period"]:r for r in periods if r.get("status")=="available"}
    current=by.get(period)
    if not current:
        return values
    current_values=current.get("values") or {}
    values["debt_ratio"]=ratio(current_values.get("liabilities"),current_values.get("assets"),100)
    prior_year=by.get(str(int(period[:4])-1)+period[4:])
    q=int(period[-1])
    if kind=="annual" and q!=4:
        return values
    previous=by.get(period[:4]+"Q"+str(q-1)) if q>1 else None
    def flow(k):
        a=num(current_values.get(k))
        if kind=="annual" or q==1:
            return a
        if not previous or previous.get("currency")!=current.get("currency") or previous.get("scope")!=current.get("scope"):
            return None
        b=num((previous.get("values") or {}).get(k))
        return a-b if a is not None and b is not None else None
    values["operating_margin"]=ratio(flow("operating_income"),flow("sales"),100)
    values["cash_conversion_ratio"]=ratio(flow("cfo"),flow("net_income"))
    if prior_year and prior_year.get("scope")==current.get("scope"):
        core()
        from source_text.metrics import compare
        for key in TEXT:
            a=(prior_year.get("_model_text") or {}).get(key)
            b=(current.get("_model_text") or {}).get(key)
            if a and b:
                x,y=(zlib.decompress(base64.b64decode(v)).decode("utf-8") for v in (a,b))
                js,cs,*_=compare(x,y)
                values[key+"_JSD"],values[key+"_Cosine"]=num(js),num(cs)
    # Training annual M/F are candidate scores; do not substitute the separately
    # implemented published M/F formulas without a verified equivalence mapping.
    return values


def infer_features(payload,source):
    kind=payload["report_type"]
    features=payload["features"]
    observed=sum(num(v) is not None for v in features.values())
    base={"report_type":kind,"source":source,"features":features,"observed_feature_count":observed,"feature_count":len(FIELDS[kind])}
    if observed<3:
        return {**base,"status":"unavailable","reason":"insufficient_measured_features"}
    result=core()(payload)
    from app.services.dual_model_explanation import explain_model
    try:
        result["explanation"]=explain_model(kind,features,result["prediction"])
    except (ValueError,TypeError,KeyError,AttributeError):
        # Classification remains valid even when optional explanation cannot be computed.
        result["explanation"]={"method":"unavailable"}
    return {**result,**base,"imputed_features":[k for k,v in features.items() if v is None]}


def company_models(code,period,periods=(),report_type=None):
    # Explicit company jobs execute exactly one classifier. Legacy lookup without a type may enumerate both.
    if report_type not in (None,"annual","quarter") or (report_type=="annual" and not period.endswith("Q4")):
        raise ValueError("Invalid report type / period")
    kinds=[report_type] if report_type else (["annual","quarter"] if period.endswith("Q4") else ["quarter"])
    try:
        core()
        archived=archive()
    except (OSError,ImportError):
        return []
    result=[]
    for kind in kinds:
        values=live_features(kind,period,periods)
        source="live_filing"
        stored=archived.get(kind,{}).get(code+"_"+period)
        # Never mix archived values from another company/period or silently combine
        # heterogeneous versions. Exact archived research row is a separate basis.
        if stored is not None and sum(v is not None for v in values.values())<len(values):
            values=stored
            source="archived_research_features"
        result.append(infer_features({"report_type":kind,"company_code":code,"reporting_period":period,"features":values},source))
    return result
