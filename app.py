from __future__ import annotations

import os
import re
import secrets
import json
import time
from urllib.request import Request as URLRequest, urlopen as open_http_url
from urllib.error import URLError
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, session, send_from_directory
from financial_routes import create_financial_blueprint
from company_directory import create_company_directory_blueprint
from research_routes import create_research_blueprint
from integrity_routes import create_integrity_blueprint
from b2b_routes import create_b2b_blueprint
from fintrust_client import FinTrustClient, FinTrustClientError
from flask_data_repository import DuplicateRecordError, build_flask_data_repository
from member_services import MemberAuthService, NotificationService, bool_int, create_email_provider, utc_now_str
from werkzeug.security import check_password_hash, generate_password_hash

from data_shift import data_shift_bp

BASE_DIR = Path(__file__).resolve().parent
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV == "production"
SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
if IS_PRODUCTION and not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be configured when APP_ENV=production")

app = Flask(__name__, static_folder=None)
app.secret_key = SECRET_KEY or "dev-change-this-secret-key"
app.config.update(
    SESSION_COOKIE_NAME="__session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
)


@app.after_request
def prevent_private_api_caching(response):
    # Firebase Hosting/CDN must never cache member, administrator or analysis API responses.
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store, max-age=0"
        response.vary.add("Cookie")
    return response


def _financial_admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapped


app.register_blueprint(create_financial_blueprint(admin_required=_financial_admin_required))
app.register_blueprint(create_company_directory_blueprint())
app.register_blueprint(data_shift_bp)
app.register_blueprint(create_research_blueprint())
app.register_blueprint(create_integrity_blueprint())
app.register_blueprint(create_b2b_blueprint())

repository = build_flask_data_repository(BASE_DIR)
repository.initialize()
member_auth = MemberAuthService(repository, app_env=APP_ENV)


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _public_admin(admin: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": admin["id"],
        "username": admin["username"],
        "display_name": admin["display_name"],
        "role": admin["role"],
        "is_active": int(admin.get("is_active", 1)),
        "created_at": admin.get("created_at"),
    }


def _public_member(member: dict[str, Any]) -> dict[str, Any]:
    return {
        "uid": member["uid"],
        "email": member["email"],
        "display_name": member.get("display_name") or member.get("email"),
        "account_status": member.get("account_status", "active"),
        "auth_provider": member.get("auth_provider", "unknown"),
        "created_at": member.get("created_at"),
        "updated_at": member.get("updated_at"),
    }


def _demo_seed_enabled() -> bool:
    configured = os.getenv("ALLOW_DEMO_SEED_DATA")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes", "on"}
    return repository.backend_name == "sqlite"


def ensure_seed_data() -> None:
    """Keep local demo data without auto-creating production Firestore records.

    Firestore production deployments should receive data through an explicit
    migration/upsert step. Set ALLOW_DEMO_SEED_DATA=true only for local or
    disposable demo environments.
    """
    if not _demo_seed_enabled():
        return

    admins = repository.list_admins()
    if not admins:
        repository.create_admin({
            "username": "admin001",
            "password_hash": generate_password_hash("demo1234"),
            "display_name": "Ethan",
            "role": "系統管理員",
            "is_active": 1,
            "created_at": now_str(),
        })
        repository.create_admin({
            "username": "admin002",
            "password_hash": generate_password_hash("demo5678"),
            "display_name": "John",
            "role": "內容審核員",
            "is_active": 1,
            "created_at": now_str(),
        })

    primary_admin = repository.get_admin_by_username("admin001")
    if not primary_admin:
        return
    admin_id = int(primary_admin["id"])

    if not repository.list_keywords():
        seeds = [
            ("保證獲利", "保證報酬", "高", "人工匯入", "對投資結果做確定性承諾。"),
            ("內線消息", "未公開消息", "高", "X", "宣稱取得未公開資訊，需提高警覺。"),
            ("加入 VIP", "行動誘導", "中", "X", "引導使用者加入特定會員或群組。"),
            ("最後機會", "心理壓力", "中", "Yahoo 財經", "以時間急迫降低使用者查證時間。"),
        ]
        for phrase, category, risk, source, reason in seeds:
            timestamp = now_str()
            repository.create_keyword({
                "phrase": phrase,
                "category": category,
                "risk": risk,
                "source": source,
                "reason": reason,
                "status": "active",
                "approved_by": admin_id,
                "approved_at": timestamp,
                "updated_by": admin_id,
                "updated_at": timestamp,
            })

    if not repository.list_risk_features():
        features = [
            (
                "保證報酬／低風險高報酬",
                "金融高風險主張",
                3,
                ["保證獲利", "穩賺不賠", "一定漲停", "保證翻倍", "零風險高報酬", "保證報酬"],
                "對未來投資報酬做確定性承諾，或宣稱高報酬同時幾乎沒有風險。",
                "本文出現保證報酬或低風險高報酬主張，屬於重要投資風險警訊。",
            ),
            (
                "內線／未公開消息訴求",
                "可信感強化",
                3,
                ["內線消息", "公司高層透露", "主力準備拉抬", "未公開消息", "內部人士透露"],
                "宣稱掌握尚未公開、內線或一般投資人無法驗證的資訊。",
                "本文以內線或未公開消息建立可信感，但缺乏正式公開來源支持。",
            ),
            (
                "來源不可驗證",
                "來源可信度",
                2,
                ["獨家消息", "內部消息", "匿名人士指出", "消息人士透露", "不能公開來源"],
                "重要主張未提供可追溯、可驗證的正式來源。",
                "本文的重要主張目前缺乏可驗證來源，建議對照公開資訊觀測站或正式公告。",
            ),
            (
                "急迫性／時間壓力",
                "心理壓力",
                2,
                ["立即", "今晚截止", "最後機會", "現在處理", "馬上買", "立刻加入", "今天最後"],
                "透過時間限制或立即行動要求促使使用者快速做決定。",
                "本文使用時間壓力降低使用者查證與思考時間。",
            ),
            (
                "稀缺性訴求",
                "心理壓力",
                1,
                ["名額有限", "僅剩三席", "前50名", "額滿即止", "限量名額", "最後幾個名額"],
                "利用名額、數量或機會有限製造錯失焦慮。",
                "本文利用稀缺性增加行動壓力；此特徵單獨出現時不一定代表高風險。",
            ),
            (
                "群組／私訊／外部導流",
                "行動誘導",
                2,
                ["加入VIP", "加入 VIP", "私訊老師", "聯絡助理", "點擊連結", "加入LINE", "加入 LINE", "下載APP", "下載 App"],
                "要求使用者加入群組、私訊特定對象、下載 App 或前往外部連結。",
                "本文包含群組、私訊或外部導流行為，應確認對方身分、平台與連結來源。",
            ),
            (
                "未驗證權威訴求",
                "可信感強化",
                1,
                ["老師推薦", "專家預測", "法人透露", "官方合作", "金管會認證", "分析師保證"],
                "透過權威、專業或官方身分提高說服力，但相關身分或合作未經驗證。",
                "本文使用權威身分強化可信感，仍需透過正式來源獨立查證。",
            ),
            (
                "社會認同／從眾訴求",
                "社會影響",
                2,
                ["大家都買了", "大家都上車了", "群友都賺錢", "會員都獲利", "已經很多人獲利", "很多人都買", "大家都在買"],
                "利用他人已參與或已獲利的描述，製造從眾與社會認同壓力。",
                "本文透過『大家都在做』或『大家都賺錢』建立從眾感，可能降低個別投資人的查證意願。",
            ),
        ]
        for name, dimension, weight, keywords, definition, explain in features:
            repository.create_risk_feature({
                "name": name,
                "dimension": dimension,
                "weight": weight,
                "keywords": keywords,
                "definition": definition,
                "explain": explain,
                "status": "active",
                "updated_by": admin_id,
                "updated_at": now_str(),
            })


