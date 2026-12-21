"""The alarm topic, its email address, the budget and anomaly detection."""
import json

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.database_stack import DatabaseStack
from infra.network_stack import NetworkStack
from tests.unit.test_synth import ENV, TEMPLATES, _load_environments, _resources

NETWORK = TEMPLATES["network"]
PROD_NETWORK_CONFIG = _load_environments("network_config.json")["prod"]
PROD_DB_CONFIG = _load_environments("db_config.json")["prod"]


def _prod_templates() -> tuple[dict, dict]:
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    network = NetworkStack(
        app, "ProdNetworkStack", network_config=PROD_NETWORK_CONFIG, env=ENV,
        aws_region="eu-west-2", env_name="prod",
    )
    database = DatabaseStack(
        app, "ProdDatabaseStack", db_config=PROD_DB_CONFIG, env=ENV, env_name="prod",
        ssm_connectivity=network.ssm_connectivity,
        notify_all_alarms=PROD_NETWORK_CONFIG["alerts"]["notify_all_alarms"],
    )
    return Template.from_stack(network).to_json(), Template.from_stack(database).to_json()


def _alarm_actions(template: dict, name: str) -> list:
    (alarm,) = [
        resource["Properties"]
        for _, resource in _resources(template, "AWS::CloudWatch::Alarm")
        if resource["Properties"]["AlarmName"] == name
    ]
    return alarm.get("AlarmActions", [])


def test_every_environment_reads_the_alert_address_from_parameter_store():
    for environment in _load_environments("network_config.json").values():
        alerts = environment["alerts"]
        assert alerts["email_parameter_name"].startswith("/policy_atlas_v3/")
        assert "@" not in json.dumps(environment)
    (topic_id, _), = _resources(NETWORK, "AWS::SNS::Topic")
    (_, subscription), = _resources(NETWORK, "AWS::SNS::Subscription")
    properties = subscription["Properties"]
    assert properties["Protocol"] == "email"
    assert properties["TopicArn"] == {"Ref": topic_id}
    endpoint_parameter = NETWORK["Parameters"][properties["Endpoint"]["Ref"]]
    assert endpoint_parameter["Type"] == "AWS::SSM::Parameter::Value<String>"
    assert endpoint_parameter["Default"] == "/policy_atlas_v3/alerts/email"


def test_topic_admits_only_alarm_budget_anomaly_and_deploy_rule_publishers_from_this_account():
    (_, policy), = _resources(NETWORK, "AWS::SNS::TopicPolicy")
    statements = policy["Properties"]["PolicyDocument"]["Statement"]
    assert {statement["Principal"]["Service"] for statement in statements} == {
        "cloudwatch.amazonaws.com", "budgets.amazonaws.com", "costalerts.amazonaws.com",
        "events.amazonaws.com",
    }
    for statement in statements:
        assert statement["Action"] == "sns:Publish"
        assert statement["Condition"] == {"StringEquals": {"aws:SourceAccount": "111111111111"}}


def test_topic_arn_is_exported_for_the_other_stacks():
    names = {
        resource["Properties"]["Name"]
        for _, resource in _resources(NETWORK, "AWS::SSM::Parameter")
    }
    assert "/policy_atlas_v3/alerts/topic_arn" in names


def test_monthly_budget_alerts_at_50_80_and_100_percent():
    (_, budget), = _resources(NETWORK, "AWS::Budgets::Budget")
    properties = budget["Properties"]
    data = properties["Budget"]
    assert data["BudgetType"] == "COST"
    assert data["TimeUnit"] == "MONTHLY"
    staging_budget = _load_environments("network_config.json")["staging"]["alerts"]["monthly_budget_usd"]
    assert data["BudgetLimit"] == {"Amount": staging_budget, "Unit": "USD"}
    notifications = properties["NotificationsWithSubscribers"]
    assert sorted(item["Notification"]["Threshold"] for item in notifications) == [50, 80, 100]
    for item in notifications:
        assert item["Notification"]["NotificationType"] == "ACTUAL"
        assert item["Notification"]["ThresholdType"] == "PERCENTAGE"
        (subscriber,) = item["Subscribers"]
        assert subscriber["SubscriptionType"] == "SNS"
    assert any("TopicPolicy" in dependency for dependency in budget["DependsOn"])


def test_cost_anomalies_are_sent_to_the_topic():
    (monitor_id, monitor), = _resources(NETWORK, "AWS::CE::AnomalyMonitor")
    assert monitor["Properties"]["MonitorType"] == "DIMENSIONAL"
    assert monitor["Properties"]["MonitorDimension"] == "SERVICE"
    (_, subscription), = _resources(NETWORK, "AWS::CE::AnomalySubscription")
    properties = subscription["Properties"]
    assert properties["Frequency"] == "IMMEDIATE"
    assert properties["MonitorArnList"] == [{"Fn::GetAtt": [monitor_id, "MonitorArn"]}]
    assert properties["Subscribers"][0]["Type"] == "SNS"


def test_production_emails_every_alarm():
    network, database = _prod_templates()
    (topic_id, _), = _resources(network, "AWS::SNS::Topic")
    assert _alarm_actions(network, "policy-atlas-v3-nat-network-out") == [{"Ref": topic_id}]
    (action,) = _alarm_actions(database, "policy-atlas-v3-db-writer-surplus-credits")
    assert database["Parameters"][action["Ref"]]["Default"] == "/policy_atlas_v3/alerts/topic_arn"


def test_staging_emails_only_the_dead_letter_alarm():
    assert _load_environments("network_config.json")["staging"]["alerts"]["notify_all_alarms"] is False
    assert not _alarm_actions(NETWORK, "policy-atlas-v3-nat-network-out")
    assert not _alarm_actions(TEMPLATES["database"], "policy-atlas-v3-db-writer-surplus-credits")
    assert _alarm_actions(TEMPLATES["app"], "policy-atlas-v3-ingest-dlq-depth")
