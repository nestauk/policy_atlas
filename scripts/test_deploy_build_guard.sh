#!/usr/bin/env bash
# Assert deploy.sh refuses production frontend builds missing required VITE vars.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
deploy_script="$repo_root/scripts/deploy.sh"

if [[ ! -f "$deploy_script" ]]; then
  echo "deploy-build-guard-test: SKIPPED — scripts/deploy.sh is not present yet; D.1 must provide its documented guard interface."
  exit 0
fi

if [[ ! -r "$deploy_script" ]]; then
  echo "ERROR: scripts/deploy.sh exists but is not readable" >&2
  exit 1
fi

for missing_var in VITE_OIDC_AUTHORITY VITE_OIDC_CLIENT_ID VITE_API_BASE_URL; do
  stderr_file="$(mktemp "${TMPDIR:-/tmp}/policy-atlas-deploy-guard.XXXXXX")"

  case "$missing_var" in
    VITE_OIDC_AUTHORITY)
      guard_env=(-u VITE_OIDC_AUTHORITY -u VITE_OIDC_CLIENT_ID -u VITE_API_BASE_URL
        VITE_OIDC_CLIENT_ID=guard-test-client VITE_API_BASE_URL=https://guard-test-api.invalid)
      ;;
    VITE_OIDC_CLIENT_ID)
      guard_env=(-u VITE_OIDC_AUTHORITY -u VITE_OIDC_CLIENT_ID -u VITE_API_BASE_URL
        VITE_OIDC_AUTHORITY=guard-test-authority VITE_API_BASE_URL=https://guard-test-api.invalid)
      ;;
    VITE_API_BASE_URL)
      guard_env=(-u VITE_OIDC_AUTHORITY -u VITE_OIDC_CLIENT_ID -u VITE_API_BASE_URL
        VITE_OIDC_AUTHORITY=guard-test-authority VITE_OIDC_CLIENT_ID=guard-test-client)
      ;;
  esac

  set +e
  env "${guard_env[@]}" PA_DEPLOY_GUARD_ONLY=1 \
    bash "$deploy_script" update 2>"$stderr_file" >/dev/null
  status=$?
  set -e

  if [[ $status -eq 0 ]]; then
    echo "ERROR: deploy guard accepted a missing ${missing_var}" >&2
    rm -f "$stderr_file"
    exit 1
  fi
  if ! grep -Fq "$missing_var" "$stderr_file"; then
    echo "ERROR: deploy guard failure for ${missing_var} did not name the missing variable" >&2
    sed 's/^/[deploy.sh] /' "$stderr_file" >&2
    rm -f "$stderr_file"
    exit 1
  fi
  rm -f "$stderr_file"
done

