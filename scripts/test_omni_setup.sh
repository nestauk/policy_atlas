#!/usr/bin/env bash
# Exercise omni_setup.sh against an AWS CLI stub for an account with nothing set up.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
setup_script="$repo_root/scripts/omni_setup.sh"
work_dir="$(mktemp -d "${TMPDIR:-/tmp}/policy-atlas-omni-setup.XXXXXX")"
trap 'rm -rf "$work_dir"' EXIT
export STUB_LOG="$work_dir/aws.log"
export AWS_PROFILE=stub-profile

aws() {
    shift 2  # --region <region>
    echo "$1 $2" >>"$STUB_LOG"
    case "$1 $2" in
        "sts get-caller-identity") echo "123456789012" ;;
        "iam list-account-aliases") echo "None" ;;
        "ecs describe-task-definition") echo "${STUB_DEPLOYED_FOR:-staging}" ;;
        "xray get-trace-segment-destination") echo "XRay" ;;
        "xray get-indexing-rules") echo "None" ;;
        "logs describe-resource-policies") echo "" ;;
        "logs describe-log-groups") printf 'aws/spans\tNone\n' ;;
        "observabilityadmin list-dataset-integrations") echo "0" ;;
        "iam get-role") echo "NoSuchEntity: arn:aws:iam::123456789012:role/x" >&2; return 254 ;;
        "logs put-resource-policy"|"xray update-trace-segment-destination"|"xray update-indexing-rule"|\
        "logs put-retention-policy"|"iam create-role"|"iam put-role-policy"|\
        "observabilityadmin create-dataset-integration") echo "{}" ;;
        *) echo "unexpected aws call: $*" >&2; return 1 ;;
    esac
}
export -f aws

writes='put-|update-|create-'

fail() { echo "ERROR: $1" >&2; cat "$STUB_LOG" >&2 || true; exit 1; }

output="$(bash "$setup_script" 2>&1)"
grep -q "Transaction Search destination: XRay" <<<"$output" || fail "the state was not printed"
! grep -Eq "$writes" "$STUB_LOG" || fail "printing the state changed something"

if bash "$setup_script" --apply >/dev/null 2>&1; then fail "--apply ran without an environment"; fi
: >"$STUB_LOG"
if bash "$setup_script" --apply staging <<<"prod" >/dev/null 2>&1; then
    fail "--apply went on after the wrong name was typed"
fi
! grep -Eq "$writes" "$STUB_LOG" || fail "a refused --apply changed something"

: >"$STUB_LOG"
if STUB_DEPLOYED_FOR=prod bash "$setup_script" --apply staging <<<"staging" >/dev/null 2>&1; then
    fail "--apply went on in an account deployed for another environment"
fi
! grep -Eq "$writes" "$STUB_LOG" || fail "an account of another environment was changed"

: >"$STUB_LOG"
output="$(bash "$setup_script" --apply staging <<<"staging" 2>&1)"
grep -q "account ending 9012, deployed for the environment 'staging'" <<<"$output" \
    || fail "the account was not named before the question"
expected="logs put-resource-policy
xray update-trace-segment-destination
xray update-indexing-rule
logs put-retention-policy
iam create-role
iam put-role-policy
observabilityadmin create-dataset-integration"
[[ "$(grep -E "$writes" "$STUB_LOG")" == "$expected" ]] || fail "--apply did not make the changes in order"
! grep -Eq '[0-9]{12}' <<<"$output" || fail "an account id was printed"

echo "test-omni-setup: PASS"
