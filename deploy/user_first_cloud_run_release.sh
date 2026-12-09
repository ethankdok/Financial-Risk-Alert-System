#!/usr/bin/env bash
# Two-service Cloud Run release. No production traffic changes during stage.
set -Eeuo pipefail
PROJECT="${PROJECT:-fintrust-alert-ccu}"
REGION="${REGION:-asia-east1}"
WEB="${WEB_SERVICE:-financial-risk-web}"
API="${API_SERVICE:-fintrust-api}"
EXPECTED_WEB="https://financial-risk-web-v53gsmuxdq-de.a.run.app"
STATE="${FINTRUST_RELEASE_STATE:-$HOME/.fintrust-user-first-release-state}"
MODE="${1:-preflight}"
# Extra flags for the API candidate (instance count, memory, environment variables), e.g. the forecast release in docs/forecast-deploy.md.
read -r -a api_flags <<< "${FINTRUST_API_DEPLOY_FLAGS:-}"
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
  command -v node >/dev/null || die "Node.js required for frontend regression"
  for f in ft-*.js; do node --check "$f"; done
  node tests/ft_frontend_route_smoke.cjs
  "$venv/bin/python" -m unittest discover -s tests -p 'test_managed_member_auth.py'
  "$venv/bin/python" -m unittest discover -s tests -p 'test_live_query_export.py'
  "$venv/bin/python" -m unittest discover -s tests -p 'test_company_evidence_archive.py'
  rm -rf "$venv"
}
build_context(){
  CTX="$(mktemp -d)"
  # Export tracked files only, and only the paths needed by the existing Dockerfiles.
  mapfile -t paths < <(git ls-tree -r --name-only HEAD | python3 -c 'import sys; fixed={"Dockerfile.flask","Dockerfile.fastapi",".dockerignore","requirements.txt","ft-mops-data.json","fintrust_backend/requirements.txt","deploy/cloudbuild-flask.yaml","deploy/cloudbuild-fastapi.yaml"}; print("\n".join(p for p in map(str.strip,sys.stdin) if p in fixed or ("/" not in p and p.endswith((".py",".html",".js",".css"))) or p.startswith(("static/","templates/","models/","cases_runtime/","dual_runtime/","fintrust_backend/app/","fintrust_backend/scripts/","fintrust_backend/research/fresh_downloader/"))))')
  git archive HEAD -- "${paths[@]}" | tar -x -C "$CTX"
  [[ -f "${FINTRUST_COFACTS_MODEL_FILE:-}" ]] || die "Set FINTRUST_COFACTS_MODEL_FILE to the supplied private cofacts_svm.json.gz before building"
  python3 - "$FINTRUST_COFACTS_MODEL_FILE" <<'PY'
import sys, hashlib
from pathlib import Path
assert hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() == "2945e6bf6e370eea524136c658ca2f3a7521b92fb86722ec29b352e1607f619c", "Wrong Cofacts artifact"
PY
  cp -- "$FINTRUST_COFACTS_MODEL_FILE" "$CTX/models/cofacts_svm.json.gz"
  [[ -f "${FINTRUST_CASES_RUNTIME_FILE:-}" ]] || die "Set FINTRUST_CASES_RUNTIME_FILE to fintrust_cases_runtime.zip"
  python3 - "$FINTRUST_CASES_RUNTIME_FILE" "$CTX/cases_runtime" <<'PY'
import hashlib, sys, zipfile
from pathlib import Path
archive, target = Path(sys.argv[1]), Path(sys.argv[2])
assert hashlib.sha256(archive.read_bytes()).hexdigest() == "67f1f3092550dba2cf11827d1fa5ab4dbe5a3944039e5db5293aa5004728ff19", "Wrong original Cases source artifact"
expected = {"pipeline.py","fetcher.py","financials.py","config/settings.json"}
with zipfile.ZipFile(archive) as z:
    assert set(z.namelist()) == expected and len(z.namelist()) == len(expected)
    for name in sorted(expected):
        dest = target/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(z.read(name))
PY
  # Validate imports and exact source files before spending Cloud Build quota.
  for module in pipeline fetcher financials; do python3 -m py_compile "$CTX/cases_runtime/$module.py"; done
  [[ -f "${FINTRUST_DUAL_RUNTIME_FILE:-}" ]] || die "Set FINTRUST_DUAL_RUNTIME_FILE to fintrust_dual_runtime.zip"
  python3 - "$FINTRUST_DUAL_RUNTIME_FILE" "$CTX/dual_runtime" <<'PY'
import hashlib,sys,zipfile
from pathlib import Path
archive,target=Path(sys.argv[1]),Path(sys.argv[2])
assert hashlib.sha256(archive.read_bytes()).hexdigest()=="40b419fa4d3d6196c91b0512d52e1cc2a5f146ca9f46213b1f308ad5c678bafd","Wrong dual model artifact"
expected={"adaptive_experiment.py","archived_raw_features.json","compare_una3_et8_mf2.py","examples/annual_request.json","examples/quarter_request.json","models/annual_original_DecisionTree.joblib","models/quarter_original_SVM.joblib","python_predict_core.py","quarter_grade.py","runtime_manifest.json","source_text/__init__.py","source_text/metrics.py","source_text/parser.py","train_python_candidates.py"}
with zipfile.ZipFile(archive) as z:
    assert set(z.namelist())==expected and len(z.namelist())==len(expected)
    for n in expected:
        p=target/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(n))
