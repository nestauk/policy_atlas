#!/usr/bin/env bash
# CloudWatch Omni: the set-up done once for each AWS account (in plain words below).
#
#   AWS_PROFILE=<profile> scripts/omni_setup.sh                    print the state, change nothing
#   AWS_PROFILE=<profile> scripts/omni_setup.sh --apply <staging|prod>
#
# What it looks at, in the account and Region (AWS_REGION, default eu-west-2) of AWS_PROFILE:
#   1. The CloudWatch Logs resource policy that lets X-Ray write spans to the log group aws/spans.
#   2. Transaction Search: where X-Ray keeps spans ("CloudWatchLogs" means the log group aws/spans).
#   3. The share of spans indexed as trace summaries for the trace list (1%, free).
#   4. How long aws/spans keeps spans (30 days).
#   5. The Dataset integration, which forwards logs and spans into the Omni space's dataset,
#      and the role CloudWatch Logs uses for it.
# --apply does what is missing, in that order, and skips what is already there. It asks
# the person to type the environment's name first, and refuses on any other answer.
# Steps follow https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Enable-TransactionSearch.html
# and https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/omni-send-telemetry.html
# Before --apply asks, it names the account (its alias, or the last four digits of its id)
# and the environment its API service was deployed for, and refuses when that is not the
# environment given. The full account id is never printed: AWS error text is masked.

set -euo pipefail

INDEX_PERCENT=1
SPANS_RETENTION_DAYS=30
SPANS_POLICY_NAME="OmniTransactionSearchXRayAccess"
DATASET_ROLE_NAME="CloudWatchOmniDatasetIntegrationRole"

usage() {
    echo "Usage: AWS_PROFILE=<profile> $0 [--apply <staging|prod>]" >&2
    exit 2
}

apply=0
env_name=""
case "${1:-}" in
    "") ;;
    --apply)
        [[ "${2:-}" == "staging" || "${2:-}" == "prod" ]] || usage
        apply=1
        env_name="$2"
        ;;
    *) usage ;;
esac
[[ $# -le 2 ]] || usage
if [[ -z "${AWS_PROFILE:-}" ]]; then
    echo "FAIL: set AWS_PROFILE to the account's profile." >&2
    exit 2
fi
region="${AWS_REGION:-eu-west-2}"
err_file="$(mktemp "${TMPDIR:-/tmp}/omni-setup.XXXXXX")"
trap 'rm -f "$err_file"' EXIT

# One AWS call: its output on stdout; on failure, its error with every account id masked.
call() {
    if aws --region "$region" "$@" 2>"$err_file"; then
        return 0
    fi
    sed -E 's/[0-9]{12}/<account>/g' "$err_file" >&2
    return 1
}

destination() { call xray get-trace-segment-destination --query Destination --output text; }
index_percent() {
    call xray get-indexing-rules --output text \
        --query "IndexingRules[?Name=='Default'].Rule.Probabilistic.DesiredSamplingPercentage | [0]"
}
spans_policy_present() {
    call logs describe-resource-policies --query 'resourcePolicies[].policyDocument' --output text \
        | grep 'xray.amazonaws.com' | grep -q 'log-group:aws/spans'
}
# The retention in days, "none" (kept for ever) or "missing" (no aws/spans log group yet).
spans_retention() {
    local found
    found="$(call logs describe-log-groups --log-group-name-prefix aws/spans --output text \
        --query "logGroups[?logGroupName=='aws/spans'] | [0].[logGroupName, retentionInDays]")"
    case "$found" in
        None|"") echo missing ;;
        *None) echo none ;;
        *) awk '{print $2}' <<<"$found" ;;
    esac
}
# The number of Dataset integrations; fails on an AWS CLI too old to know the command.
dataset_count() {
    call observabilityadmin list-dataset-integrations \
        --query 'length(DatasetIntegrationSummaries)' --output text
}
# The environment the account's API service was deployed for (its task definition's
# LANGFUSE_TRACING_ENVIRONMENT, the stack's environment name).
account_environment() {
    call ecs describe-task-definition --task-definition policy-atlas-v3-api --output text \
        --query "taskDefinition.containerDefinitions[?name=='policy-atlas-backend-container'] | [0].environment[?name=='LANGFUSE_TRACING_ENVIRONMENT'].value | [0]"
}
same_percent() { awk -v a="$1" -v b="$INDEX_PERCENT" 'BEGIN { exit !(a + 0 == b + 0) }'; }

print_state() {
    local count
    echo "Account of profile '$AWS_PROFILE', Region $region:"
    if spans_policy_present; then
        echo "  1. Logs policy for X-Ray to write aws/spans: present"
    else
        echo "  1. Logs policy for X-Ray to write aws/spans: MISSING"
    fi
    echo "  2. Transaction Search destination: $(destination) (wanted: CloudWatchLogs)"
    echo "  3. Spans indexed for the trace list: $(index_percent)% (wanted: $INDEX_PERCENT%)"
    echo "  4. aws/spans retention: $(spans_retention) (wanted: $SPANS_RETENTION_DAYS days)"
    if count="$(dataset_count 2>/dev/null)"; then
        echo "  5. Dataset integrations: $count (wanted: 1)"
    else
        echo "  5. Dataset integrations: UNKNOWN (upgrade the AWS CLI: it needs" \
            "'aws observabilityadmin list-dataset-integrations')"
    fi
}

