"""The G2 alarms, the failed-deploy rules and the scheduled function."""
import ast
import json
from pathlib import Path

import aws_cdk as cdk
import pytest
from unittest.mock import patch

from infra.components.monitoring import ACT_NOW, ACT_THIS_WEEK
from infra.policy_atlas_stack import PolicyAtlasStack
from tests.unit.test_synth import (
    CDK_CONTEXT, CERT_STACK, ENV, ENV_NAME, OPS_ALLOWLIST_SIZE, PA_CONFIG, PROD_APP_TEMPLATE,
    SERVICE_MODE_APP_TEMPLATE, TEMPLATES, _load_environments, _resources,
    _stub_backend_image_asset,
)

APP = TEMPLATES["app"]
METRICS_SOURCE = Path(__file__).resolve().parents[3] / "backend/src/policy_atlas/core/metrics.py"


def _app_metric_names() -> list[str]:
    """Every name in the backend's ``Metric`` list (core/metrics.py), read from its source."""
    tree = ast.parse(METRICS_SOURCE.read_text())
    (literal,) = [
        node.value.slice for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "Metric"
    ]
    return [element.value for element in literal.elts]

# (slug, kind) of every alarm the monitoring component makes in worker mode in_process.
EXPECTED = {
    "api-5xx-rate": ACT_NOW,
    "runs-failed-rate": ACT_NOW,
    "runs-waiting": ACT_NOW,
    "queue-wait-p95": ACT_NOW,
    "first-event-p95": ACT_NOW,
    "api-no-tasks": ACT_NOW,
    "db-free-memory": ACT_THIS_WEEK,
    "db-swap": ACT_THIS_WEEK,
    "db-connections": ACT_THIS_WEEK,
    "db-cpu": ACT_THIS_WEEK,
    "ingest-queue-age": ACT_THIS_WEEK,
    "ingest-function-errors": ACT_THIS_WEEK,
    "ingest-function-throttles": ACT_THIS_WEEK,
    "scheduled-function-errors": ACT_THIS_WEEK,
    "token-day-share": ACT_THIS_WEEK,
    "token-day-stale": ACT_THIS_WEEK,
}


def _alarms(template: dict) -> dict[str, dict]:
    """The monitoring alarms by slug."""
    return {
        alarm["Properties"]["AlarmName"].removeprefix("policy-atlas-v3-"): alarm["Properties"]
        for _, alarm in _resources(template, "AWS::CloudWatch::Alarm")
        if alarm["Properties"]["AlarmName"].removeprefix("policy-atlas-v3-") in EXPECTED
        or alarm["Properties"]["AlarmName"].endswith("worker-no-tasks")
    }


def test_every_alarm_exists_with_its_kind_and_runbook():
    alarms = _alarms(APP)
    assert set(alarms) == set(EXPECTED)
    for slug, kind in EXPECTED.items():
        description = alarms[slug]["AlarmDescription"]
        assert description.lower().startswith(kind), slug
        assert f"docs/runbooks/{slug}.md" in description, slug
    # The worker service has its own "no tasks" alarm only while it is in use.
    assert "worker-no-tasks" in _alarms(SERVICE_MODE_APP_TEMPLATE)


def test_staging_alarms_do_not_email_and_production_alarms_do():
    assert not any("AlarmActions" in alarm for alarm in _alarms(APP).values())
    production = _alarms(PROD_APP_TEMPLATE)
    assert all(
        "policyatlasv3alertstopicarn" in json.dumps(alarm["AlarmActions"]) for alarm in production.values()
    )


def test_app_metric_alarms_wait_quietly_for_data_and_times_read_the_95th_percentile():
    alarms = _alarms(APP)
    for slug in ("runs-waiting", "queue-wait-p95", "first-event-p95", "token-day-share", "token-day-stale"):
        assert alarms[slug]["TreatMissingData"] == (
            "breaching" if slug == "token-day-stale" else "notBreaching"), slug
        assert alarms[slug]["Namespace"] == "PolicyAtlas", slug
        assert alarms[slug]["Dimensions"] == [{"Name": "Environment", "Value": "staging"}], slug
    assert alarms["queue-wait-p95"]["ExtendedStatistic"] == "p95"
    assert alarms["first-event-p95"]["ExtendedStatistic"] == "p95"
    assert alarms["queue-wait-p95"]["MetricName"] == "QueueWaitSeconds"
    assert alarms["first-event-p95"]["MetricName"] == "TimeToFirstEventSeconds"
    # No task at all reports no samples, and a scheduled function that stopped
    # publishes no token figure: there missing data is the alarm.
    assert alarms["api-no-tasks"]["TreatMissingData"] == "breaching"