ensure_seed_data()


def audit(action: str, target: str, summary: str, before=None, after=None, admin_id=None) -> None:
    repository.append_audit({
        "admin_id": admin_id or session.get("admin_id"),
        "action": action,
        "target": target,
        "summary": summary,
        "before": before,
        "after": after,
        "created_at": now_str(),
    })


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapped


def current_admin() -> dict[str, Any] | None:
    admin_id = session.get("admin_id")
    if not admin_id:
        return None
    admin = repository.get_admin(int(admin_id), active_only=True)
    return _public_admin(admin) if admin else None


def current_member() -> dict[str, Any] | None:
    member_uid = session.get("member_uid")
    if not member_uid:
        return None
    member = repository.get_member(str(member_uid))
    if not member or member.get("account_status") != "active":
        return None
    return _public_member(member)


def member_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not current_member():
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapped


def system_admin_required(fn):
    """Only active administrators with the 系統管理員 role may continue."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        admin = current_admin()
        if not admin:
            return jsonify({"error": "unauthorized"}), 401
        if admin["role"] != "系統管理員":
            return jsonify({"error": "forbidden", "message": "只有系統管理員可以管理管理員帳號"}), 403
        return fn(*args, **kwargs)
    return wrapped


def notification_job_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        expected = os.getenv("NOTIFICATION_JOB_TOKEN", "").strip()
        production = IS_PRODUCTION
        if not expected:
            if production:
                return jsonify({"error": "NOTIFICATION_JOB_TOKEN must be configured in production"}), 503
            return fn(*args, **kwargs)
        provided = request.headers.get("X-Notification-Job-Token", "")
        if not secrets.compare_digest(provided, expected):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapped


@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": "financial-risk-web",
        "datastore_backend": repository.backend_name,
    })


@app.post("/api/financial/text-comparison")
def compare_financial_text():
    from text_comparison import compare_texts
    if request.content_length and request.content_length>200000:
        return jsonify({"success":False,"error":"文字過長"}),413
    body=request.get_json(silent=True)
    if not isinstance(body,dict):
        return jsonify({"success":False,"error":"請提供兩份文字"}),400
    try:
        return jsonify({"success":True,"data":compare_texts(body.get("prior"),body.get("current"))})
    except ValueError as exc:
        return jsonify({"success":False,"error":str(exc)}),400


@app.get("/api/research/annual-model-results/<ticker>/<int:year>")
def annual_model_result(ticker: str, year: int):
    """Read-only published MOPS calculation output; not live ML inference."""
    if not ticker.isdigit() or len(ticker) not in (4, 5, 6) or not 2021 <= year <= 2025:
        return jsonify({"error": "invalid company or year"}), 400
    with (BASE_DIR / "ft-mops-data.json").open(encoding="utf-8") as source:
        snapshot = json.load(source)
    for industry, companies in snapshot["industries"].items():
        company = companies.get(ticker)
        if company and str(year) in company["years"]:
            return jsonify({"success": True, "data": {"ticker": ticker, "company": company["name"], "industry": industry, "year": year, "result_kind": "archived_mops_financial_model_calculation", "record": company["years"][str(year)]}})
    return jsonify({"error": "no published annual financial model result"}), 404


@app.route("/")
def home():
    return send_from_directory(BASE_DIR, "index.html")


# The catch-all serves web assets only: never source code, databases, archives or data directories.
_STATIC_SUFFIXES = {".html", ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".woff", ".woff2"}
_STATIC_DIRECTORIES = ("static/", "templates/")


_UNSERVABLE_MARKERS = ("backup", "_before_", ".bak", ".orig", ".tmp", "~", ":", "%", "\x00")


def _servable(filename: str) -> bool:
    parts = filename.replace("\\", "/").split("/")
    if any(part.startswith(".") or part == "" for part in parts):
        return False
    if any(marker in filename.lower() for marker in _UNSERVABLE_MARKERS):
        return False  # local backup/temp copies, Windows streams, residual or double URL encodings
    if len(parts) > 1 and not filename.startswith(_STATIC_DIRECTORIES):
        return False
    suffix = Path(filename).suffix.lower()
    return suffix in _STATIC_SUFFIXES or (suffix == "" and (BASE_DIR / f"{filename}.html").is_file())


_ROSTER_SOURCES = {
    "listed": ("https://openapi.twse.com.tw/v1/opendata/t187ap03_L", "application/json; charset=utf-8"),
    "otc": ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", "application/json; charset=utf-8"),
    "otc-csv": ("https://mopsfin.twse.com.tw/opendata/t187ap03_O.csv", "text/csv; charset=utf-8"),
}
_ROSTER_TTL_SECONDS = 6 * 60 * 60
_roster_cache: dict[str, tuple[float, bytes]] = {}


@app.get("/data/companies/otc-csv")
def public_company_directory(market: str = "otc-csv"):
    """Official OTC CSV fallback only; listed/OTC JSON uses the directory blueprint.

    Fixed allowlist only; no user-controlled URL or arbitrary proxy.
    """
    source = _ROSTER_SOURCES.get(market)
    if source is None:
        return jsonify({"error": "not found"}), 404
    now = time.monotonic()
    cached = _roster_cache.get(market)
    if cached and now - cached[0] < _ROSTER_TTL_SECONDS:
        data = cached[1]
    else:
        try:
            req = URLRequest(
                source[0],
                headers={"User-Agent": "FinTrust-CompanyDirectory/1.0", "Accept": "application/json,text/csv"},
            )
            with open_http_url(req, timeout=12) as response:
                data = response.read(3 * 1024 * 1024 + 1)
            if len(data) > 3 * 1024 * 1024:
                return jsonify({"error": "official company directory exceeds size limit"}), 502
            _roster_cache[market] = (now, data)
        except (URLError, TimeoutError, OSError):
            if cached:
                data = cached[1]
            else:
                return jsonify({"error": "official company directory is temporarily unavailable"}), 503
    response = Response(data, mimetype=source[1].split(";")[0])
    response.headers["Cache-Control"] = "public, max-age=900"
    return response


@app.route("/<path:filename>")
def static_files(filename):
    # Public, audited MOPS indicator snapshot only; do not enable arbitrary .json downloads.
    if filename == "ft-mops-data.json":
        source = BASE_DIR / filename
        if source.is_file():
            response = send_from_directory(BASE_DIR, filename)
            response.headers["Cache-Control"] = "public, max-age=3600"
            return response
        return jsonify({"error": "not found"}), 404
    if not _servable(filename):
        return jsonify({"error": "not found"}), 404
    requested = BASE_DIR / filename
    if not requested.suffix:
        html_filename = f"{filename}.html"
        if (BASE_DIR / html_filename).is_file():
            return send_from_directory(BASE_DIR, html_filename)
    return send_from_directory(BASE_DIR, filename)


@app.post("/api/auth/login")
def api_login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    admin_row = repository.get_admin_by_username(username, active_only=True)
    if not admin_row or not check_password_hash(admin_row["password_hash"], password):
        return jsonify({"error": "帳號或密碼錯誤"}), 401

    session.clear()
    session["admin_id"] = int(admin_row["id"])
    admin = {
        "id": int(admin_row["id"]),
        "username": admin_row["username"],
        "name": admin_row["display_name"],
        "role": admin_row["role"],
    }
    audit("登入", "管理後台", "管理員登入系統", after={"username": username, "role": admin_row["role"]}, admin_id=int(admin_row["id"]))
    return jsonify(admin)


@app.post("/api/auth/logout")
@login_required
def api_logout():
    admin = current_admin()
    audit("登出", "管理後台", "管理員登出系統")
    session.clear()
    return jsonify({"ok": True, "admin": admin})


@app.get("/api/auth/me")
def api_me():
    admin = current_admin()
    if not admin:
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"id": admin["id"], "username": admin["username"], "name": admin["display_name"], "role": admin["role"]})


@app.post("/api/member/auth/register")
def member_register():
    data = request.get_json(silent=True) or {}
    try:
        member = member_auth.register_local(
            email=str(data.get("email", "")),
            password=str(data.get("password", "")),
            display_name=str(data.get("display_name", "")),
        )
    except DuplicateRecordError:
        return jsonify({"error": "此 Email 已建立會員帳號"}), 409
    except (RuntimeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400
    session.clear()
    session["member_uid"] = member["uid"]
    return jsonify({"member": _public_member(member)}), 201


@app.post("/api/member/auth/login")
def member_login():
    data = request.get_json(silent=True) or {}
    try:
        member = member_auth.login_local(email=str(data.get("email", "")), password=str(data.get("password", "")))
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 400
    if not member:
        return jsonify({"error": "Email 或密碼錯誤"}), 401
    session.clear()
    session["member_uid"] = member["uid"]
    return jsonify({"member": _public_member(member)})


@app.get("/api/member/auth/web-config")
def member_firebase_web_config():
    """Only Firebase web SDK public identifiers; no service-account keys or private credentials."""
    project_id = os.getenv("FIREBASE_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT")
    api_key = os.getenv("FIREBASE_WEB_API_KEY", "").strip()
    auth_domain = os.getenv("FIREBASE_AUTH_DOMAIN", "").strip()
    app_id = os.getenv("FIREBASE_WEB_APP_ID", "").strip()
    if not (project_id and api_key and auth_domain and app_id):
        return jsonify({"configured": False, "firebase": None, "local_password_enabled": member_auth.local_password_enabled()})
    return jsonify({"configured": True, "local_password_enabled": False, "firebase": {
        "apiKey": api_key, "authDomain": auth_domain,
        "projectId": project_id, "appId": app_id,
    }})


@app.post("/api/member/auth/firebase-login")
def member_firebase_login():
    data = request.get_json(silent=True) or {}
    id_token = str(data.get("id_token", "")).strip()
    if not id_token:
        return jsonify({"error": "missing id_token"}), 400
    try:
        member = member_auth.login_firebase_token(id_token)
    except DuplicateRecordError:
        return jsonify({"error": "此 Email 已屬於另一個會員帳號，請聯繫管理員；不會自動合併。"}), 409
    except PermissionError:
        return jsonify({"error": "請驗證 Email，並確認帳號可用。"}), 403
    except ValueError:
        return jsonify({"error": "登入憑證無效，請重新登入。"}), 401
    except RuntimeError:
        return jsonify({"error": "登入服務暫時無法使用。"}), 503
    session.clear()
    session["member_uid"] = member["uid"]
    return jsonify({"member": _public_member(member)})


@app.post("/api/member/auth/logout")
@member_required
def member_logout():
    member = current_member()
    session.clear()
    return jsonify({"ok": True, "member": member})


@app.get("/api/member/me")
def member_me():
    member = current_member()
    if not member:
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"member": member})


@app.put("/api/member/profile")
@member_required
def member_profile_update():
    member = current_member()
    data = request.get_json(silent=True) or {}
    if member.get("auth_provider") == "firebase" and str(data.get("email", member["email"])).strip().lower() != member["email"]:
        return jsonify({"error": "Firebase 帳號電子郵件必須透過身分驗證服務變更。"}), 400
    fields = {
        "display_name": str(data.get("display_name", member["display_name"])).strip() or member["display_name"],
        "email": str(data.get("email", member["email"])).strip().lower() or member["email"],
        "account_status": member["account_status"],
        "updated_at": utc_now_str(),
    }
    try:
        updated = repository.update_member(member["uid"], fields)
    except DuplicateRecordError:
        return jsonify({"error": "此 Email 已被使用"}), 409
    return jsonify({"member": _public_member(updated or member)})


@app.get("/api/member/watchlist")
@member_required
def member_watchlist():
    member = current_member()
    return jsonify({"items": repository.list_watchlist(member["uid"])})


@app.post("/api/member/watchlist")
@member_required
def member_watchlist_add():
    member = current_member()
    data = request.get_json(silent=True) or {}
    ticker = str(data.get("ticker", "")).strip()
    if not re.fullmatch(r"\d{4,6}",ticker):
        return jsonify({"error":"公司代號不正確"}),400
    # Preserve the established registry and expand to the official listed/OTC roster.
    name = None
    directory_failed = False
    try:
        name = next((str(item.get("name") or ticker) for item in _as_list(FinTrustClient().companies(),"companies") if str(item.get("ticker"))==ticker),None)
    except FinTrustClientError:
        directory_failed = True
    if not name:
        from company_directory import _get_directory
        for market in ("listed","otc"):
            try:
                rows,_ = _get_directory(market)
                name = next((r["name"] for r in rows if r["ticker"]==ticker),None)
                if name:
                    break
            except (OSError,ValueError):
                directory_failed = True
    if not name:
        return jsonify({"error":"公司名錄暫時無法確認" if directory_failed else "查無此上市櫃公司"}),503 if directory_failed else 400
    now = utc_now_str()
    item = repository.upsert_watchlist_item(member["uid"], {
        "ticker": ticker,
        "company_name": name,
        "alert_enabled": bool_int(data.get("alert_enabled"), 1),
        "created_at": now,
        "updated_at": now,
    })
    return jsonify({"item": item}), 201


@app.patch("/api/member/watchlist/<ticker>")
@member_required
def member_watchlist_update(ticker: str):
    member = current_member()
    data = request.get_json(silent=True) or {}
    item = repository.update_watchlist_item(member["uid"], ticker, {
        "alert_enabled": bool_int(data.get("alert_enabled"), 1),
        "updated_at": utc_now_str(),
    })
    if not item:
        return jsonify({"error": "not found"}), 404
    return jsonify({"item": item})


@app.delete("/api/member/watchlist/<ticker>")
@member_required
def member_watchlist_delete(ticker: str):
    member = current_member()
    old = repository.delete_watchlist_item(member["uid"], ticker)
    if not old:
        return jsonify({"error": "not found"}), 404
    return jsonify({"ok": True})


@app.get("/api/member/notification-preferences")
@member_required
def member_notification_preferences():
    member = current_member()
    return jsonify({"preferences": repository.get_notification_preferences(member["uid"])})


@app.put("/api/member/notification-preferences")
@member_required
def member_notification_preferences_update():
    member = current_member()
    data = request.get_json(silent=True) or {}
    preferences = repository.save_notification_preferences(member["uid"], {
        "email_enabled": bool_int(data.get("email_enabled"), 1),
        "digest_frequency": data.get("digest_frequency", "daily"),
        "important_alerts": bool_int(data.get("important_alerts"), 1),
        "material_event_alerts": bool_int(data.get("material_event_alerts"), 1),
        "conference_alerts": bool_int(data.get("conference_alerts"), 1),
        "narrative_shift_alerts": bool_int(data.get("narrative_shift_alerts"), 1),
        "updated_at": utc_now_str(),
    })
    return jsonify({"preferences": preferences})


@app.get("/api/member/notifications")
@member_required
def member_notifications():
    member = current_member()
    return jsonify({"items": repository.list_notification_history(member["uid"], limit=100)})


@app.get("/api/member/companies/<ticker>/evidence")
@member_required
def member_company_evidence(ticker: str):
    try:
        card = FinTrustClient().official_evidence_card(ticker, extract_documents=False)
        return jsonify({"success": True, "data": card})
    except FinTrustClientError as exc:
        return jsonify({"success": False, "error": str(exc), "detail": exc.detail}), exc.status_code or 502


def _as_list(payload: Any, *keys: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _official_link(record: dict[str, Any]) -> str | None:
    return record.get("document_url") or record.get("detail_url") or record.get("source_url")


def _record_topics(record: dict[str, Any]) -> list[Any]:
    output: list[Any] = []
    for key in ("extracted_topics", "topics", "related_metrics"):
        value = record.get(key) or []
        if isinstance(value, list):
            output.extend(item for item in value if item)
    seen = set()
    deduped = []
    for item in output:
        identity = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, dict) else str(item)
        if identity in seen:
            continue
        seen.add(identity)
        deduped.append(item)
    return deduped


def _is_product_official_record(record: dict[str, Any]) -> bool:
    status = str(record.get("status") or "").strip().lower()
    return status == "available"


def _record_date(record: dict[str, Any], record_type: str) -> str:
    if record_type == "investor_conference":
        return str(record.get("conference_date") or record.get("event_date") or "")
    return str(record.get("event_date") or record.get("conference_date") or "")


def _compact_digest(digest: Any) -> dict[str, Any] | None:
    """Browser-sized view of a MOPS conference digest; values are copied, never recomputed."""
    if not isinstance(digest, dict):
        return None
    source = digest.get("source") if isinstance(digest.get("source"), dict) else {}
    coverage = digest.get("coverage") if isinstance(digest.get("coverage"), dict) else {}
    sections = [section for section in digest.get("sections") or [] if isinstance(section, dict)]
    return {
        "source_identity": digest.get("source_identity"),
        "document_title": digest.get("document_title"),
        "period": digest.get("period"),
        "document_type": digest.get("document_type"),
        "language": digest.get("language"),
        "conference_date": digest.get("conference_date"),
        "filename": source.get("filename"),
        "overview": [item.get("text") for item in digest.get("overview") or [] if isinstance(item, dict) and item.get("text")],
        "sections": [
            {"section_type": section.get("section_type"), "title_zh": section.get("title_zh"),
             "title_en": section.get("title_en"), "bullet_count": len(section.get("bullets") or [])}
            for section in sections
        ],
        "key_quantitative_count": len(digest.get("key_quantitative_disclosures") or []),
        "coverage": {key: coverage.get(key) for key in (
            "coverage_status", "coverage_ratio", "content_page_count", "covered_content_pages",
            "uncovered_content_pages", "coverage_warnings")},
        "provenance": {"listing_url": source.get("listing_url"), "filename": source.get("filename"),
                       "sha256": source.get("sha256"), "identity": source.get("identity")},
        "summary_mode": digest.get("summary_mode"),
        "digest_version": digest.get("digest_version"),
        "limitations": digest.get("limitations") or [],
    }


def _official_record(record: dict[str, Any], record_type: str) -> dict[str, Any]:
    official_url = _official_link(record)
    topics = _record_topics(record)
    evidence_text = record.get("document_text_preview") or record.get("raw_text") or record.get("summary") or ""
    representative = record.get("representative_evidence_sentences") or record.get("representative_sentences") or record.get("supporting_sentences") or []
    output = {
        "type": record_type,
        "event_id": record.get("event_id"),
        "ticker": record.get("ticker"),
        "company_name": record.get("company_name"),
        "date": _record_date(record, record_type),
        "event_time": record.get("event_time"),
        "title": record.get("title"),
        "category": record.get("category"),
        "source_name": record.get("source_name"),
        "source_url": record.get("source_url"),
        "detail_url": record.get("detail_url"),
        "document_url": record.get("document_url"),
        "document_type": record.get("document_type"),
        "official_url": official_url,
        "document_extract_status": record.get("document_extract_status"),
        "retrieved_at": record.get("retrieved_at"),
        "preview": evidence_text,
        "topics": topics,
        "related_metrics": record.get("related_metrics") or [],
        "relevant_sentence_count": record.get("relevant_sentence_count") or len(representative),
        "representative_evidence_sentences": representative,
        "has_full_text": bool(record.get("document_full_text") or record.get("raw_text") or record.get("document_text_preview")),
        "status": record.get("status"),
        # Contract 1.2.0 (absent on older payloads, so it may be None). The record's own
        # identity and any MOPS digest identity stay separate.
        "source_identity": record.get("source_identity"),
    }
    if record_type == "investor_conference":
        output["summary_status"] = record.get("summary_status")
        output["document_digest"] = _compact_digest(record.get("document_digest"))
    return output


def _optional_fintrust_call(call) -> tuple[Any | None, dict[str, Any] | None]:
    try:
        return call(), None
    except FinTrustClientError as exc:
        return None, {"message": str(exc), "status_code": exc.status_code, "detail": exc.detail}


@app.get("/api/official-evidence/browser")
def official_evidence_browser():
    ticker = str(request.args.get("ticker") or "2454").strip()
    record_type = str(request.args.get("type") or "all").strip()
    source = str(request.args.get("source") or "").strip().casefold()
    topic = str(request.args.get("topic") or "").strip().casefold()
    start_date = str(request.args.get("start_date") or "").strip()
    end_date = str(request.args.get("end_date") or "").strip()
    sort_order = str(request.args.get("sort") or "newest").strip()
    text_available = str(request.args.get("text_available") or "").strip().lower()
    page = max(int(request.args.get("page", 1) or 1), 1)
    limit = min(max(int(request.args.get("limit", 20) or 20), 1), 50)
    client = FinTrustClient()
    # Canonical source: the official evidence card. The legacy company / conference /
    # material-event list calls run only when the card itself is unavailable.
    official_card, card_error = _optional_fintrust_call(lambda: client.official_evidence_card(ticker))
    card_lists_ok = isinstance(official_card, dict) and all(
        isinstance(official_card.get(key), list) for key in ("investor_conferences", "material_events"))
    if card_lists_ok:
        evidence_source = "official_evidence_card"
        raw_conferences, raw_events = official_card["investor_conferences"], official_card["material_events"]
        company = {"ticker": ticker, "name": official_card.get("company_name"), "subindustry": official_card.get("subindustry")}
        if not company["name"] or not company["subindustry"]:
            companies_payload, _companies_error = _optional_fintrust_call(client.companies)
            listed = next((item for item in _as_list(companies_payload, "companies") if str(item.get("ticker")) == ticker), {})
            company["name"] = company["name"] or listed.get("name") or listed.get("company_name") or ticker
            company["subindustry"] = company["subindustry"] or listed.get("subindustry")
    else:
        evidence_source = "legacy_lists"
        if card_error is None:
            card_error = {"message": "official evidence card payload is incomplete", "status_code": None, "detail": None}
        try:
            companies_payload = client.companies()
            company_rows = _as_list(companies_payload, "companies")
            company = next((item for item in company_rows if str(item.get("ticker")) == ticker), {"ticker": ticker, "name": ticker})
            raw_conferences = _as_list(client.conferences(ticker), "conferences", "items")
            raw_events = _as_list(client.material_events(ticker), "material_events", "items")
        except FinTrustClientError as exc:
            return jsonify({"success": False, "error": str(exc), "detail": exc.detail}), exc.status_code or 502
    conferences = [_official_record(item, "investor_conference") for item in raw_conferences
                   if isinstance(item, dict) and _is_product_official_record(item)]
    material_events = [_official_record(item, "material_event") for item in raw_events
                       if isinstance(item, dict) and _is_product_official_record(item)]

    text_intelligence, text_error = _optional_fintrust_call(lambda: client.latest_text_intelligence(ticker))
    narrative_shift = None
    if isinstance(text_intelligence, dict):
        narrative_shift = text_intelligence.get("narrative_shift")
    if not narrative_shift and isinstance(official_card, dict):
        narrative_shift = official_card.get("narrative_shift")

    records = [*conferences, *material_events]
    if record_type in {"investor_conference", "material_event"}:
        records = [item for item in records if item["type"] == record_type]
    if source:
        records = [item for item in records if source in str(item.get("source_name") or "").casefold()]
    if topic:
        records = [item for item in records if any(topic in str(value).casefold() for value in item.get("topics") or [])]
    if start_date:
        records = [item for item in records if str(item.get("date") or "") >= start_date]
    if end_date:
        records = [item for item in records if str(item.get("date") or "") <= end_date]
    if text_available in {"true", "1", "yes"}:
        records = [item for item in records if item.get("has_full_text")]
    records.sort(key=lambda item: (str(item.get("date") or ""), str(item.get("retrieved_at") or "")), reverse=sort_order != "oldest")
    offset = (page - 1) * limit
    visible = records[offset: offset + limit]
    all_dates = [str(item.get("date") or "") for item in [*conferences, *material_events] if item.get("date")]
    sync_times = [str(item.get("retrieved_at") or "") for item in [*conferences, *material_events] if item.get("retrieved_at")]
    return jsonify({
        "success": True,
        "summary": {
            "ticker": ticker,
            "company_name": company.get("name") or company.get("company_name") or ticker,
            "official_sources": sorted({str(item.get("source_name")) for item in [*conferences, *material_events] if item.get("source_name")}),
            "latest_official_event_date": max(all_dates) if all_dates else None,
            "system_last_synchronized_at": max(sync_times) if sync_times else None,
            "investor_conference_count": len(conferences),
            "material_event_count": len(material_events),
            "subindustry": company.get("subindustry"),
        },
        "text_intelligence": text_intelligence,
        "text_intelligence_error": text_error,
        "narrative_shift": narrative_shift,
        "official_card_error": card_error,
        "evidence_source": evidence_source,
        "conference_document_digest": official_card.get("conference_document_digest") if card_lists_ok else None,
        "conference_summary_state": official_card.get("conference_summary_state") if card_lists_ok else None,
        "source_status": official_card.get("source_status") if card_lists_ok else None,
        "records": visible,
        "pagination": {"page": page, "limit": limit, "total": len(records), "has_more": offset + limit < len(records)},
        "filters": {"type": record_type, "source": source, "topic": topic, "start_date": start_date, "end_date": end_date, "sort": sort_order, "text_available": text_available},
    })


@app.get("/api/member/analysis-history")
@member_required
def member_analysis_history():
    member = current_member()
    return jsonify({"items":repository.list_member_analyses(member["uid"],limit=50)})


@app.post("/api/member/analysis-history")
@member_required
def save_member_analysis():
    member=current_member()
    body=request.get_json(silent=True) or {}
    job_id=str(body.get("job_id") or "")
    if not re.fullmatch(r"[0-9a-f]{48}",job_id):
        return jsonify({"error":"分析紀錄不存在"}),400
    try:
        job=FinTrustClient().request("GET","/api/v1/financial/live-query/jobs/"+job_id)
    except FinTrustClientError as exc:
        return jsonify({"error":"分析紀錄已過期或暫時無法取得"}),exc.status_code or 503
    if job.get("state")!="complete":
        return jsonify({"error":"分析尚未完成"}),409
    f=job.get("financial") or {}
    # Save only the server-derived summary, not submitted news text or arbitrary client payloads.
    record={"id":job_id,"ticker":job["ticker"],"company_name":(job.get("company") or {}).get("name",job["ticker"]),
        "period":job["period"],"report_type":job.get("report_type"),"basis":f.get("period_basis"),"risk_models":[{k:r.get(k) for k in ("report_type","prediction","model","source","observed_feature_count","feature_count")} for r in job.get("risk_models",[]) if r.get("status")=="ok"],"m_score":(f.get("beneish") or {}).get("M_Score"),
        "f_score":(f.get("dechow") or {}).get("F_Score"),"saved_at":utc_now_str()}
    return jsonify({"item":repository.save_member_analysis(member["uid"],record)}),201


@app.delete("/api/member/analysis-history/<job_id>")
@member_required
def delete_member_analysis(job_id):
    if not re.fullmatch(r"[0-9a-f]{48}",job_id):
        return jsonify({"error":"分析紀錄不存在"}),404
    if not repository.delete_member_analysis(current_member()["uid"],job_id):
        return jsonify({"error":"分析紀錄不存在"}),404
    return jsonify({"success":True})


def _load_research_json(name: str) -> dict[str, Any] | None:
    configured = os.getenv("RESEARCH_ARTIFACT_DIR", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured) / name)
    candidates.extend((BASE_DIR / "fintrust_backend" / "data").glob(f"**/{name}"))
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size < 2_000_000:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return None


@app.get("/api/admin/text-intelligence-lab/summary")
@login_required
def admin_text_intelligence_lab_summary():
    experiment = _load_research_json("experiment_summary.json") or {}
    manifest = _load_research_json("experiment_manifest.json") or experiment.get("manifest") or {}
    dataset = _load_research_json("dataset_manifest.json") or experiment.get("dataset") or {}
    metrics = experiment.get("model_comparison") or experiment.get("model_selection") or experiment.get("metrics") or []
    return jsonify({
        "success": True,
        "artifact_status": "available" if experiment or manifest or dataset else "metadata_pending",
        "dataset": dataset,
        "experiment": manifest,
        "model_comparison": metrics,
        "weak_supervision_notice": "WEAK SUPERVISION - NOT FORMAL HUMAN-GT PERFORMANCE; Human GT remains pending.",
        "human_gt_status": experiment.get("human_gt_status") or "pending",
        "drift_lab": experiment.get("drift_lab") or experiment.get("drift_metrics") or {},
        "analysis": {
            "ablation_results": experiment.get("ablation_results") or [],
            "error_analysis": experiment.get("error_analysis") or {},
            "active_learning_candidates": experiment.get("active_learning_candidates") or [],
            "keyword_free_relevant_candidates": experiment.get("keyword_free_relevant_candidates") or [],
        },
        "persistence_design": {
            "metadata": "Persist dataset/experiment summaries in Firestore documents keyed by dataset_version and experiment_id.",
            "large_artifacts": "Keep larger CSV/JSON/model outputs in Cloud Storage only after explicit upload approval.",
            "training_safety": "No model training runs synchronously inside Flask/FastAPI browser requests.",
        },
    })


def _notification_evidence(ticker: str) -> dict[str, Any]:
    try:
        card = FinTrustClient().official_evidence_card(ticker, extract_documents=False)
        snapshot = card.get("financial_snapshot") if isinstance(card, dict) else None
        notification_items: list[dict[str, Any]] = []
        if isinstance(card, dict):
            severity = card.get("overall_severity") or (snapshot or {}).get("overall_severity")
            run_id = card.get("run_id") or (snapshot or {}).get("run_id")
            if str(severity or "").lower() in {"high", "critical"}:
                notification_items.append({
                    "notification_type": "important_alert",
                    "evidence_identity": str(run_id or severity),
                    "run_id": run_id,
                    "overall_severity": severity,
                    "fintrust_url": f"/result.html?ticker={ticker}",
                })
            for event in card.get("material_events") or []:
                identity = str(event.get("event_id") or event.get("detail_url") or event.get("source_url") or event.get("title") or "")
                if identity:
                    notification_items.append({
                        **event,
                        "notification_type": "material_event",
                        "evidence_identity": identity,
                        "official_url": event.get("detail_url") or event.get("source_url"),
                        "fintrust_url": f"/official.html?ticker={ticker}",
                    })
            for event in card.get("investor_conferences") or []:
                identity = str(event.get("event_id") or event.get("document_url") or event.get("source_url") or event.get("title") or "")
                if identity:
                    notification_items.append({
                        **event,
                        "notification_type": "investor_conference",
                        "evidence_identity": identity,
                        "official_url": event.get("document_url") or event.get("source_url"),
                        "fintrust_url": f"/official.html?ticker={ticker}",
                    })
            narrative = card.get("narrative_shift")
            if isinstance(narrative, dict):
                metrics = narrative.get("metrics") or {}
                identity = str(narrative.get("comparison_id") or f"{narrative.get('baseline_period')}->{narrative.get('current_period')}" or run_id or "")
                if identity:
                    notification_items.append({
                        "notification_type": "narrative_shift",
                        "evidence_identity": identity,
                        "baseline_period": narrative.get("baseline_period"),
                        "current_period": narrative.get("current_period"),
                        "metric_summary": f"JSD={metrics.get('topic_distribution_jsd')}; cosine={metrics.get('semantic_embedding_cosine_similarity') or metrics.get('tfidf_cosine_similarity')}",
                        "changed_topics": narrative.get("topic_distribution_changes"),
                        "changed_terms": narrative.get("emerging_terms"),
                        "fintrust_url": f"/admin-financial-evidence.html?ticker={ticker}",
                    })
        return {
            "ticker": ticker,
            "company_name": card.get("company_name") if isinstance(card, dict) else ticker,
            "overall_severity": card.get("overall_severity") or (snapshot or {}).get("overall_severity") if isinstance(card, dict) else None,
            "evidence_readiness": card.get("evidence_readiness") if isinstance(card, dict) else None,
            "conference_count": len(card.get("investor_conferences") or []) if isinstance(card, dict) else 0,
            "material_event_count": len(card.get("material_events") or []) if isinstance(card, dict) else 0,
            "narrative_shift": card.get("narrative_shift") if isinstance(card, dict) else None,
            "run_id": card.get("run_id") or (snapshot or {}).get("run_id") if isinstance(card, dict) else None,
            "notification_items": notification_items,
        }
    except FinTrustClientError:
        return {"ticker": ticker, "overall_severity": "unknown", "evidence_identity": "fintrust_unreachable"}


@app.post("/api/system/notifications/process")
@notification_job_required
def process_notifications():
    data = request.get_json(silent=True) or {}
    digest_frequency = data.get("digest_frequency")
    if digest_frequency not in {None, "daily", "weekly"}:
        return jsonify({"error": "digest_frequency must be daily, weekly, or omitted"}), 400
    email_provider = create_email_provider()
    service = NotificationService(repository, evidence_provider=_notification_evidence, email_provider=email_provider)
    results = service.process_all_members(digest_frequency=digest_frequency)
    return jsonify({
        "processed": len(results),
        "sent": sum(1 for item in results if item.get("status") == "sent"),
        "suppressed_duplicate": sum(1 for item in results if item.get("status") == "suppressed_duplicate"),
        "email_provider": email_provider.health(),
        "items": results,
    })


@app.get("/api/admin/system/status")
@login_required
def admin_system_status():
    fintrust_health = None
    fintrust_error = None
    try:
        fintrust_health = FinTrustClient().health()
    except FinTrustClientError as exc:
        fintrust_error = {"message": str(exc), "status_code": exc.status_code}
    return jsonify({
        "app_env": APP_ENV,
        "flask_datastore_backend": repository.backend_name,
        "member_auth_mode": "local_password" if member_auth.local_password_enabled() else "managed_firebase_token",
        "notification_provider": create_email_provider().health(),
        "notification_job_token_configured": bool(os.getenv("NOTIFICATION_JOB_TOKEN", "").strip()),
        "data_shift_parquet_configured": bool(os.getenv("DATA_SHIFT_PARQUET", "").strip()),
        "fintrust_api_configured": bool(os.getenv("FINTRUST_API_BASE_URL", "").strip()),
        "fintrust_health": fintrust_health,
        "fintrust_error": fintrust_error,
    })


@app.get("/api/admin/financial/companies")
@login_required
def admin_financial_companies():
    try:
        return jsonify({"success": True, "data": FinTrustClient().companies()})
    except FinTrustClientError as exc:
        return jsonify({"success": False, "error": str(exc), "detail": exc.detail}), exc.status_code or 502


@app.get("/api/admin/financial/companies/<ticker>/overview")
@login_required
def admin_financial_overview(ticker: str):
    client = FinTrustClient()
    payload: dict[str, Any] = {"ticker": ticker, "errors": []}
    calls = {
        "snapshot": lambda: client.latest_analysis(ticker),
        "metrics": lambda: client.metrics(ticker, latest_only=False, limit=500),
        "runs": lambda: client.analysis_runs(ticker),
        "conferences": lambda: client.conferences(ticker),
        "material_events": lambda: client.material_events(ticker),
        "official_card": lambda: client.official_evidence_card(ticker),
        "facts": lambda: client.facts(ticker, limit=1000),
        "rule_results": lambda: client.rule_results(ticker, limit=500),
        "text_intelligence": lambda: client.latest_text_intelligence(ticker),
    }
    for key, call in calls.items():
        try:
            payload[key] = call()
        except FinTrustClientError as exc:
            payload[key] = None
            payload["errors"].append({"layer": key, "message": str(exc), "status_code": exc.status_code})
    return jsonify({"success": not bool(payload["errors"]), "data": payload}), 207 if payload["errors"] else 200


@app.get("/api/keywords")
@login_required
def list_keywords():
    return jsonify(repository.list_keywords())


@app.post("/api/keywords")
@login_required
def create_keyword():
    data = request.get_json(silent=True) or {}
    phrase = str(data.get("phrase", "")).strip()
    if not phrase:
        return jsonify({"error": "請輸入關鍵字"}), 400

    admin_id = int(session["admin_id"])
    timestamp = now_str()
    payload = {
        "phrase": phrase,
        "category": data.get("category", "其他"),
        "risk": data.get("risk", "中"),
        "source": data.get("source", "管理者新增"),
        "reason": data.get("reason", ""),
        "status": data.get("status", "active"),
        "approved_by": admin_id,
        "approved_at": timestamp,
        "updated_by": admin_id,
        "updated_at": timestamp,
    }
    try:
        created = repository.create_keyword(payload)
    except DuplicateRecordError:
        return jsonify({"error": "此關鍵字已存在"}), 409

    audit("新增", "關鍵字", f"新增「{phrase}」", after=created)
    return jsonify(created), 201


@app.put("/api/keywords/<int:kid>")
@login_required
def update_keyword(kid: int):
    data = request.get_json(silent=True) or {}
    old = repository.get_keyword(kid)
    if not old:
        return jsonify({"error": "not found"}), 404

    fields = {
        "phrase": data.get("phrase", old["phrase"]),
        "category": data.get("category", old["category"]),
        "risk": data.get("risk", old["risk"]),
        "source": data.get("source", old["source"]),
        "reason": data.get("reason", old.get("reason", "")),
        "status": data.get("status", old["status"]),
        "updated_by": int(session["admin_id"]),
        "updated_at": now_str(),
    }
    try:
        updated = repository.update_keyword(kid, fields)
    except DuplicateRecordError:
        return jsonify({"error": "此關鍵字已存在"}), 409
    if not updated:
        return jsonify({"error": "not found"}), 404

    audit("修改", "關鍵字", f"修改「{fields['phrase']}」", before=old, after=updated)
    return jsonify(updated)


@app.delete("/api/keywords/<int:kid>")
@login_required
def delete_keyword(kid: int):
    old = repository.delete_keyword(kid)
    if not old:
        return jsonify({"error": "not found"}), 404
    audit("刪除", "關鍵字", f"刪除「{old['phrase']}」", before=old)
    return jsonify({"ok": True})


@app.get("/api/risk-features")
@login_required
def list_risk_features():
    return jsonify(repository.list_risk_features())


@app.post("/api/risk-features")
@login_required
def create_risk_feature():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    definition = str(data.get("definition", "")).strip()
    if not name or not definition:
        return jsonify({"error": "請輸入特徵名稱與判斷定義"}), 400

    payload = {
        "name": name,
        "dimension": data.get("dimension", "行動誘導"),
        "weight": int(data.get("weight", 1)),
        "keywords": data.get("keywords", []),
        "definition": definition,
        "explain": data.get("explain", ""),
        "status": data.get("status", "active"),
        "updated_by": int(session["admin_id"]),
        "updated_at": now_str(),
    }
    try:
        created = repository.create_risk_feature(payload)
    except DuplicateRecordError:
        return jsonify({"error": "此風險特徵已存在"}), 409

    audit("新增", "風險特徵", f"新增「{name}」", after=created)
    return jsonify(created), 201


@app.put("/api/risk-features/<int:fid>")
@login_required
def update_risk_feature(fid: int):
    data = request.get_json(silent=True) or {}
    old = repository.get_risk_feature(fid)
    if not old:
        return jsonify({"error": "not found"}), 404

    fields = {
        "name": data.get("name", old["name"]),
        "dimension": data.get("dimension", old["dimension"]),
        "weight": int(data.get("weight", old["weight"])),
        "keywords": data.get("keywords", old.get("keywords", [])),
        "definition": data.get("definition", old["definition"]),
        "explain": data.get("explain", old.get("explain", "")),
        "status": data.get("status", old["status"]),
        "updated_by": int(session["admin_id"]),
        "updated_at": now_str(),
    }
    try:
        updated = repository.update_risk_feature(fid, fields)
    except DuplicateRecordError:
        return jsonify({"error": "此風險特徵已存在"}), 409
    if not updated:
        return jsonify({"error": "not found"}), 404

    audit("修改", "風險特徵", f"修改「{fields['name']}」", before=old, after=updated)
    return jsonify(updated)


@app.delete("/api/risk-features/<int:fid>")
@login_required
def delete_risk_feature(fid: int):
    old = repository.delete_risk_feature(fid)
    if not old:
        return jsonify({"error": "not found"}), 404
    audit("刪除", "風險特徵", f"刪除「{old['name']}」", before=old)
    return jsonify({"ok": True})


@app.get("/api/admins")
@system_admin_required
def list_admins():
    return jsonify([_public_admin(admin) for admin in repository.list_admins()])


@app.post("/api/admins")
@system_admin_required
def create_admin():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    display_name = str(data.get("display_name", "")).strip()
    password = str(data.get("password", ""))
    role = str(data.get("role", "內容審核員")).strip()

    if not username or not display_name or not password:
        return jsonify({"error": "請輸入帳號、顯示名稱與密碼"}), 400
    if len(username) < 4:
        return jsonify({"error": "管理員帳號至少需要 4 個字元"}), 400
    if len(password) < 8:
        return jsonify({"error": "密碼至少需要 8 個字元"}), 400
    if role not in {"系統管理員", "內容審核員"}:
        return jsonify({"error": "無效的管理員角色"}), 400

    internal_payload = {
        "username": username,
        "password_hash": generate_password_hash(password),
        "display_name": display_name,
        "role": role,
        "is_active": 1,
        "created_at": now_str(),
    }
    try:
        created = repository.create_admin(internal_payload)
    except DuplicateRecordError:
        return jsonify({"error": "此管理員帳號已存在"}), 409

    public = _public_admin(created)
    audit("新增", "管理員", f"新增管理員「{display_name}」", after=public)
    return jsonify(public), 201


@app.put("/api/admins/<int:admin_id>")
@system_admin_required
def update_admin(admin_id: int):
    data = request.get_json(silent=True) or {}
    old = repository.get_admin(admin_id)
    if not old:
        return jsonify({"error": "找不到管理員"}), 404

    display_name = str(data.get("display_name", old["display_name"])).strip()
    role = str(data.get("role", old["role"])).strip()
    is_active = int(data.get("is_active", old["is_active"]))
    if role not in {"系統管理員", "內容審核員"}:
        return jsonify({"error": "無效的管理員角色"}), 400
    if is_active not in {0, 1}:
        return jsonify({"error": "無效的帳號狀態"}), 400
    if admin_id == session.get("admin_id") and is_active == 0:
        return jsonify({"error": "不能停用目前正在登入的自己"}), 400
    if old["role"] == "系統管理員" and (role != "系統管理員" or is_active == 0):
        if repository.count_active_system_admins() <= 1:
            return jsonify({"error": "系統至少必須保留一位啟用中的系統管理員"}), 400

    before = _public_admin(old)
    updated = repository.update_admin(admin_id, {
        "display_name": display_name,
        "role": role,
        "is_active": is_active,
    })
    if not updated:
        return jsonify({"error": "找不到管理員"}), 404

    after = _public_admin(updated)
    audit("修改", "管理員", f"修改管理員「{display_name}」", before=before, after=after)
    return jsonify(after)


@app.post("/api/admins/<int:admin_id>/reset-password")
@system_admin_required
def reset_admin_password(admin_id: int):
    data = request.get_json(silent=True) or {}
    new_password = str(data.get("password", ""))
    if len(new_password) < 8:
        return jsonify({"error": "新密碼至少需要 8 個字元"}), 400

    target = repository.get_admin(admin_id)
    if not target:
        return jsonify({"error": "找不到管理員"}), 404
    repository.set_admin_password(admin_id, generate_password_hash(new_password))
    audit("重設密碼", "管理員", f"重設管理員「{target['display_name']}」的密碼", after={"admin_id": admin_id})
    return jsonify({"ok": True})


@app.get("/api/audit-logs")
@login_required
def list_audit_logs():
    output = []
    for row in repository.list_audit_logs(limit=500):
        item = dict(row)
        item["adminId"] = item.pop("admin_id_text", None) or "system"
        item["adminName"] = item.pop("admin_name", None) or "系統"
        item["time"] = item.pop("created_at")
        output.append(item)
    return jsonify(output)


@app.delete("/api/audit-logs")
@login_required
def clear_audit_logs():
    repository.clear_audit_logs()
    audit("刪除", "操作紀錄", "清除操作紀錄")
    return jsonify({"ok": True})


@app.post("/api/news/intelligence")
def news_intelligence_api():
    """Classify investment-persuasion and rumor cues; truth needs separate evidence."""
    from news_intelligence import analyze_news
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "Provide a JSON object with a text field."}), 422
    try:
        text = payload.get("text", "")
        result = analyze_news(text)
        from cofacts_screening import screen
        try:
            result["cofacts_screening"] = screen(text)
        except (OSError, ValueError):
            app.logger.exception("Cofacts model unavailable")
            result["cofacts_screening"] = {"status": "unavailable"}
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 422


@app.post("/api/analyze")
def analyze_text():
    data = request.get_json(silent=True) or {}
    text_input = str(data.get("text", "")).strip()

    if not text_input:
        return jsonify({"error": "請提供要分析的文字"}), 400

    matched_keywords: list[dict[str, Any]] = []
    matched_features: list[dict[str, Any]] = []
    raw_score = 0

    for row in repository.list_keywords(active_only=True):
        phrase = row.get("phrase")
        if phrase and phrase in text_input:
            matched_keywords.append({
                "id": row["id"],
                "phrase": phrase,
                "category": row["category"],
                "risk": row["risk"],
                "source": row["source"],
                "reason": row.get("reason"),
            })

    feature_rows = repository.list_risk_features(active_only=True)
    max_score = sum(max(0, int(row.get("weight") or 0)) for row in feature_rows)

    for row in feature_rows:
        feature_keywords = list(row.get("keywords") or [])
        hits = [keyword for keyword in feature_keywords if keyword and keyword in text_input]
        if hits:
            weight = max(0, int(row.get("weight") or 0))
            raw_score += weight
            matched_features.append({
                "id": row["id"],
                "name": row["name"],
                "dimension": row["dimension"],
                "weight": weight,
                "matched_keywords": hits,
                "definition": row["definition"],
                "explain": row.get("explain"),
            })

    risk_score = min(100, round((raw_score / max_score) * 100)) if max_score > 0 else 0

    if risk_score >= 60:
        risk_level = "高風險"
    elif risk_score >= 30:
        risk_level = "中風險"
    else:
        risk_level = "低風險"

    record_id = repository.create_analysis_record({
        "query_text": text_input,
        "risk_score": risk_score,
        "raw_score": raw_score,
        "max_score": max_score,
        "risk_level": risk_level,
        "matched_keywords": matched_keywords,
        "matched_features": matched_features,
        "created_at": now_str(),
    })

    return jsonify({
        "record_id": record_id,
        "text": text_input,
        "score": risk_score,
        "raw_score": raw_score,
        "max_score": max_score,
        "risk_level": risk_level,
        "matched_keywords": matched_keywords,
        "matched_features": matched_features,
        "summary": {
            "keyword_count": len(matched_keywords),
            "feature_count": len(matched_features),
            "active_feature_count": len(feature_rows),
        },
        "normalization": {
            "formula": "100 * raw_score / max_score",
            "note": "max_score 由所有 active risk features 的權重動態加總，不寫死固定值。",
        },
        "threshold": {
            "low": "< 30",
            "medium": "30-59",
            "high": ">= 60",
            "status": "prototype",
        },
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=True)