apply_missing() {
    local account count role_arn attempt retention
    account="$(call sts get-caller-identity --query Account --output text)"

    if spans_policy_present; then
        echo "1. Logs policy: already there, skipped."
    else
        call logs put-resource-policy --policy-name "$SPANS_POLICY_NAME" --policy-document "$(cat <<JSON
{"Version": "2012-10-17", "Statement": [{"Sid": "TransactionSearchXRayAccess", "Effect": "Allow",
 "Principal": {"Service": "xray.amazonaws.com"}, "Action": "logs:PutLogEvents",
 "Resource": ["arn:aws:logs:$region:$account:log-group:aws/spans:*",
              "arn:aws:logs:$region:$account:log-group:/aws/application-signals/data:*"],
 "Condition": {"ArnLike": {"aws:SourceArn": "arn:aws:xray:$region:$account:*"},
               "StringEquals": {"aws:SourceAccount": "$account"}}}]}
JSON
)" >/dev/null
        echo "1. Logs policy: added."
    fi

    if [[ "$(destination)" == "CloudWatchLogs" ]]; then
        echo "2. Transaction Search: already on, skipped."
    else
        call xray update-trace-segment-destination --destination CloudWatchLogs >/dev/null
        echo "2. Transaction Search: turned on (spans are searchable after about 10 minutes)."
    fi

    if same_percent "$(index_percent)"; then
        echo "3. Indexing: already $INDEX_PERCENT%, skipped."
    else
        call xray update-indexing-rule --name Default \
            --rule "{\"Probabilistic\": {\"DesiredSamplingPercentage\": $INDEX_PERCENT}}" >/dev/null
        echo "3. Indexing: set to $INDEX_PERCENT%."
    fi

    retention="$(spans_retention)"
    if [[ "$retention" == "missing" ]]; then
        echo "4. aws/spans does not exist yet (X-Ray makes it for the first spans): run this again later."
    elif [[ "$retention" == "$SPANS_RETENTION_DAYS" ]]; then
        echo "4. aws/spans retention: already $SPANS_RETENTION_DAYS days, skipped."
    else
        call logs put-retention-policy --log-group-name aws/spans \
            --retention-in-days "$SPANS_RETENTION_DAYS" >/dev/null
        echo "4. aws/spans retention: set to $SPANS_RETENTION_DAYS days."
    fi

    if ! count="$(dataset_count 2>/dev/null)"; then
        echo "5. FAIL: upgrade the AWS CLI (it needs 'aws observabilityadmin'), then run again." >&2
        return 1
    fi
    if [[ "$count" != "0" ]]; then
        echo "5. Dataset integration: already there, skipped."
        return 0
    fi
    if call iam get-role --role-name "$DATASET_ROLE_NAME" >/dev/null 2>&1; then
        echo "5. Dataset role: already there."
    else
        call iam create-role --role-name "$DATASET_ROLE_NAME" \
            --description "CloudWatch Logs forwards logs and spans into the Omni dataset" \
            --assume-role-policy-document "$(cat <<JSON
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow",
 "Principal": {"Service": "logs.amazonaws.com"}, "Action": "sts:AssumeRole",
 "Condition": {"StringEquals": {"aws:SourceAccount": "$account"},
   "ArnLike": {"aws:SourceArn": "arn:aws:observabilityadmin:$region:$account:dataset-integration/default"}}}]}
JSON
)" >/dev/null
        echo "5. Dataset role: created."
    fi
    call iam put-role-policy --role-name "$DATASET_ROLE_NAME" --policy-name OmniDatasetForwarding \
        --policy-document "$(cat <<JSON
{"Version": "2012-10-17", "Statement": [
 {"Effect": "Allow", "Action": "logs:IntegrateWithDataset",
  "Resource": ["arn:aws:logs:$region:$account:log-group:*"]},
 {"Effect": "Allow", "Action": "cloudwatch:PutRecords", "Resource": "*"}]}
JSON
)" >/dev/null
    role_arn="arn:aws:iam::$account:role/$DATASET_ROLE_NAME"
    # A new role takes a few seconds to be usable everywhere in IAM.
    for attempt in 1 2 3 4 5 6; do
        if call observabilityadmin create-dataset-integration --role-arn "$role_arn" >/dev/null; then
            echo "5. Dataset integration: created."
            return 0
        fi
        echo "   (try $attempt failed; waiting 10 s for the role)" >&2
        sleep 10
    done
    echo "5. FAIL: the Dataset integration was not created; run this again." >&2
    return 1
}

print_state
if (( apply )); then
    # Which account this is, from the account itself: its alias (or the last
    # four digits of its id) and the environment its API service was deployed
    # for. A profile that points at the other account is refused here.
    account_id="$(call sts get-caller-identity --query Account --output text)"
    alias_name="$(call iam list-account-aliases --query 'AccountAliases[0]' --output text 2>/dev/null || true)"
    if [[ -z "$alias_name" || "$alias_name" == "None" ]]; then
        alias_name="account ending ${account_id: -4}"
    fi
    deployed_for="$(account_environment 2>/dev/null || true)"
    echo
    echo "Profile '$AWS_PROFILE' is $alias_name, deployed for the environment '${deployed_for:-unknown}'."
    if [[ "$deployed_for" != "$env_name" ]]; then
        echo "FAIL: that is not '$env_name'; nothing changed." >&2
        exit 1
    fi
    echo "This changes that account for the environment '$env_name'."
    read -r -p "Type the environment's name to go on: " typed
    if [[ "$typed" != "$env_name" ]]; then
        echo "Not confirmed; nothing changed." >&2
        exit 1
    fi
    apply_missing
    echo
    print_state
fi