# CAPTCHA values are required only when the guard's scoped test override says
# CAPTCHA is enabled. The override must not change normal deploy behaviour.
for missing_var in VITE_WAF_CAPTCHA_SCRIPT_URL VITE_WAF_CAPTCHA_API_KEY; do
  stderr_file="$(mktemp "${TMPDIR:-/tmp}/policy-atlas-deploy-guard.XXXXXX")"
  case "$missing_var" in
    VITE_WAF_CAPTCHA_SCRIPT_URL)
      guard_env=(-u VITE_WAF_CAPTCHA_SCRIPT_URL -u VITE_WAF_CAPTCHA_API_KEY
        VITE_WAF_CAPTCHA_API_KEY=guard-test-key)
      ;;
    VITE_WAF_CAPTCHA_API_KEY)
      guard_env=(-u VITE_WAF_CAPTCHA_SCRIPT_URL -u VITE_WAF_CAPTCHA_API_KEY
        VITE_WAF_CAPTCHA_SCRIPT_URL=https://guard-test.invalid/)
      ;;
  esac

  set +e
  env "${guard_env[@]}" PA_DEPLOY_GUARD_ONLY=1 PA_DEPLOY_GUARD_WAF_CAPTCHA=1 \
    VITE_OIDC_AUTHORITY=guard-test-authority \
    VITE_OIDC_CLIENT_ID=guard-test-client \
    VITE_API_BASE_URL=https://guard-test-api.invalid \
    bash "$deploy_script" update 2>"$stderr_file" >/dev/null
  status=$?
  set -e

  if [[ $status -eq 0 ]] || ! grep -Fq "$missing_var" "$stderr_file"; then
    echo "ERROR: deploy guard did not refuse missing ${missing_var} with CAPTCHA on" >&2
    sed 's/^/[deploy.sh] /' "$stderr_file" >&2
    rm -f "$stderr_file"
    exit 1
  fi
  rm -f "$stderr_file"
done

env -u VITE_WAF_CAPTCHA_SCRIPT_URL -u VITE_WAF_CAPTCHA_API_KEY \
  PA_DEPLOY_GUARD_ONLY=1 PA_DEPLOY_GUARD_WAF_CAPTCHA=0 \
  VITE_OIDC_AUTHORITY=guard-test-authority \
  VITE_OIDC_CLIENT_ID=guard-test-client \
  VITE_API_BASE_URL=https://guard-test-api.invalid \
  bash "$deploy_script" update >/dev/null

aws() {
  if [[ "$1 $2" == "wafv2 list-api-keys" ]]; then
    printf '%s\n' "$STUB_KEYS_JSON"
  elif [[ "$1 $2" == "secretsmanager get-secret-value" ]]; then
    printf '%s\n' "$STUB_SECRET_JSON"
  else
    echo "unexpected aws call: $*" >&2
    return 1
  fi
}
export -f aws

# The staging key lists a second domain too: a key that includes ours is taken.
matching_keys_json='{"ApplicationIntegrationURL":"https://captcha.example.aws/","APIKeySummaries":[{"TokenDomains":["other.example"],"APIKey":"other-key"},{"TokenDomains":["api.v3.policyatlas.uk","v3.policyatlas.uk"],"APIKey":"staging-key"}]}'
matching_output="$(env -u AWS_REGION -u AWS_DEFAULT_REGION \
  STUB_KEYS_JSON="$matching_keys_json" PA_DEPLOY_WAF_KEYS_ONLY=1 \
  bash "$deploy_script" update)"
if [[ "$matching_output" != *"https://captcha.example.aws/"* || \
      "$matching_output" != *"staging-key"* || \
      "$matching_output" == *"other-key"* ]]; then
  echo "ERROR: WAF API-key lookup did not return only the matching key" >&2
  exit 1
fi

no_match_keys_json='{"ApplicationIntegrationURL":"https://captcha.example.aws/","APIKeySummaries":[{"TokenDomains":["policyatlas.uk"],"APIKey":"prod-key"}]}'
stderr_file="$(mktemp "${TMPDIR:-/tmp}/policy-atlas-deploy-guard.XXXXXX")"
set +e
env -u AWS_REGION -u AWS_DEFAULT_REGION \
  STUB_KEYS_JSON="$no_match_keys_json" PA_DEPLOY_WAF_KEYS_ONLY=1 \
  bash "$deploy_script" update >/dev/null 2>"$stderr_file"
status=$?
set -e
if [[ $status -eq 0 ]] || ! grep -Fq \
  "create-api-key --scope REGIONAL --token-domains v3.policyatlas.uk" "$stderr_file"; then
  echo "ERROR: WAF API-key lookup did not give the staging create command" >&2
  sed 's/^/[deploy.sh] /' "$stderr_file" >&2
  rm -f "$stderr_file"
  exit 1
fi
rm -f "$stderr_file"

# CAPTCHA off: values inherited from the caller's shell must not reach the build.
off_output="$(env -u AWS_REGION -u AWS_DEFAULT_REGION \
  VITE_WAF_CAPTCHA_SCRIPT_URL=https://stale.invalid/ VITE_WAF_CAPTCHA_API_KEY=stale-key \
  PA_DEPLOY_WAF_KEYS_ONLY=1 PA_DEPLOY_GUARD_WAF_CAPTCHA=0 \
  bash "$deploy_script" update)"
if [[ "$off_output" != *"VITE_WAF_CAPTCHA_SCRIPT_URL="$'\n'* || "$off_output" == *"stale"* ]]; then
  echo "ERROR: CAPTCHA off did not unset inherited CAPTCHA values" >&2
  printf '%s\n' "$off_output" >&2
  exit 1
fi

# PostHog on: the build gets the configured host and the token from the app secret.
posthog_on_output="$(env -u AWS_REGION -u AWS_DEFAULT_REGION \
  STUB_SECRET_JSON='{"POSTHOG_PROJECT_TOKEN":"phc_guard_test"}' \
  PA_DEPLOY_POSTHOG_ONLY=1 PA_DEPLOY_GUARD_POSTHOG_HOST=https://eu.i.posthog.com \
  bash "$deploy_script" update)"
if [[ "$posthog_on_output" != *"VITE_POSTHOG_HOST=https://eu.i.posthog.com"$'\n'* || \
      "$posthog_on_output" != *"VITE_POSTHOG_PROJECT_TOKEN=phc_guard_test"* ]]; then
  echo "ERROR: PostHog on did not give the build the host and the token" >&2
  printf '%s\n' "$posthog_on_output" >&2
  exit 1
fi

# PostHog on, but the secret has no token: the deploy stops and names the field.
stderr_file="$(mktemp "${TMPDIR:-/tmp}/policy-atlas-deploy-guard.XXXXXX")"
set +e
env -u AWS_REGION -u AWS_DEFAULT_REGION \
  STUB_SECRET_JSON='{"OPENAI_API_KEY":"x"}' \
  PA_DEPLOY_POSTHOG_ONLY=1 PA_DEPLOY_GUARD_POSTHOG_HOST=https://eu.i.posthog.com \
  bash "$deploy_script" update >/dev/null 2>"$stderr_file"
status=$?
set -e
if [[ $status -eq 0 ]] || ! grep -Fq "needs the field POSTHOG_PROJECT_TOKEN" "$stderr_file"; then
  echo "ERROR: a missing PostHog token did not stop the deploy" >&2
  sed 's/^/[deploy.sh] /' "$stderr_file" >&2
  rm -f "$stderr_file"
  exit 1
fi
rm -f "$stderr_file"

# PostHog off: values inherited from the caller's shell must not reach the build.
posthog_off_output="$(env -u AWS_REGION -u AWS_DEFAULT_REGION \
  VITE_POSTHOG_HOST=https://stale.invalid VITE_POSTHOG_PROJECT_TOKEN=stale-token \
  PA_DEPLOY_POSTHOG_ONLY=1 PA_DEPLOY_GUARD_POSTHOG_HOST=- \
  bash "$deploy_script" update)"
if [[ "$posthog_off_output" != *"VITE_POSTHOG_HOST="$'\n'* || "$posthog_off_output" == *"stale"* ]]; then
  echo "ERROR: PostHog off did not unset inherited PostHog values" >&2
  printf '%s\n' "$posthog_off_output" >&2
  exit 1
fi

echo "deploy-build-guard-test: PASS"
# The ops checks below use the stub on PATH; the exported function would shadow it.
unset -f aws

work_dir="$(mktemp -d "${TMPDIR:-/tmp}/policy-atlas-deploy-order.XXXXXX")"
trap 'rm -rf "$work_dir"' EXIT
stub_dir="$work_dir/bin"
mkdir -p "$stub_dir"

cat >"$stub_dir/aws" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

if [[ "$1 $2" == "wafv2 list-api-keys" ]]; then
  printf '%s\n' '{"ApplicationIntegrationURL":"https://captcha.example.aws/","APIKeySummaries":[{"TokenDomains":["v3.policyatlas.uk"],"APIKey":"staging-key"}]}'
  exit 0
fi

if [[ "$1" == "ssm" && "$2" == "get-parameter" ]]; then
  name=""
  query=""
  for ((index = 1; index <= $#; index++)); do
    if [[ "${!index}" == "--name" ]]; then
      next=$((index + 1)); name="${!next}"
    elif [[ "${!index}" == "--query" ]]; then
      next=$((index + 1)); query="${!next}"
    fi
  done
  if [[ "$query" == "Parameter" ]]; then
    printf '%s\n' '{"Type":"StringList","Value":"203.0.113.0/24"}'
    exit 0
  fi
  case "$name" in
    */allowed_cidrs) printf '%s\n' '203.0.113.0/24' ;;
    */ops_db_secret_arn) printf '%s\n' 'arn:aws:secretsmanager:region:account:secret:ops_db' ;;
    */ops_target_group_arn) printf '%s\n' 'target-group-arn' ;;
    */https_listener_arn) printf '%s\n' 'listener-arn' ;;
    */cluster_arn) printf '%s\n' 'cluster-arn' ;;
    */private_subnet_ids) printf '%s\n' 'subnet-a,subnet-b' ;;
    */migration_sg_id) printf '%s\n' 'security-group-id' ;;
    */migrate_task_def_arn) printf '%s\n' 'migration-task-definition' ;;
    */frontend_bucket_name) printf '%s\n' 'frontend-bucket' ;;
    */fonts_bucket_name) printf '%s\n' 'fonts-bucket' ;;
    */distribution_id) printf '%s\n' 'distribution-id' ;;
    */issuer) printf '%s\n' 'https://issuer.invalid' ;;
    */client_id) printf '%s\n' 'client-id' ;;
    *) printf '%s\n' 'value' ;;
  esac
  exit 0
