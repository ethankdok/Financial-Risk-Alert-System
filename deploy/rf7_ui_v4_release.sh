#!/usr/bin/env bash
# Two-service Cloud Run release. No production traffic changes during stage.
set -Eeuo pipefail
PROJECT="${PROJECT:-fintrust-alert-ccu}"
REGION="${REGION:-asia-east1}"
WEB="${WEB_SERVICE:-financial-risk-web}"
API="${API_SERVICE:-fintrust-api}"
EXPECTED_WEB="https://financial-risk-web-v53gsmuxdq-de.a.run.app"
STATE="${FINTRUST_RELEASE_STATE:-$HOME/.fintrust-rf7-ui-v4-release-state}"
MODE="${1:-preflight}"
die(){ echo "STOP: $*" >&2; exit 1; }
gc(){ gcloud "$@" --project="$PROJECT" --quiet; }
service_url(){ gc run services describe "$1" --region="$REGION" --format='value(status.url)'; }
serving(){ gc run services describe "$1" --region="$REGION" --format=json | python3 -c 'import sys,json; a=[x for x in json.load(sys.stdin)["status"]["traffic"] if x.get("percent",0)>0]; assert len(a)==1 and a[0]["percent"]==100 and a[0].get("revisionName"), "Expected one serving revision"; print(a[0]["revisionName"])'; }
tag_info(){ gc run services describe "$1" --region="$REGION" --format=json | python3 -c 'import sys,json; a=[x for x in json.load(sys.stdin)["status"]["traffic"] if x.get("tag")==sys.argv[1]]; assert len(a)==1 and a[0].get("url") and a[0].get("revisionName"), "Missing candidate tag"; print(a[0]["revisionName"]); print(a[0]["url"])' "$2"; }
image_base(){ gc run revisions describe "$1" --region="$REGION" --format='value(spec.containers[0].image)' | python3 -c 'import sys; s=sys.stdin.read().strip().split("@")[0]; assert "/" in s; print(s.rsplit(":",1)[0] if ":" in s.rsplit("/",1)[-1] else s)'; }
traffic(){ gc run services update-traffic "$1" --region="$REGION" --to-revisions="$2=100" >/dev/null; }
health(){ curl -fsS --max-time 45 "$1/health" | python3 -c 'import json,sys; x=json.load(sys.stdin); assert x.get("status")=="ok",x; print("PASS health")'; }
check_web_store(){ curl -fsS --max-time 45 "$1/health" | python3 -c 'import json,sys; x=json.load(sys.stdin); assert x.get("status")=="ok" and x.get("datastore_backend")=="firestore", "Flask is not using production Firestore"; print("PASS Firestore")'; }
assert_env(){
  gc run revisions describe "$1" --region="$REGION" --format=json | python3 -c 'import sys,json; d=json.load(sys.stdin); env={e["name"]:e.get("value") for e in d["spec"]["containers"][0].get("env",[])}; pairs=[x.split("=",1) for x in sys.argv[1:]]; bad=[k for k,v in pairs if env.get(k)!=v]; assert not bad, "Serving revision environment differs: "+", ".join(bad)' "${@:2}"
}
assert_template_compatible(){
  # gcloud run deploy inherits the latest service template, not necessarily the serving revision.
  # Compare environment references and critical runtime settings without printing their values.
  python3 - "$PROJECT" "$REGION" "$1" "$2" "${3:-}" <<'PY'
import json, subprocess, sys
project, region, service, revision, ignored_env = sys.argv[1:]
def get(kind, name):
    return json.loads(subprocess.check_output(["gcloud","run",kind,"describe",name,"--project="+project,"--region="+region,"--format=json"]))
current = get("services", service)["spec"]["template"]["spec"]
serving = get("revisions", revision)["spec"]
def environment(spec):
    return {e["name"]: e for e in spec["containers"][0].get("env",[]) if e["name"] != ignored_env}
a, b = environment(current), environment(serving)
bad = [k for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)]
if bad:
    raise SystemExit("STOP: latest template and serving revision differ in environment keys: "+", ".join(bad))
