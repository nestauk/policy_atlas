"""Where alarms and cost alerts go: one email topic for each environment.

The topic emails one address. The address is never in the repository: a
person stores it once in Parameter Store (infra/DEPLOYMENT.md), and
CloudFormation reads it at deploy time. The same topic receives the AWS
Budgets alerts and the cost anomaly alerts. Other stacks find the topic
through its Parameter Store export, never through a cross-stack reference.
"""
import json

from aws_cdk import Stack, aws_budgets as budgets, aws_ce as ce, aws_iam as iam
from aws_cdk import aws_sns as sns, aws_sns_subscriptions as subscriptions, aws_ssm as ssm
from constructs import Construct

from infra.naming import prefixed

TOPIC_NAME = "policy-atlas-v3-alarms"
TOPIC_ARN_PARAMETER = "/policy_atlas_v3/alerts/topic_arn"
BUDGET_NAME = "policy-atlas-v3-monthly"
ANOMALY_MONITOR_NAME = "policy-atlas-v3-services"
ANOMALY_SUBSCRIPTION_NAME = "policy-atlas-v3-anomalies"
BUDGET_ALERT_PERCENTAGES = (50, 80, 100)
# A cost anomaly is emailed once its total impact reaches this many dollars.
ANOMALY_ALERT_USD = 20


def import_alarm_topic(scope: Construct, name_prefix: str = "") -> sns.ITopic:
    """The alarm topic, read from its Parameter Store export at deploy time.

    Args:
        scope: The construct that adds alarm actions.
        name_prefix: The environment's name prefix (infra/naming.py).

    Returns:
        The imported topic, ready for ``SnsAction``.
    """
    return sns.Topic.from_topic_arn(
        scope, "AlarmTopic",
        ssm.StringParameter.value_for_string_parameter(scope, prefixed(name_prefix, TOPIC_ARN_PARAMETER)),
    )


class Alerts(Construct):
    """The alarm topic, its email subscription, the monthly budget and anomaly detection.

    Attributes:
        topic: The topic every alarm and cost alert publishes to.
    """

    def __init__(self, scope: Construct, id: str, *, alerts_config: dict, name_prefix: str = "") -> None:
        """Build the topic and the cost guards.

        Args:
            scope: The stack the topic lives in (the network stack, deployed first).
            id: Construct id.
            alerts_config: The ``alerts`` block of network_config.json:
                ``email_parameter_name`` (the hand-made parameter holding the
                address) and, where cost alerts are wanted,
                ``monthly_budget_usd``.
            name_prefix: The environment's name prefix (infra/naming.py).
        """
        super().__init__(scope, id)
        account = Stack.of(self).account

        self.topic = sns.Topic(self, "Topic", topic_name=prefixed(name_prefix, TOPIC_NAME), display_name="Policy Atlas alarms")
        self.topic.add_subscription(subscriptions.EmailSubscription(
            ssm.StringParameter.value_for_string_parameter(self, alerts_config["email_parameter_name"])
        ))
        # A topic policy replaces SNS's default one, so it names every
        # service that publishes here, each only for this account.
        policy = None
        # events.amazonaws.com: the failed-deploy rules (EventBridge) in the app stack.
        for service in ("cloudwatch.amazonaws.com", "budgets.amazonaws.com",
                        "costalerts.amazonaws.com", "events.amazonaws.com"):
            policy = self.topic.add_to_resource_policy(iam.PolicyStatement(
                principals=[iam.ServicePrincipal(service)],
                actions=["sns:Publish"],
                resources=[self.topic.topic_arn],
                conditions={"StringEquals": {"aws:SourceAccount": account}},
            ))

        ssm.StringParameter(self, "TopicArnParameter",
            parameter_name=prefixed(name_prefix, TOPIC_ARN_PARAMETER),
            string_value=self.topic.topic_arn,
        )

        monthly_budget_usd = alerts_config.get("monthly_budget_usd")
        if monthly_budget_usd is None:
            return
        subscriber = {"address": self.topic.topic_arn}
        budget = budgets.CfnBudget(self, "MonthlyBudget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_name=prefixed(name_prefix, BUDGET_NAME),
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=monthly_budget_usd, unit="USD"),
            ),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        comparison_operator="GREATER_THAN",
                        notification_type="ACTUAL",
                        threshold=percentage,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[budgets.CfnBudget.SubscriberProperty(
                        subscription_type="SNS", **subscriber,
                    )],
                )
                for percentage in BUDGET_ALERT_PERCENTAGES
            ],
        )
        # AWS Budgets checks it may publish when the budget is created.
        budget.node.add_dependency(policy.policy_dependable)

        # An account holds one monitor of AWS services; it looks at the
        # whole account, so a second copy of the stack leaves out its budget.
        monitor = ce.CfnAnomalyMonitor(self, "AnomalyMonitor",
            monitor_name=prefixed(name_prefix, ANOMALY_MONITOR_NAME),
            monitor_type="DIMENSIONAL",
            monitor_dimension="SERVICE",
        )
        anomaly_subscription = ce.CfnAnomalySubscription(self, "AnomalySubscription",
            subscription_name=prefixed(name_prefix, ANOMALY_SUBSCRIPTION_NAME),
            frequency="IMMEDIATE",
            monitor_arn_list=[monitor.attr_monitor_arn],
            subscribers=[ce.CfnAnomalySubscription.SubscriberProperty(type="SNS", **subscriber)],
            threshold_expression=json.dumps({
                "Dimensions": {
                    "Key": "ANOMALY_TOTAL_IMPACT_ABSOLUTE",
                    "MatchOptions": ["GREATER_THAN_OR_EQUAL"],
                    "Values": [str(ANOMALY_ALERT_USD)],
                }
            }),
        )
        anomaly_subscription.node.add_dependency(policy.policy_dependable)