fi

# Calls that change something are logged, so the tests can read the order.
case "$1 $2" in
  "application-autoscaling register-scalable-target")
    echo "range $*" >>"$PA_STUB_CALLS"
    exit 0
    ;;
  "ecs list-service-deployments") printf '%s\n' SUCCESSFUL; exit 0 ;;
  "secretsmanager describe-secret") exit 0 ;;
  "secretsmanager get-secret-value")
    printf '%s\n' '{"username":"pa_ops","password":"test","db_connection_string":"postgresql://pa_ops:test@db/test","POSTHOG_PROJECT_TOKEN":"phc_guard_test"}'
    exit 0
    ;;
  "ecs describe-services")
    if [[ "$*" == *"services[0].status"* ]]; then printf '%s\n' ACTIVE; else printf '1\t1\n'; fi
    exit 0
    ;;
  "ecs list-tasks") printf '%s\n' None; exit 0 ;;
  "ecs run-task")
    # The path check's answer comes from the migrations; the stub gives the
    # exit code the test asks for (PA_STUB_PATH_EXIT).
    if [[ "$*" == *"compatible_with_previous"* ]]; then
      printf '%s\n' path-check-task
    else
      echo "one-off $*" >>"$PA_STUB_CALLS"
      printf '%s\n' migration-task
    fi
    exit 0
    ;;
  "ecs describe-tasks")
    if [[ "$*" == *"lastStatus"* ]]; then
      printf '%s\n' STOPPED
    elif [[ "$*" == *"path-check-task"* && "$*" == *"exitCode"* ]]; then
      printf '%s\n' "$PA_STUB_PATH_EXIT"
    else
      printf '%s\n' 0
    fi
    exit 0
    ;;
  "ecs update-service"|"ecs wait"|"cloudfront wait") exit 0 ;;
  "s3 sync")
    if [[ "$*" == *"frontend/public/fonts/"* ]]; then
      echo "fonts sync" >>"$PA_STUB_CALLS"
      mkdir -p frontend/public/fonts
      touch frontend/public/fonts/guard-font.woff2
    fi
    exit 0
    ;;
  "s3 ls") printf '%s\n' 'font.woff2'; exit 0 ;;
  "cloudfront create-invalidation") printf '%s\n' invalidation-id; exit 0 ;;
  "elbv2 describe-rules")
    printf '%s\n' '{"Rules":[{"Priority":"1","Conditions":[{"Field":"host-header","HostHeaderConfig":{"Values":["ops.v3.policyatlas.uk"]}},{"Field":"source-ip","SourceIpConfig":{"Values":["203.0.113.0/24"]}}]},{"Priority":"2","Conditions":[{"Field":"host-header","HostHeaderConfig":{"Values":["metabase.v3.policyatlas.uk"]}},{"Field":"source-ip","SourceIpConfig":{"Values":["203.0.113.0/24"]}}]}]}'
    exit 0
    ;;