def test_thresholds_come_from_config_and_are_marked_provisional():
    alarms = _alarms(APP)
    config = PA_CONFIG["policy_atlas_config"]["alarms"]
    assert "provisional" in config["//"]
    assert alarms["db-connections"]["Threshold"] == config["db_connections"]
    assert alarms["db-free-memory"]["Threshold"] == config["db_free_memory_mib"] * 1024 * 1024
    assert alarms["db-free-memory"]["ComparisonOperator"] == "LessThanThreshold"
    assert alarms["queue-wait-p95"]["Threshold"] == config["queue_wait_p95_s"]
    token_day = PA_CONFIG["policy_atlas_config"]["token_day"]
    assert alarms["token-day-share"]["Threshold"] == token_day["daily_cap"] * token_day["alarm_share"]
    assert alarms["token-day-stale"]["Threshold"] == 1200


def test_daily_token_caps_and_share_per_environment():
    environments = _load_environments("pa_config.json")
    assert environments["prod"]["policy_atlas_config"]["token_day"] == {
        "daily_cap": 310_000_000, "alarm_share": 0.85,
    }
    assert environments["staging"]["policy_atlas_config"]["token_day"] == {
        "daily_cap": 600_000_000, "alarm_share": 0.85,
    }


def test_rates_are_judged_only_above_a_minimum_volume():
    alarms = _alarms(APP)
    errors = alarms["api-5xx-rate"]["Metrics"]
    expression = next(item["Expression"] for item in errors if "Expression" in item)
    assert expression.startswith("IF(requests >= 20")
    names = {item["MetricStat"]["Metric"]["MetricName"] for item in errors if "MetricStat" in item}
    assert names == {"HTTPCode_Target_5XX_Count", "RequestCount"}
    runs = alarms["runs-failed-rate"]["Metrics"]
    outcomes = {
        dimension["Value"]
        for item in runs if "MetricStat" in item
        for dimension in item["MetricStat"]["Metric"]["Dimensions"]
        if dimension["Name"] == "Outcome"
    }
    assert outcomes == {"succeeded", "degraded", "failed", "interrupted", "aborted"}


def test_a_failed_deploy_emails_from_every_environment():
    rules = {
        rule["Properties"]["Name"]: rule["Properties"] for _, rule in _resources(APP, "AWS::Events::Rule")
    }
    ecs = rules["policy-atlas-v3-deploy-failed-ecs"]
    assert ecs["EventPattern"]["detail"] == {"eventName": ["SERVICE_DEPLOYMENT_FAILED"]}
    assert ecs["EventPattern"]["source"] == ["aws.ecs"]
    stack = rules["policy-atlas-v3-deploy-failed-stack"]
    assert "UPDATE_ROLLBACK_COMPLETE" in stack["EventPattern"]["detail"]["status-details"]["status"]
    for rule in (ecs, stack):
        (target,) = rule["Targets"]
        assert "policyatlasv3alertstopicarn" in json.dumps(target["Arn"])