PY
}
stage(){
  [[ ! -e "$STATE" ]] || die "Existing release state: inspect before staging another release"
  preflight; clean_checkout; offline; build_context
  local stamp api_image web_image api_tag web_tag ai wi
  stamp="$(date -u +%y%m%d%H%M%S)"
  api_image="$(image_base "$OLD_API"):ui-$stamp"
  web_image="$(image_base "$OLD_WEB"):ui-$stamp"
  api_tag="ui-api-$stamp"; web_tag="ui-web-$stamp"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-fastapi.yaml" --substitutions="_IMAGE=$api_image"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-flask.yaml" --substitutions="_IMAGE=$web_image"
  rm -rf "$CTX"
  gc run deploy "$API" --region="$REGION" --image="$api_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$api_tag" "${api_flags[@]}"
  mapfile -t ai < <(tag_info "$API" "$api_tag")
  [[ "${#ai[@]}" == 2 ]] || die "API candidate not found"
  health "${ai[1]}"
  gc run deploy "$WEB" --region="$REGION" --image="$web_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$web_tag" --update-env-vars="FINTRUST_API_BASE_URL=${ai[1]}"
  mapfile -t wi < <(tag_info "$WEB" "$web_tag")
  [[ "${#wi[@]}" == 2 ]] || die "Web candidate not found"
  [[ "$(serving "$WEB")" == "$OLD_WEB" && "$(serving "$API")" == "$OLD_API" ]] || die "Serving revisions changed unexpectedly"
  (umask 077; printf '%s\n' "$SHA" "$OLD_WEB" "$OLD_API" "${ai[0]}" "${ai[1]}" "${wi[0]}" "${wi[1]}" "$web_image" "$stamp" "$API_URL" > "$STATE")
  smoke "${wi[1]}"
  printf 'STAGED; production unchanged.\nCandidate website: %s\nVerify login, Google sign-in (if enabled), company search, file parsing, claim evidence and mobile UI manually. Then run promote --browser-verified.\n' "${wi[1]}"
}
repair_backend(){
  [[ -f "$STATE" ]] || die "No staged release state"
  mapfile -t s < "$STATE"; [[ "${#s[@]}" == 10 ]] || die "Invalid release state"
  clean_checkout
  [[ "$SHA" != "${s[0]}" ]] || die "Pull backend fix before repair"
  git merge-base --is-ancestor "${s[0]}" "$SHA" || die "Staged commit not an ancestor"
  # Reuse the previously built Flask image only when no Flask runtime source changed.
  local p
  while IFS= read -r p; do
    case "$p" in
      fintrust_backend/*|deploy/user_first_cloud_run_release.sh|.github/workflows/*|docs/*) ;;
      *) die "Frontend/runtime change requires full rebuild: $p" ;;
    esac
  done < <(git diff --name-only "${s[0]}" "$SHA")
  [[ "$(service_url "$WEB")" == "$EXPECTED_WEB" && "$(service_url "$API")" == "${s[9]}" ]] || die "Service URLs changed"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Production traffic changed since staging"
  offline; build_context
  local stamp api_image api_tag web_tag ai wi
  stamp="$(date -u +%y%m%d%H%M%S)"
  api_image="$(image_base "${s[2]}"):ui-$stamp"
  api_tag="ui-api-$stamp"; web_tag="ui-web-$stamp"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-fastapi.yaml" --substitutions="_IMAGE=$api_image"
  rm -rf "$CTX"
  gc run deploy "$API" --region="$REGION" --image="$api_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$api_tag" "${api_flags[@]}"
  mapfile -t ai < <(tag_info "$API" "$api_tag")
  [[ "${#ai[@]}" == 2 ]] || die "API candidate not found"
  health "${ai[1]}"
  gc run deploy "$WEB" --region="$REGION" --image="${s[7]}" --revision-suffix="ui-$stamp" --no-traffic --tag="$web_tag" --update-env-vars="FINTRUST_API_BASE_URL=${ai[1]}"
  mapfile -t wi < <(tag_info "$WEB" "$web_tag")
  [[ "${#wi[@]}" == 2 ]] || die "Web candidate not found"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Serving revisions changed unexpectedly"
  # Keep rollback revisions and replace candidate state atomically.
  (umask 077; printf '%s\n' "$SHA" "${s[1]}" "${s[2]}" "${ai[0]}" "${ai[1]}" "${wi[0]}" "${wi[1]}" "${s[7]}" "$stamp" "${s[9]}" > "$STATE.tmp")
  mv "$STATE.tmp" "$STATE"
  smoke "${wi[1]}"
  printf 'STAGED; production unchanged.\nCandidate website: %s\nVerify browser operations before promote --browser-verified.\n' "${wi[1]}"
}
stage_web(){
  # Web-only restage. Reuses the already staged and verified API candidate, so the API is not rebuilt.
  # Needed because `stage` deploys the API with extra flags, after which the latest API template
  # intentionally differs from the serving revision and a second `stage` would stop at preflight.
  [[ -f "$STATE" ]] || die "No staged release state (restore the previous state file first)"
  mapfile -t s < "$STATE"; [[ "${#s[@]}" == 10 ]] || die "Invalid release state"
  clean_checkout
  git merge-base --is-ancestor "${s[0]}" "$SHA" || die "Staged commit not an ancestor"
  [[ -z "$(git diff --name-only "${s[0]}" "$SHA" -- fintrust_backend Dockerfile.fastapi data_shift.py deploy/cloudbuild-fastapi.yaml)" ]] || die "FastAPI source changed since staging; cannot reuse the API candidate"
  [[ "$(service_url "$WEB")" == "$EXPECTED_WEB" && "$(service_url "$API")" == "${s[9]}" ]] || die "Service URLs changed"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Production traffic changed since staging"
  assert_template_compatible "$WEB" "${s[1]}" FINTRUST_API_BASE_URL
  health "${s[4]}"
  offline; build_context
  local stamp web_image web_tag wi
  stamp="$(date -u +%y%m%d%H%M%S)"
  web_image="$(image_base "${s[1]}"):ui-$stamp"
  web_tag="ui-web-$stamp"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-flask.yaml" --substitutions="_IMAGE=$web_image"
  rm -rf "$CTX"
  gc run deploy "$WEB" --region="$REGION" --image="$web_image" --revision-suffix="ui-$stamp" --no-traffic --tag="$web_tag" --update-env-vars="FINTRUST_API_BASE_URL=${s[4]}"
  mapfile -t wi < <(tag_info "$WEB" "$web_tag")
  [[ "${#wi[@]}" == 2 ]] || die "Web candidate not found"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Serving revisions changed unexpectedly"
  # Keep the rollback revisions and the API candidate; replace only the web candidate.
  (umask 077; printf '%s\n' "$SHA" "${s[1]}" "${s[2]}" "${s[3]}" "${s[4]}" "${wi[0]}" "${wi[1]}" "$web_image" "$stamp" "${s[9]}" > "$STATE.tmp")
  mv "$STATE.tmp" "$STATE"
  smoke "${wi[1]}"
  printf 'STAGED (web only, API candidate reused); production unchanged.\nCandidate website: %s\nVerify browser operations before promote --browser-verified.\n' "${wi[1]}"
}
stage_auth(){
  [[ -f "$STATE" ]] || die "No staged release state"
  mapfile -t s < "$STATE"; [[ "${#s[@]}" == 10 ]] || die "Invalid release state"
  clean_checkout
  git merge-base --is-ancestor "${s[0]}" "$SHA" || die "Staged commit not an ancestor"
  [[ -z "$(git diff --name-only "${s[0]}" "$SHA" -- fintrust_backend Dockerfile.fastapi data_shift.py deploy/cloudbuild-fastapi.yaml)" ]] || die "FastAPI source changed; cannot reuse candidate"
  [[ "$(service_url "$WEB")" == "$EXPECTED_WEB" && "$(service_url "$API")" == "${s[9]}" ]] || die "Service URLs changed"
  # Permit a web-only update after the recorded release has already been promoted.
  # Never accept unrelated serving revisions or rebuild the API.
  local active_web active_api
  active_web="$(serving "$WEB")"; active_api="$(serving "$API")"
  if [[ "$active_web" == "$WEB-ui-final-${s[8]}" && "$active_api" == "${s[3]}" ]]; then
    s[1]="$active_web"; s[2]="$active_api"; s[4]="${s[9]}"
  fi
  [[ "$active_web" == "${s[1]}" && "$active_api" == "${s[2]}" ]] || die "Production traffic changed"
  health "${s[4]}"
  [[ -n "${FIREBASE_WEB_API_KEY:-}" && -n "${FIREBASE_WEB_APP_ID:-}" ]] || die "Set public Firebase web API key and app ID in Cloud Shell"
  offline; build_context
  local stamp web_image wi
  stamp="$(date -u +%y%m%d%H%M%S)"
  web_image="$(image_base "${s[1]}"):auth-$stamp"
  gc builds submit "$CTX" --config="$CTX/deploy/cloudbuild-flask.yaml" --substitutions="_IMAGE=$web_image"
  rm -rf "$CTX"
  gc run deploy "$WEB" --region="$REGION" --image="$web_image" --revision-suffix="auth-$stamp" --no-traffic --tag=google-login --update-env-vars="FINTRUST_API_BASE_URL=${s[4]},FIREBASE_PROJECT_ID=$PROJECT,FIREBASE_AUTH_DOMAIN=$PROJECT.firebaseapp.com,FIREBASE_WEB_API_KEY=$FIREBASE_WEB_API_KEY,FIREBASE_WEB_APP_ID=$FIREBASE_WEB_APP_ID"
  mapfile -t wi < <(tag_info "$WEB" google-login)
  [[ "${#wi[@]}" == 2 ]] || die "Auth candidate missing"
  [[ "$(serving "$WEB")" == "${s[1]}" && "$(serving "$API")" == "${s[2]}" ]] || die "Production traffic changed"
  smoke "${wi[1]}"
  auth_config "${wi[1]}"
  (umask 077; printf '%s\n' "$SHA" "${s[1]}" "${s[2]}" "${s[3]}" "${s[4]}" "${wi[0]}" "${wi[1]}" "$web_image" "$stamp" "${s[9]}" > "$STATE.tmp")
  mv "$STATE.tmp" "$STATE"
  printf 'AUTH STAGED; production unchanged.\nCandidate: %s/login.html\nAuthorize its hostname in Firebase and manually verify both sign-in methods.\n' "${wi[1]}"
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
  promoted=0; trap - EXIT
  printf 'PROMOTED: %s\nPrevious revisions retained: %s %s\n' "$EXPECTED_WEB" "${s[1]}" "${s[2]}"
  printf 'Rollback if needed: gcloud run services update-traffic %s --project=%s --region=%s --to-revisions=%s=100; repeat for %s revision %s\n' "$WEB" "$PROJECT" "$REGION" "${s[1]}" "$API" "${s[2]}"
}
case "$MODE" in
  preflight) preflight ;;
  stage) stage ;;
  repair-backend) repair_backend ;;
  stage-web) stage_web ;;
  stage-auth) stage_auth ;;
  promote) promote "$@" ;;
  *) die "Usage: bash deploy/user_first_cloud_run_release.sh {preflight|stage|stage-web|repair-backend|stage-auth|promote --browser-verified}" ;;
esac