esac
echo "unexpected aws command: $*" >&2
exit 1
EOF
chmod +x "$stub_dir/aws"

cat >"$stub_dir/npx" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$stub_dir/npx"

cat >"$stub_dir/pnpm" <<'EOF'
#!/usr/bin/env bash
if [[ "$1" == "build:ops" ]]; then
  echo "build ops" >>"$PA_STUB_CALLS"
  mkdir -p ../backend/ops-ui
  touch ../backend/ops-ui/index.html
fi
exit 0
EOF
chmod +x "$stub_dir/pnpm"

cat >"$stub_dir/curl" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$stub_dir/curl"

# run_order NAME PATH_EXIT: one stubbed update deploy whose path check exits
# PATH_EXIT; leaves the step markers in $work_dir/NAME.out and the logged
# calls in $work_dir/NAME.calls.
run_order() {
  PATH="$stub_dir:$PATH" PA_DEPLOY_ORDER_ONLY=1 PA_STUB_CALLS="$work_dir/$1.calls" \
    PA_STUB_PATH_EXIT="$2" RELEASE=7 \
    bash "$deploy_script" update >"$work_dir/$1.out"
}

steps() {
  grep -E '^(check ops allowlist|build ops pages|cdk deploy|cdk deploy migrate stack|wait for one worker release|stop runs|stop services|stop api|stop ops|publish frontend|migrate|take over|check ops secret|check ops service|restore ranges|wait for services|clear no claims|check ops login|start ops)$' "$1" || true
}