def test_an_unknown_alarm_setting_is_rejected_at_synth():
    config = json.loads(json.dumps(PA_CONFIG))
    config["policy_atlas_config"]["alarms"]["db_conections"] = 3
    with pytest.raises(ValueError, match="db_conections"):
        with patch("aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset):
            PolicyAtlasStack(
                cdk.App(context=CDK_CONTEXT), "PaV3AppStackBadAlarm", pa_config=config,
                certificate=CERT_STACK.certificate, env=ENV, env_name=ENV_NAME,
                ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            )


def _scheduled_function() -> tuple[str, dict]:
    (match,) = [
        (logical_id, resource)
        for logical_id, resource in _resources(APP, "AWS::Lambda::Function")
        if resource["Properties"].get("FunctionName") == "policy-atlas-v3-scheduled"
    ]
    return match


def test_scheduled_function_runs_the_backend_image_in_the_private_network():
    function_id, function = _scheduled_function()
    properties = function["Properties"]
    assert properties["ImageConfig"]["Command"] == [
        "python", "-m", "awslambdaric", "policy_atlas.ops.scheduled.handler",
    ]
    assert properties["Timeout"] == 900
    assert "VpcConfig" in properties
    environment = properties["Environment"]["Variables"]
    assert set(environment) == {
        "POLICY_ATLAS_DB_SECRET_ARN", "METRICS_NAMESPACE", "METRICS_ENVIRONMENT", "LOG_FORMAT",
    }
    assert (environment["METRICS_NAMESPACE"], environment["METRICS_ENVIRONMENT"]) == ("PolicyAtlas", "staging")
    # A failed run is not retried by Lambda; the next run does the work again.
    (config,) = [
        resource["Properties"] for _, resource in _resources(APP, "AWS::Lambda::EventInvokeConfig")
        if resource["Properties"]["FunctionName"] == {"Ref": function_id}
    ]
    assert config["MaximumRetryAttempts"] == 0


def test_scheduled_function_may_read_metrics_and_the_database_secret_only():
    function_id, function = _scheduled_function()
    role_id = function["Properties"]["Role"]["Fn::GetAtt"][0]
    actions = {
        action
        for _, policy in _resources(APP, "AWS::IAM::Policy")
        if {"Ref": role_id} in policy["Properties"]["Roles"]
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
        for action in ([statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])
    }
    assert actions == {
        "cloudwatch:GetMetricData", "secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret",
    }


def test_two_schedules_send_the_two_jobs():
    function_id, _ = _scheduled_function()
    schedules = {}
    for _, schedule in _resources(APP, "AWS::Scheduler::Schedule"):
        target = schedule["Properties"]["Target"]
        assert target["Arn"] == {"Fn::GetAtt": [function_id, "Arn"]}
        assert target["RetryPolicy"]["MaximumRetryAttempts"] == 0
        schedules[json.loads(target["Input"])["job"]] = schedule["Properties"]
    assert set(schedules) == {"token_day", "prune_snapshots"}
    assert schedules["token_day"]["ScheduleExpression"] == "rate(5 minutes)"
    assert schedules["prune_snapshots"]["ScheduleExpression"] == "cron(30 3 * * ? *)"
    assert schedules["prune_snapshots"]["ScheduleExpressionTimezone"] == "Europe/London"


def test_one_dashboard_shows_the_aws_and_app_metrics_with_both_percentiles():
    ((_, dashboard),) = _resources(APP, "AWS::CloudWatch::Dashboard")
    assert dashboard["Properties"]["DashboardName"] == "policy-atlas-v3"
    # The body is JSON text joined with resource references; keep the text parts.
    body = "".join(
        part for part in dashboard["Properties"]["DashboardBody"]["Fn::Join"][1] if isinstance(part, str)
    )
    for name in (
        "RequestCount", "HTTPCode_Target_5XX_Count", "FreeableMemory", "SwapUsage",
        "DatabaseConnections", "ApproximateAgeOfOldestMessage", "Throttles",
        "policy-atlas-v3-worker-service", "policy-atlas-v3-ops-service",
    ):
        assert name in body, name
    # Each line of a graph: a metric's own fields, or a search's expression.
    lines = [
        json.dumps(line)
        for widget in json.loads(body)["widgets"]
        for line in widget["properties"].get("metrics", [])
    ]
    # A search names the app's namespace and this environment exactly, or its
    # graph would draw nothing.
    expressions = {
        item.get("expression")
        for widget in json.loads(body)["widgets"]
        for line in widget["properties"].get("metrics", [])
        for item in line if isinstance(item, dict)
    }
    assert (
        "SEARCH('Namespace=\"PolicyAtlas\" MetricName=\"provider.calls\" "
        "Environment=\"staging\"', 'Sum', 300)"
    ) in expressions
    names = _app_metric_names()
    assert "provider.call_seconds" in names
    for name in names:
        shown = [line for line in lines if f'"{name}"' in line or f'\\"{name}\\"' in line]
        assert shown, name
        # Each time something took (not the token figure's age, a gauge).
        if name.lower().endswith("seconds") and name != "TokenDayAgeSeconds":
            for statistic in ("p95", "p99"):
                assert any(f'"{statistic}"' in line or f"'{statistic}'" in line for line in shown), (
                    name, statistic)