for k in ("serviceAccountName","containerConcurrency","timeoutSeconds","volumes"):
    if current.get(k) != serving.get(k):
        raise SystemExit("STOP: latest template and serving revision differ in runtime setting: "+k)
for k in ("command","args","resources","volumeMounts","ports"):
    if current["containers"][0].get(k) != serving["containers"][0].get(k):
        raise SystemExit("STOP: latest template and serving revision differ in container setting: "+k)
print("PASS template compatibility:", service)
PY
}
preflight(){
  command -v gcloud >/dev/null || die "Run in authenticated Google Cloud Shell"
  command -v python3 >/dev/null || die "python3 required"
  [[ "$(service_url "$WEB")" == "$EXPECTED_WEB" ]] || die "Web service URL differs from original production URL"
  API_URL="$(service_url "$API")"; [[ "$API_URL" == https://* ]] || die "Cannot resolve existing API URL"
  OLD_WEB="$(serving "$WEB")"; OLD_API="$(serving "$API")"
  assert_env "$OLD_WEB" APP_ENV=production FLASK_DATASTORE_BACKEND=firestore FINTRUST_API_BASE_URL="$API_URL"
  assert_env "$OLD_API" APP_ENV=production DATASTORE_BACKEND=firestore
  assert_template_compatible "$WEB" "$OLD_WEB" FINTRUST_API_BASE_URL
  assert_template_compatible "$API" "$OLD_API"
  check_web_store "$EXPECTED_WEB"; health "$API_URL"
  printf 'Verified existing URL and serving revisions:\n%s %s\n%s %s\n' "$WEB" "$OLD_WEB" "$API" "$OLD_API"
}
clean_checkout(){
  [[ -z "$(git status --porcelain)" ]] || die "Use a clean checkout of the release branch"
  SHA="$(git rev-parse HEAD)"
  git merge-base --is-ancestor d60fa60df0bfc37293bb87b00d100cbec52a3b6f "$SHA" || die "Missing required release fixes"
}
smoke(){
  python3 scripts/fintrust_user_first_ui_smoke.py --base "$1" --ticker 2330 --strict-full-stack
  python3 scripts/fintrust_rf7_release_smoke.py --base "$1"
  check_web_store "$1"
  python3 - "$1" <<'PY'
import json, sys
from urllib.request import Request, urlopen
body = json.dumps({"text":"保證獲利，現在馬上買進股票，加入投資群組。"}, ensure_ascii=False).encode()
with urlopen(Request(sys.argv[1]+"/api/news/intelligence", data=body, headers={"Content-Type":"application/json"}), timeout=45) as response:
    result = json.load(response)
    signal = result.get("cofacts_screening", {})
    assert signal.get("status") == "screened" and signal.get("model_version") == "cofacts-svm-v1" and signal.get("label") == "rumor_like", signal
    assert result.get("summary", {}).get("truth_verdict") == "requires_official_evidence", result
with urlopen(sys.argv[1]+"/health", timeout=30) as response:
    assert json.load(response).get("status") == "ok"
print("PASS deployed Cofacts screening and independent official truth-verdict contract")
def job_api(path, body=None):
    req = Request(sys.argv[1]+"/api/financial/live-query/jobs"+path,
                  data=None if body is None else json.dumps(body).encode(),
                  headers={"Content-Type":"application/json"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)["data"]
with urlopen(sys.argv[1]+"/api/financial/live-query/health", timeout=30) as response:
    readiness = json.load(response)["data"]
    assert readiness["cases_runtime"] and readiness["cofacts_runtime"] and readiness["dual_runtime"], readiness
print("PASS FastAPI original Cases, Cofacts and dual model artifact readiness")
for kind, method in (("annual","decision_tree_path"),("quarter","svm_grade_sensitivity")):
    with urlopen(sys.argv[1]+"/api/financial/python/v1/company/8927/2025Q4?report_type="+kind,timeout=30) as response:
        models=json.load(response)["data"]["risk_models"]
    assert len(models)==1 and models[0]["report_type"]==kind,models
    model=models[0]
    assert model["status"]=="ok" and model["prediction"] in ("Y","N"),model
    assert model["explanation"]["method"]==method,model
    assert len(model["explanation"]["effective_grades"])==model["feature_count"],model
print("PASS annual and quarterly actual saved Python pipelines")
job = job_api("", {"ticker":"2330"})
try:
    assert job["state"] == "ready" and job["required_periods"]
    current = job_api("/"+job["id"])
    assert current["period"] == job["period"]
finally:
    cancelled = job_api("/"+job["id"]+"/cancel", {})
    assert cancelled["state"] == "cancelled"
print("PASS deployed live query job create/status/cancel over Firestore")
PY
}
offline(){
  local venv
  venv="$(mktemp -d)"
  python3 -m venv "$venv"
  "$venv/bin/python" -m pip install -q -r requirements.txt -r fintrust_backend/requirements.txt
  "$venv/bin/python" -m unittest discover -s tests -p 'test_claim_verification_proxy.py'
  "$venv/bin/python" -m unittest discover -s tests -p 'test_public_company_directory.py'
  (cd fintrust_backend && "$venv/bin/python" -m unittest discover -s tests -p 'test_claim_verification.py')
  (cd fintrust_backend && "$venv/bin/python" -m unittest discover -s tests -p 'test_integrity_firestore_timestamps.py')
  (cd fintrust_backend && "$venv/bin/python" -m unittest discover -s tests -p 'test_live_query.py')
  "$venv/bin/python" -m pip install -q pytest
  (cd fintrust_backend && "$venv/bin/python" -m pytest tests/test_news_rf7_dashboard.py -q)
  command -v node >/dev/null || die "Node.js required for frontend regression"
  for f in ft-*.js; do node --check "$f"; done
  node tests/ft_frontend_route_smoke.cjs
  "$venv/bin/python" -m unittest discover -s tests -p 'test_managed_member_auth.py'
  "$venv/bin/python" -m unittest discover -s tests -p 'test_live_query_export.py'
  "$venv/bin/python" -m unittest discover -s tests -p 'test_company_evidence_archive.py'
  rm -rf "$venv"
}
stage(){
  [[ ! -e "$STATE" ]] || die "Existing v4 stage state; inspect before staging again"
  preflight; clean_checkout
  local prior="$HOME/.fintrust-rf7-ui-v2-release-state" prior3="$HOME/.fintrust-rf7-ui-v3-release-state"
  [[ -f "$prior" ]] || die "Missing v2 release state"
  local -a v2 v3 ai wi
  mapfile -t v2 < "$prior"
  [[ "${#v2[@]}" == 10 && "${v2[0]}" == ca0ef84ad7218322f67e1256575d7a8abffb25ad ]] || die "Unexpected v2 state"
  if [[ "$OLD_WEB" == "${v2[1]}" && "$OLD_API" == "${v2[2]}" ]]; then :
  elif [[ "$OLD_WEB" == "$WEB-ui-final-${v2[8]}" && "$OLD_API" == "${v2[3]}" ]]; then :
  elif [[ -f "$prior3" ]]; then
    mapfile -t v3 < "$prior3"
    [[ "${#v3[@]}" == 10 && "$OLD_WEB" == "$WEB-ui-final-${v3[8]}" && "$OLD_API" == "${v3[3]}" && "${v3[3]}" == "${v2[3]}" ]] || die "Unexpected v3 serving revisions"
  else
    die "Unexpected serving revisions; no traffic changed"
  fi
  [[ "$API_URL" == "${v2[9]}" ]] || die "API URL changed"
  health "${v2[4]}"
  local stamp web_image api_image web_tag api_tag web_base api_base p hash dest
  stamp="$(date -u +%y%m%d%H%M%S)"
  web_base="$(gc run revisions describe "${v2[5]}" --region="$REGION" --format='value(status.imageDigest)')"
  api_base="$(gc run revisions describe "${v2[3]}" --region="$REGION" --format='value(status.imageDigest)')"
  [[ "$web_base" == sha256:* ]] && web_base="$(image_base "${v2[5]}")@$web_base"
  [[ "$api_base" == sha256:* ]] && api_base="$(image_base "${v2[3]}")@$api_base"
  [[ "$web_base" =~ ^[a-zA-Z0-9._/-]+@sha256:[a-f0-9]{64}$ && "$api_base" =~ ^[a-zA-Z0-9._/-]+@sha256:[a-f0-9]{64}$ ]] || die "Cannot pin v2 images"
  web_image="$(image_base "${v2[5]}"):ui-$stamp"; web_tag="ui-web-$stamp"
  api_image="$(image_base "${v2[3]}"):ui-$stamp"; api_tag="ui-api-$stamp"
  assert_env "${v2[3]}" FINTRUST_RF7_MODEL_PATH=gs://fintrust-alert-ccu-rf7-749770266135/models/9dfe281de23578e9cffb63cc0613daddb13b7313381957be9336131af278faf7.joblib FINTRUST_RF7_SNAPSHOT_PATH=gs://fintrust-alert-ccu-rf7-749770266135/snapshots/current.json
  assert_env "$OLD_API" FINTRUST_RF7_MODEL_PATH=gs://fintrust-alert-ccu-rf7-749770266135/models/9dfe281de23578e9cffb63cc0613daddb13b7313381957be9336131af278faf7.joblib FINTRUST_RF7_SNAPSHOT_PATH=gs://fintrust-alert-ccu-rf7-749770266135/snapshots/current.json
  CTX="$(mktemp -d)"
  local -a web=(financial-risk-forecast.html ft-risk-forecast.js ft-news-rf7.js ft-member-risk.js ft-company-search.js ft-news-rf7.css)
  local -a api=(fintrust_backend/app/services/news_rf7_case.py)
  git archive HEAD -- "${web[@]}" "${api[@]}" deploy/cloudbuild-flask.yaml deploy/cloudbuild-fastapi.yaml | tar -x -C "$CTX"
  {
    printf 'FROM %s\nWORKDIR /app\n' "$web_base"
    for p in "${web[@]}"; do
      hash="$(git show "${v2[0]}:$p" | sha256sum | cut -d' ' -f1)"
      printf "RUN printf '%%s  %%s\\\\n' '%s' '%s' | sha256sum -c -\n" "$hash" "$p"
      printf 'COPY %s /app/%s\n' "$p" "$p"
    done
  } > "$CTX/Dockerfile.flask"
  {
    printf 'FROM %s\nWORKDIR /app\n' "$api_base"
    for p in "${api[@]}"; do
      dest="${p#fintrust_backend/}"
      hash="$(git show "${v2[0]}:$p" | sha256sum | cut -d' ' -f1)"
      printf "RUN printf '%%s  %%s\\\\n' '%s' '%s' | sha256sum -c -\n" "$hash" "$dest"
      printf 'COPY %s /app/%s\n' "$p" "$dest"
    done
    printf 'RUN python -m py_compile app/services/news_rf7_case.py\n'
  } > "$CTX/Dockerfile.fastapi"
  for p in ft-risk-forecast.js ft-news-rf7.js ft-member-risk.js ft-company-search.js; do node --check "$p"; done
  node tests/ft_forecast_identity_smoke.cjs
  python3 -m py_compile fintrust_backend/app/services/news_rf7_case.py
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-fastapi.yaml" --substitutions="_IMAGE=$api_image"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-flask.yaml" --substitutions="_IMAGE=$web_image"
  rm -rf "$CTX"
  gc run deploy "$API" --region="$REGION" --image="$api_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$api_tag"
  mapfile -t ai < <(tag_info "$API" "$api_tag")
  [[ "${#ai[@]}" == 2 ]] || die "Missing API candidate"
  health "${ai[1]}"
  gc run deploy "$WEB" --region="$REGION" --image="$web_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$web_tag" --update-env-vars="FINTRUST_API_BASE_URL=${ai[1]}"
  mapfile -t wi < <(tag_info "$WEB" "$web_tag")
  [[ "${#wi[@]}" == 2 ]] || die "Missing web candidate"
  [[ "$(serving "$WEB")" == "$OLD_WEB" && "$(serving "$API")" == "$OLD_API" ]] || die "Serving revisions changed"
  smoke "${wi[1]}"; auth_config "${wi[1]}"
  (umask 077; printf '%s\n' "$SHA" "$OLD_WEB" "$OLD_API" "${ai[0]}" "${ai[1]}" "${wi[0]}" "${wi[1]}" "$web_image" "$stamp" "$API_URL" > "$STATE")
  printf 'STAGED; production unchanged.\nCandidate website: %s\n' "${wi[1]}"
}
auth_config(){
  curl -fsS --max-time 30 "$1/api/member/auth/web-config" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["configured"] and d["firebase"]["projectId"]==sys.argv[1] and not d["local_password_enabled"]; print("PASS managed Firebase configuration")' "$PROJECT"
}
promote(){
  [[ "${2:-}" == --browser-verified ]] || die "Manual browser verification is required before promotion"
  [[ -f "$STATE" ]] || die "No staged release state"
  # Do not source a file as executable shell code.
  mapfile -t s < "$STATE"; [[ "${#s[@]}" == 10 ]] || die "Invalid release state"
  clean_checkout; [[ "$SHA" == "${s[0]}" ]] || die "Checkout changed since staging"
  [[ "$(service_url "$WEB")" == "$EXPECTED_WEB" && "$(service_url "$API")" == "${s[9]}" ]] || die "Service URLs changed"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Production traffic changed since staging"
  smoke "${s[6]}"
  auth_config "${s[6]}"
  local final_tag="ui-final-${s[8]}"
  local promoted=0
  rollback_on_error(){
    local rc=$?
    trap - EXIT
    if (( rc != 0 && promoted == 1 )); then
      echo "Release failed: restoring previous pinned revisions" >&2
      traffic "$WEB" "${s[1]}" || echo "MANUAL web rollback required" >&2
      traffic "$API" "${s[2]}" || echo "MANUAL API rollback required" >&2
    fi
    exit "$rc"
  }
  trap rollback_on_error EXIT
  promoted=1
  traffic "$API" "${s[3]}"
  # Deploy identical web image, but restore the stable API URL for future API updates.
  gc run deploy "$WEB" --region="$REGION" --image="${s[7]}" --revision-suffix="ui-final-${s[8]}" --no-traffic --tag="$final_tag" --update-env-vars="FINTRUST_API_BASE_URL=${s[9]}"
  mapfile -t fin < <(tag_info "$WEB" "$final_tag")
  [[ "${#fin[@]}" == 2 ]] || die "Final web candidate missing"
  smoke "${fin[1]}"
  auth_config "${fin[1]}"
  traffic "$WEB" "${fin[0]}"
  [[ "$(serving "$WEB")" == "${fin[0]}" && "$(serving "$API")" == "${s[3]}" ]] || die "Traffic verification failed"
  smoke "$EXPECTED_WEB"
  auth_config "$EXPECTED_WEB"
  python3 scripts/fintrust_rf7_release_smoke.py --base https://fintrust-ccu.web.app
  auth_config https://fintrust-ccu.web.app
  promoted=0; trap - EXIT
  printf 'PROMOTED (Firebase Hosting verified): https://fintrust-ccu.web.app/ (origin %s)\nPrevious revisions retained: %s %s\n' "$EXPECTED_WEB" "${s[1]}" "${s[2]}"
  printf 'Rollback if needed: gcloud run services update-traffic %s --project=%s --region=%s --to-revisions=%s=100; repeat for %s revision %s\n' "$WEB" "$PROJECT" "$REGION" "${s[1]}" "$API" "${s[2]}"
}
case "$MODE" in
  preflight) preflight ;;
  stage) stage ;;
  promote) promote "$@" ;;
  *) die "Usage: bash deploy/rf7_ui_v4_release.sh {preflight|stage|promote --browser-verified}" ;;
esac
