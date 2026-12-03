"""Export completed server-side company analysis to a real Excel workbook."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
import json
import math


def build_workbook(job):
    if job.get("state") != "complete":
        raise ValueError("Analysis is not complete")
    wb=Workbook()
    wb.remove(wb.active)
    def add(name,headers,rows,widths=None):
        ws=wb.create_sheet(name)
        for ri,row in enumerate([headers,*rows],1):
            for ci,v in enumerate(row,1):
                cell=ws.cell(ri,ci)
                if isinstance(v,(dict,list)):
                    v=json.dumps(v,ensure_ascii=False)
                if isinstance(v,str):
                    cell.value=ILLEGAL_CHARACTERS_RE.sub("",v)[:32767]
                    cell.data_type="s"
                elif isinstance(v,float) and not math.isfinite(v):
                    cell.value=None
                else:
                    cell.value=v
                if ri==1:
                    cell.fill=PatternFill("solid",fgColor="214E60")
                    cell.font=Font(color="FFFFFF",bold=True)
                elif isinstance(v,(int,float)) and not isinstance(v,bool):
                    cell.number_format="#,##0.0000;[Red](#,##0.0000);0.0000"
                elif isinstance(v,str):
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
        ws.freeze_panes="A2"
        ws.auto_filter.ref=ws.dimensions
        for i in range(1,len(headers)+1):
            ws.column_dimensions[get_column_letter(i)].width=(widths[i-1] if widths and i<=len(widths) else 23)
    financial=job.get("financial") or {}
    company=job.get("company") or {}
    meta=[job.get("ticker"),company.get("name"),job.get("period"),financial.get("period_basis")]
    add("財務指標",["公司代號","公司名稱","財報期間","計算基礎","面向","指標","數值","單位","公式"],
        [meta+[r.get("dimension"),r.get("label"),r.get("value"),r.get("unit"),r.get("formula")] for r in financial.get("eight_features",[])],
        [14,22,16,20,20,27,20,15,48])
    add("Beneish Dechow",["公司代號","財報期間","模型","指標","數值"],
        [[job.get("ticker"),job.get("period"),name,k,v] for name,key in (("Beneish","beneish"),("Dechow","dechow")) for k,v in (financial.get(key) or {}).items()])
    add("完整財務特徵",["財報期間","特徵","數值"],[[job.get("period"),k,v] for k,v in (financial.get("features") or {}).items()])
    periods=job.get("periods",[])
    add("財報來源",["期間","狀態","幣別","版本","SHA-256","下載網址"],
        [[p.get(k) for k in ("period","status","currency","version","sha","source_url")] for p in periods],[16,22,12,19,67,70])
    add("原始財務科目",["期間","欄位","數值","幣別","SHA-256"],
        [[p.get("period"),k,v,p.get("currency"),p.get("sha")] for p in periods for k,v in (p.get("values") or {}).items()],[16,30,22,14,67])
    add("欄位來源",["期間","欄位依據"],[[p.get("period"),r] for p in periods for r in p.get("provenance",[])],[16,100])
    news=job.get("news") or {}
    add("財經新聞",["新聞日期","媒體","標題","前言","分類","決策邊際","分類門檻","分析範圍","原文"],
        [[a.get("published_at"),a.get("source"),a.get("title"),a.get("lead"),(a.get("model_result") or {}).get("label"),(a.get("model_result") or {}).get("decision_margin"),(a.get("model_result") or {}).get("threshold"),a.get("content_scope"),a.get("url")] for a in news.get("articles",[])],
        [23,18,45,65,23,18,18,20,65])
    add("新聞模型依據",["標題","特徵","貢獻","次數","分類方向","文字片段"],
        [[a.get("title"),r.get("term"),r.get("contribution"),r.get("count"),r.get("direction"),r.get("normalized_excerpt")] for a in news.get("articles",[]) for r in (a.get("model_result") or {}).get("feature_evidence",[])],[45,16,18,13,23,60])
    for title,key in (("重大訊息","disclosures"),("法說會","conferences")):
        d=job.get(key) or {}
        add(title,["日期","來源","主旨","摘要","證據類型","官方網址","文件網址","公告詳細來源","簡報索引"],[[r.get(k) for k in ("date","source","title","text","kind","source_url","document_url","reference_url","presentation_index")] for r in d.get("items",[])],[18,23,45,65,25,65,65])
    models=job.get("risk_models") or []
    if models:
        add("財報分類模型",["期間","模型","分類","特徵來源","實際觀測數","總特徵數","狀態"],
            [[job.get("period"),r.get("model") or r.get("report_type"),r.get("prediction"),r.get("source"),r.get("observed_feature_count"),r.get("feature_count"),r.get("status")] for r in models])
        add("分類模型特徵",["期間","模型","特徵","原始值","分級","是否補值"],
            [[job.get("period"),r.get("report_type"),k,v,(r.get("adaptive_grades") or {}).get(k+"__grade012"),k in (r.get("imputed_features") or [])] for r in models for k,v in (r.get("features") or {}).items()])
    historic=(job.get("historical_financial") or {}).get("scores",[])
    if historic:
        add("歷史異常分數",["期間","M-Score","F-Score"],[[r["period"],r.get("m_score"),r.get("f_score")] for r in historic])
    # Scope and source states prevent an empty sheet being interpreted as no events.
    add("資料範圍",["項目","狀態或範圍"],[
        ["財務期間",job.get("period")],["財報類型",{"annual":"年報","quarter":"季報"}.get(job.get("report_type"))],["計算基礎",financial.get("period_basis")],
        ["缺值",financial.get("status")],["未列示科目零值假設",financial.get("absent_line_assumption")],
        ["新聞來源",news.get("source")],["新聞取得狀態",news.get("status")],
        ["新聞分析範圍","歷史新聞摘要" if news.get("archive_used") else "RSS 標題與前言"],
        ["歷史公告備援",bool((job.get("disclosures") or {}).get("archive_used"))],["歷史法說會備援",bool((job.get("conferences") or {}).get("archive_used"))],
        ["每日重大訊息",(job.get("disclosures") or {}).get("daily_status")],
        ["90 日重大訊息",(job.get("disclosures") or {}).get("history_status")],
        ["法說會清單",(job.get("conferences") or {}).get("listing_status")]], [30,80])
    # Primary tab contains the requested indicator table, not a dashboard.
    buf=BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