expect_order() {
  local name="$1" expected="$2" actual
  actual="$(steps "$work_dir/$name.out")"
  if [[ "$actual" != "$expected" ]]; then
    echo "ERROR: the ${name} deploy's sequence differs from its required order" >&2
    printf '%s\n' "$actual" >&2
    exit 1
  fi
}

# Every new migration says compatible_with_previous = True: rolling.
run_order rolling 0

# The ops pages are built from the same public folder as the app, so the fonts
# must be there before that build.
if [[ "$(head -n 1 "$work_dir/rolling.calls")" != "fonts sync" ]] || ! grep -qx "build ops" "$work_dir/rolling.calls"; then
  echo "ERROR: the ops pages were built before the fonts were fetched" >&2
  cat "$work_dir/rolling.calls" >&2
  exit 1
fi

expect_order rolling $'check ops allowlist\nbuild ops pages\ncdk deploy migrate stack\nwait for one worker release\nmigrate\ncdk deploy\ncheck ops secret\ncheck ops service\nrestore ranges\nwait for services\npublish frontend\ncheck ops login\nstart ops'
if grep -q -e 'deploy_stop' -e 'deploy_resume' "$work_dir/rolling.calls"; then
  echo "ERROR: a rolling deploy stopped runs" >&2
  exit 1
fi

# A new migration says no, or says nothing: full stop.
run_order full_stop 10
expect_order full_stop $'check ops allowlist\nbuild ops pages\ncdk deploy migrate stack\nstop runs\nstop services\nstop ops\npublish frontend\nmigrate\ncdk deploy\ncheck ops secret\ncheck ops service\nrestore ranges\nwait for services\nclear no claims\ncheck ops login\nstart ops'
# The runs are told to stop with the configured drain time (staging: 300 s),
# and claiming is switched back on at the end.
if ! grep -q 'policy_atlas.ops.deploy_stop","--wait","300"' "$work_dir/full_stop.calls" || \
   ! grep -q 'policy_atlas.ops.deploy_resume"' "$work_dir/full_stop.calls"; then
  echo "ERROR: the full stop did not stop the runs and then resume claiming" >&2
  cat "$work_dir/full_stop.calls" >&2
  exit 1
fi
# Both ranges go to 0, then back to the config's ranges once the new services
# are deployed (staging's worker mode service: the API 1 to 2, the workers 1 to 3).
ranges="$(grep '^range ' "$work_dir/full_stop.calls" \
  | sed -E 's/.*service\/[^ ]*\/([a-z0-9-]+) --min-capacity ([0-9]+) --max-capacity ([0-9]+).*/\1 \2 \3/')"
expected_ranges=$'policy-atlas-v3-api-service 0 0\npolicy-atlas-v3-worker-service 0 0\npolicy-atlas-v3-api-service 1 2\npolicy-atlas-v3-worker-service 1 3'
if [[ "$ranges" != "$expected_ranges" ]]; then
  echo "ERROR: the full stop did not restore the ranges after the services started" >&2
  printf '%s\n' "$ranges" >&2
  exit 1
fi

# The database has no deploy_state table: the first deploy. The committed
# config (worker mode service, resume and rollback on) is refused before
# anything stops.
if run_order first_refused 20 2>"$work_dir/first_refused.err" || \
   ! grep -q "the first deploy needs worker_mode in_process" "$work_dir/first_refused.err" || \
   grep -qx "stop api" "$work_dir/first_refused.out"; then
  echo "ERROR: the first deploy ran without the safe settings" >&2
  exit 1
fi

# With the safe settings, in a copy of the repository whose pa_config.json
# holds them: frontend first, then the migration and the take-over, then the
# services.
safe_root="$work_dir/safe-root"
mkdir -p "$safe_root/infra"
for entry in "$repo_root"/* "$repo_root"/.git; do
  [[ "$(basename "$entry")" == "infra" ]] || ln -s "$entry" "$safe_root/$(basename "$entry")"
done
for entry in "$repo_root"/infra/* "$repo_root"/infra/.venv; do
  [[ -e "$entry" ]] && ln -s "$entry" "$safe_root/infra/$(basename "$entry")"
done
rm "$safe_root/infra/pa_config.json"
python3 - "$repo_root/infra/pa_config.json" "$safe_root/infra/pa_config.json" <<'PY'
import json, sys
environments = json.load(open(sys.argv[1]))
environments["staging"]["policy_atlas_config"].update(
    worker_mode="in_process", run_resume=False, events_notify=False, auto_rollback=False,
)
json.dump(environments, open(sys.argv[2], "w"))
PY
rm "$safe_root/scripts"
mkdir -p "$safe_root/scripts"
for entry in "$repo_root"/scripts/*; do ln -s "$entry" "$safe_root/scripts/$(basename "$entry")"; done
rm "$safe_root/scripts/deploy.sh"
cp "$deploy_script" "$safe_root/scripts/deploy.sh"
deploy_script="$safe_root/scripts/deploy.sh" run_order first 20
expect_order first $'check ops allowlist\nbuild ops pages\ncdk deploy migrate stack\nstop api\nstop ops\npublish frontend\nmigrate\ntake over\ncdk deploy\ncheck ops secret\ncheck ops service\nrestore ranges\nwait for services\ncheck ops login\nstart ops'
if ! grep -q 'policy_atlas.ops.takeover' "$work_dir/first.calls"; then
  echo "ERROR: the first deploy did not run the take-over" >&2
  exit 1
fi

# "resume" runs only the full stop's last step: one deploy_resume task, nothing else.
PATH="$stub_dir:$PATH" PA_DEPLOY_ORDER_ONLY=1 PA_STUB_CALLS="$work_dir/resume.calls" \
  bash "$deploy_script" resume >"$work_dir/resume.out"
if [[ "$(steps "$work_dir/resume.out")" != "clear no claims" ]] || \
   [[ "$(wc -l <"$work_dir/resume.calls" | tr -d ' ')" != "1" ]] || \
   ! grep -q 'policy_atlas.ops.deploy_resume"' "$work_dir/resume.calls"; then
  echo "ERROR: deploy.sh resume did more or less than the resume task" >&2
  cat "$work_dir/resume.calls" >&2
  exit 1
fi

# A path check that fails stops the deploy before anything changes.
set +e
run_order broken 1 2>"$work_dir/broken.err"
status=$?
set -e
changed="$(steps "$work_dir/broken.out" | grep -v -E '^(check ops allowlist|build ops pages|cdk deploy migrate stack)$' || true)"
if [[ $status -eq 0 ]] || ! grep -q "deploy path check task failed" "$work_dir/broken.err" || [[ -n "$changed" ]]; then
  echo "ERROR: a failed path check did not stop the deploy before any change" >&2
  exit 1
fi

# A deploy without a release number is refused.
set +e
env -u RELEASE PATH="$stub_dir:$PATH" PA_STUB_CALLS="$work_dir/norelease.calls" \
  bash "$deploy_script" update >/dev/null 2>"$work_dir/norelease.err"
status=$?
set -e
if [[ $status -eq 0 ]] || ! grep -q "set RELEASE" "$work_dir/norelease.err"; then
  echo "ERROR: a deploy without RELEASE was not refused" >&2
  exit 1
fi

echo "deploy-order-test: PASS"

# The path check itself, against a throwaway migration folder and database
# (SQLite here; a deploy runs it against Postgres in the new image).
check_dir="$work_dir/path-check"
mkdir -p "$check_dir/migrations/versions"
printf '[alembic]\nscript_location = %%(here)s/migrations\n' >"$check_dir/settings.ini"
write_revision() {  # write_revision ID DOWN_REVISION STATEMENT
  printf 'revision = "%s"\ndown_revision = %s\n%s\n' "$1" "$2" "$3" \
    >"$check_dir/migrations/versions/$1.py"
}
run_check() {  # run_check SQL... ; sets check_status to the path check's exit code
  rm -f "$check_dir/db.sqlite"
  uv run --quiet --project "$repo_root/backend" python -c '
import sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
for statement in sys.argv[2:]:
    connection.execute(statement)
connection.commit()
' "$check_dir/db.sqlite" "$@"
  set +e
  DATABASE_URL="sqlite:///$check_dir/db.sqlite" ALEMBIC_CONFIG="$check_dir/settings.ini" \
    uv run --quiet --project "$repo_root/backend" python "$repo_root/scripts/deploy_path_check.py" >/dev/null
  check_status=$?
  set -e
}
at_aaa=("CREATE TABLE alembic_version (version_num TEXT)" "INSERT INTO alembic_version VALUES ('aaa')")
with_state=("CREATE TABLE deploy_state (id INTEGER, no_claims BOOLEAN)" "INSERT INTO deploy_state VALUES (1, 0)")

write_revision aaa None ""
write_revision bbb '"aaa"' "compatible_with_previous = True"
run_check "${at_aaa[@]}" "${with_state[@]}"
[[ $check_status -eq 0 ]] || { echo "ERROR: path check: a compatible migration did not give rolling" >&2; exit 1; }

write_revision ccc '"bbb"' ""
run_check "${at_aaa[@]}" "${with_state[@]}"
[[ $check_status -eq 10 ]] || { echo "ERROR: path check: a migration with no statement did not give full stop" >&2; exit 1; }

write_revision ccc '"bbb"' "compatible_with_previous = False"
run_check "${at_aaa[@]}" "${with_state[@]}"
[[ $check_status -eq 10 ]] || { echo "ERROR: path check: a migration that says no did not give full stop" >&2; exit 1; }

# The migrations already run are not asked again.
run_check "CREATE TABLE alembic_version (version_num TEXT)" "INSERT INTO alembic_version VALUES ('ccc')" "${with_state[@]}"
[[ $check_status -eq 0 ]] || { echo "ERROR: path check: no new migration did not give rolling" >&2; exit 1; }

# A full stop that failed left "no claims" set: the re-run finishes the full stop,
# whose last steps clear it, even with no migration left to run.
run_check "CREATE TABLE alembic_version (version_num TEXT)" "INSERT INTO alembic_version VALUES ('ccc')" \
  "CREATE TABLE deploy_state (id INTEGER, no_claims BOOLEAN)" "INSERT INTO deploy_state VALUES (1, 1)"
[[ $check_status -eq 10 ]] || { echo "ERROR: path check: no claims still set did not give full stop" >&2; exit 1; }

run_check "${at_aaa[@]}"
[[ $check_status -eq 20 ]] || { echo "ERROR: path check: no deploy_state table did not give the first deploy" >&2; exit 1; }

# The table without its row: the take-over has not finished, so the first deploy runs again.
run_check "CREATE TABLE alembic_version (version_num TEXT)" "INSERT INTO alembic_version VALUES ('ccc')" \
  "CREATE TABLE deploy_state (id INTEGER, no_claims BOOLEAN)"
[[ $check_status -eq 20 ]] || { echo "ERROR: path check: a deploy_state table with no row did not give the first deploy" >&2; exit 1; }

echo "deploy-path-check-test: PASS"
