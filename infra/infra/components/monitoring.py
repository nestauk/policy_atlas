"""The alarms that matter, of two kinds, and the failed-deploy notice.

In plain words: a CloudWatch alarm watches one figure and changes state when it
crosses a line for long enough. Each alarm here is one of two kinds:

* **Act now**: something users feel (errors, failing or stuck runs, a service
  with no process left, a container killed for memory, a failed deploy).
* **Act this week**: a cause or a limit that is getting close (database
  memory, swap, connections and processor; service memory; the workers at
  their largest count; queue age; function errors; provider throttles; answers
  cut at their output cap; the day's tokens against the daily cap).

Every line (threshold) comes from ``alarms`` and ``token_day`` in
pa_config.json; infra/DEPLOYMENT.md gives the measurement behind each.
Production emails every alarm to the alarm topic; staging emails only a failed
deploy and the dead-letter queue (that alarm lives with the ingest function).

The application's own figures are Embedded Metric Format (EMF) log lines the
app writes in namespace ``PolicyAtlas``, dimension ``Environment``. Until the
app publishes one, its alarm sees no data and stays quiet ("not breaching").
Each alarm's runbook is ``docs/runbooks/<slug>.md``; the slug is the alarm's
name without the ``policy-atlas-v3-`` start.
"""

from dataclasses import dataclass

from aws_cdk import (
    Duration,
    Fn,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cloudwatch_actions,
    aws_events as events,
    aws_events_targets as events_targets,
    aws_sns as sns,
)
from constructs import Construct

from infra.naming import prefixed

ALARM_NAME_START = "policy-atlas-v3-"
WRITER_INSTANCE = "policy-atlas-v3-db-writer"
# A run's outcome, the second dimension of RunsFinished.
OUTCOMES = ("succeeded", "degraded", "failed", "interrupted", "aborted")
FAILING_OUTCOMES = ("failed", "interrupted")
# Below this many requests (or finished runs) in a period the rate is not judged.
MIN_REQUESTS = 20
MIN_RUNS = 5
MIB = 1024 * 1024

# The keys of the alarms block in pa_config.json (the "//" note aside).
ALARM_SETTINGS = {
    "api_5xx_percent", "runs_failed_percent", "runs_waiting", "queue_wait_p95_s",
    "first_event_p95_s", "db_free_memory_mib", "db_swap_mib", "db_connections_percent",
    "db_cpu_percent", "service_memory_percent", "provider_throttles",
    "ingest_queue_age_s", "function_errors", "function_throttles",
}
# A stopped container's reason when the kernel killed it for memory, and the
# exit code of any container killed outright (128 + signal 9).
OUT_OF_MEMORY_REASON = "OutOfMemoryError"
KILLED_EXIT_CODE = 137

def check_alarm_settings(alarms_config: dict) -> dict:
    """The alarms block without its note, once its keys are exactly the known ones.

    Args:
        alarms_config: The ``alarms`` block of pa_config.json.

    Returns:
        The thresholds by key.

    Raises:
        ValueError: A key is missing or unknown.
    """
    settings = {key: value for key, value in alarms_config.items() if key != "//"}
    if set(settings) != ALARM_SETTINGS:
        raise ValueError(
            "alarms in pa_config.json must have exactly the keys "
            f"{sorted(ALARM_SETTINGS)}; missing {sorted(ALARM_SETTINGS - set(settings))}, "
            f"unknown {sorted(set(settings) - ALARM_SETTINGS)}."
        )
    return settings


ACT_NOW = "act now"
ACT_THIS_WEEK = "act this week"


@dataclass(frozen=True)
class Watched:
    """What the alarms watch, built elsewhere in the app stack.

    Attributes:
        cluster_name: The ECS cluster's name.
        api_service_name: The API service's name.
        worker_service_name: The worker service's name, or ``None`` while the
            workers are held at zero (worker mode ``in_process``).
        walker_service_name: The service that walks runs: the workers, or the
            API in worker mode ``in_process``.
        walker_max_count: That service's largest count.
        target_group_full_name: The API target group's full name (for its metrics).
        load_balancer_full_name: The shared load balancer's full name.
        ingest_queue: The ingest queue.
        ingest_function: The ingest function.
        scheduled_function: The scheduled function.
        dashboard_service_names: Every ECS service the dashboard shows
            (API, workers, ops), whatever the worker mode.
    """

    cluster_name: str
    api_service_name: str
    worker_service_name: str | None
    walker_service_name: str
    walker_max_count: int
    target_group_full_name: str
    load_balancer_full_name: str
    ingest_queue: object
    ingest_function: object
    scheduled_function: object
    dashboard_service_names: tuple[str, ...]


class Monitoring(Construct):
    """The G2 alarms, the failed-deploy rules and the environment's dashboard.

    Attributes:
        alarms: Every alarm made here, by slug: ``(alarm, kind)``.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        watched: Watched,
        topic: sns.ITopic,
        alarms_config: dict,
        token_day_config: dict,
        metrics_namespace: str,
        metrics_environment: str,
        notify_all_alarms: bool,
        writer_max_connections: int,
        name_prefix: str = "",
    ) -> None:
        """Build the alarms.

        Args:
            scope: The app stack.
            id: Construct id.
            watched: The resources the AWS-metric alarms watch.
            topic: The alarm topic (imported from Parameter Store).
            alarms_config: The ``alarms`` block of pa_config.json.
            token_day_config: The ``token_day`` block: ``daily_cap`` and ``alarm_share``.
            metrics_namespace: The app's metric namespace.
            metrics_environment: The value of the app metrics' ``Environment`` dimension.
            notify_all_alarms: Production: every alarm emails. Staging: none here
                does; the failed-deploy rules always do.
            writer_max_connections: The database writer's ``max_connections``
                (db_config.json, beside its class).
            name_prefix: The environment's name prefix (infra/naming.py).

        """
        super().__init__(scope, id)
        settings = check_alarm_settings(alarms_config)
        self._notify = notify_all_alarms
        self._topic = topic
        self._name_prefix = name_prefix
        self.alarms: dict[str, tuple[cloudwatch.Alarm, str]] = {}
        stack = Stack.of(self)

        def app_metric(name: str, statistic: str, period: Duration, **dimensions: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(
                namespace=metrics_namespace,
                metric_name=name,
                dimensions_map={"Environment": metrics_environment, **dimensions},
                statistic=statistic,
                period=period,
            )

        five = Duration.minutes(5)
        fifteen = Duration.minutes(15)
        hour = Duration.hours(1)

        # --- Act now ---
        alb = {"LoadBalancer": watched.load_balancer_full_name,
               "TargetGroup": watched.target_group_full_name}
        self._add("api-5xx-rate", ACT_NOW,
            "More than the set share of API requests answered 5xx (server error) for 15 minutes.",
            cloudwatch.MathExpression(
                expression=f"IF(requests >= {MIN_REQUESTS}, 100 * FILL(errors, 0) / requests, 0)",
                using_metrics={
                    "errors": cloudwatch.Metric(namespace="AWS/ApplicationELB",
                        metric_name="HTTPCode_Target_5XX_Count", dimensions_map=alb,
                        statistic="Sum", period=five),
                    "requests": cloudwatch.Metric(namespace="AWS/ApplicationELB",
                        metric_name="RequestCount", dimensions_map=alb,
                        statistic="Sum", period=five),
                },
                period=five,
                label="API 5xx %",
            ),
            threshold=settings["api_5xx_percent"], periods=3)

        finished = {
            outcome: app_metric("RunsFinished", "Sum", hour, Outcome=outcome) for outcome in OUTCOMES
        }
        failing = " + ".join(f"FILL({outcome}, 0)" for outcome in FAILING_OUTCOMES)
        total = " + ".join(f"FILL({outcome}, 0)" for outcome in OUTCOMES)
        self._add("runs-failed-rate", ACT_NOW,
            "More than the set share of the runs that ended in the last hour failed or were interrupted.",
            cloudwatch.MathExpression(
                expression=f"IF(({total}) >= {MIN_RUNS}, 100 * ({failing}) / ({total}), 0)",
                using_metrics=finished,
                period=hour,
                label="runs failed or interrupted %",
            ),
            threshold=settings["runs_failed_percent"], periods=1)
        self._add("runs-waiting", ACT_NOW,
            "More runs than the set number have waited in the queue for 15 minutes.",
            app_metric("RunsWaiting", "Maximum", fifteen),
            threshold=settings["runs_waiting"], periods=1)
        self._add("queue-wait-p95", ACT_NOW,
            "Runs waited longer than the set time in the queue before a worker took them (95th percentile).",
            app_metric("QueueWaitSeconds", "p95", fifteen),
            threshold=settings["queue_wait_p95_s"], periods=2)
        self._add("first-event-p95", ACT_NOW,
            "Runs took longer than the set time to show their first progress (95th percentile).",
            app_metric("TimeToFirstEventSeconds", "p95", fifteen),
            threshold=settings["first_event_p95_s"], periods=2)

        services = [("api-no-tasks", watched.api_service_name, "API")]
        if watched.worker_service_name:
            services.append(("worker-no-tasks", watched.worker_service_name, "worker"))
        for slug, service_name, label in services:
            # A service with no running task reports no processor samples at
            # all, so missing data is the alarm. A full-stop deploy sets it off.
            self._add(slug, ACT_NOW,
                f"The {label} service has had no running task for 10 minutes.",
                cloudwatch.Metric(namespace="AWS/ECS", metric_name="CPUUtilization",
                    dimensions_map={"ClusterName": watched.cluster_name, "ServiceName": service_name},
                    statistic="SampleCount", period=Duration.minutes(1)),
                threshold=1, periods=10,
                comparison=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
                missing=cloudwatch.TreatMissingData.BREACHING)

        # --- Act this week ---
        def ecs(name: str, service_name: str, statistic: str, period: Duration) -> cloudwatch.Metric:
            return cloudwatch.Metric(namespace="AWS/ECS", metric_name=name,
                dimensions_map={"ClusterName": watched.cluster_name, "ServiceName": service_name},
                statistic=statistic, period=period)

        for slug, service_name, label in services:
            self._add(slug.replace("no-tasks", "memory"), ACT_THIS_WEEK,
                f"One {label} task used more than the set share of its memory for 15 minutes.",
                ecs("MemoryUtilization", service_name, "Maximum", five),
                threshold=settings["service_memory_percent"], periods=3)

        # The processor's sample count is the number of running tasks (no
        # Container Insights needed), as on the dashboard.
        minute = Duration.minutes(1)
        self._add("at-worker-limit", ACT_THIS_WEEK,
            "The service that walks runs was at its largest count with runs waiting for 15 minutes.",
            cloudwatch.MathExpression(
                expression=f"IF(tasks >= {watched.walker_max_count} AND FILL(waiting, 0) > 0, 1, 0)",
                using_metrics={
                    "tasks": ecs("CPUUtilization", watched.walker_service_name, "SampleCount", minute),
                    "waiting": app_metric("RunsWaiting", "Minimum", minute),
                },
                period=minute,
                label="at the largest count with runs waiting",
            ),
            threshold=1, periods=15,
            comparison=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD)

        writer = {"DBInstanceIdentifier": prefixed(name_prefix, WRITER_INSTANCE)}

        def rds(name: str, statistic: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(namespace="AWS/RDS", metric_name=name,
                dimensions_map=writer, statistic=statistic, period=five)

        self._add("db-free-memory", ACT_THIS_WEEK,
            "The database writer's free memory stayed under the set size for 15 minutes.",
            rds("FreeableMemory", "Minimum"), threshold=settings["db_free_memory_mib"] * MIB,
            periods=3, comparison=cloudwatch.ComparisonOperator.LESS_THAN_THRESHOLD,
            missing=cloudwatch.TreatMissingData.MISSING)
        self._add("db-swap", ACT_THIS_WEEK,
            "The database writer used more swap than the set size for 15 minutes.",
            rds("SwapUsage", "Maximum"), threshold=settings["db_swap_mib"] * MIB, periods=3,
            missing=cloudwatch.TreatMissingData.MISSING)
        self._add("db-connections", ACT_THIS_WEEK,
            "The database writer held more than the set share of its connection limit for 15 minutes.",
            rds("DatabaseConnections", "Maximum"),
            threshold=round(writer_max_connections * settings["db_connections_percent"] / 100),
            periods=3, missing=cloudwatch.TreatMissingData.MISSING)
        self._add("db-cpu", ACT_THIS_WEEK,
            "The database writer's processor stayed above the set load for 15 minutes.",
            rds("CPUUtilization", "Average"), threshold=settings["db_cpu_percent"], periods=3,
            missing=cloudwatch.TreatMissingData.MISSING)
        self._add("ingest-queue-age", ACT_THIS_WEEK,
            "The oldest document message has waited longer than the set time for 15 minutes.",
            watched.ingest_queue.metric_approximate_age_of_oldest_message(
                period=five, statistic="Maximum"),
            threshold=settings["ingest_queue_age_s"], periods=3)
        self._add("ingest-function-errors", ACT_THIS_WEEK,
            "The ingest function failed more often than the set number in 15 minutes.",
            watched.ingest_function.metric_errors(period=fifteen, statistic="Sum"),
            threshold=settings["function_errors"], periods=1)
        self._add("ingest-function-throttles", ACT_THIS_WEEK,
            "The ingest function was held back by its concurrency limit more often than the set number in 15 minutes.",
            watched.ingest_function.metric_throttles(period=fifteen, statistic="Sum"),
            threshold=settings["function_throttles"], periods=1)
        # Both figures carry dimensions with many values (provider and step;
        # step and tier), so one Metrics Insights query adds up every series of
        # the environment.
        def insights_sum(name: str, period: Duration, label: str) -> cloudwatch.MathExpression:
            return cloudwatch.MathExpression(
                expression=(
                    f"SELECT SUM(\"{name}\") FROM \"{metrics_namespace}\" "
                    f"WHERE Environment = '{metrics_environment}'"
                ),
                using_metrics={},
                period=period,
                label=label,
            )

        self._add("provider-throttles", ACT_THIS_WEEK,
            "Providers refused more calls for their rate limit than the set number in each 5 minutes, for 15 minutes.",
            insights_sum("provider.throttles", five, "provider throttles"),
            threshold=settings["provider_throttles"], periods=3)
        self._add("calls-at-cap", ACT_THIS_WEEK,
            "A model answer was stopped at its call's output cap in the last hour.",
            insights_sum("model.calls_at_cap", hour, "answers at the output cap"),
            threshold=0, periods=1)
        # Every run of the scheduled function in 15 minutes failed (three token reads).
        self._add("scheduled-function-errors", ACT_THIS_WEEK,
            "The scheduled function (token figure, pruning) failed three times in 15 minutes.",
            watched.scheduled_function.metric_errors(period=fifteen, statistic="Sum"),
            threshold=3, periods=1,
            comparison=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD)
        self._add("token-day-share", ACT_THIS_WEEK,
            "Today's weighted tokens passed the set share of the daily cap; new runs wait.",
            app_metric("WeightedTokensDay", "Maximum", five),
            threshold=token_day_config["daily_cap"] * token_day_config["alarm_share"], periods=1)
        self._add("token-day-stale", ACT_THIS_WEEK,
            "The day's token figure is more than 20 minutes old, so the guard lets runs through.",
            app_metric("TokenDayAgeSeconds", "Maximum", five),
            threshold=1200, periods=1,
            # A function that stops altogether publishes nothing: that is stale too.
            missing=cloudwatch.TreatMissingData.BREACHING)

        self._dashboard(watched, app_metric, alb, writer, token_day_config, name_prefix,
                        metrics_namespace, metrics_environment)

        # --- A container killed for memory (act now) ---
        # Any container of the cluster's tasks: the kernel's out-of-memory kill,
        # or exit code 137 (killed outright, also after the 120 s stop time).
        cluster_arn = Fn.join("", [
            "arn:", stack.partition, ":ecs:", stack.region, ":", stack.account,
            ":cluster/", watched.cluster_name,
        ])
        events.Rule(self, "ContainerOutOfMemoryRule",
            rule_name=prefixed(name_prefix, ALARM_NAME_START + "container-out-of-memory"),
            description=(
                "Act now: a container was killed for memory: "
                "runbook docs/runbooks/container-out-of-memory.md"
            ),
            event_pattern=events.EventPattern(
                source=["aws.ecs"],
                detail_type=["ECS Task State Change"],
                detail={
                    "clusterArn": [cluster_arn],
                    "lastStatus": ["STOPPED"],
                    "$or": [
                        {"containers": {"reason": [{"prefix": OUT_OF_MEMORY_REASON}]}},
                        {"containers": {"exitCode": [KILLED_EXIT_CODE]}},
                    ],
                },
            ),
            targets=[events_targets.SnsTopic(topic)] if notify_all_alarms else None,
        )

        # --- A failed deploy: every environment emails it ---
        # ECS rolled a service back (circuit breaker), or a stack update failed.
        cluster_services = Fn.join("", [
            "arn:", stack.partition, ":ecs:", stack.region, ":", stack.account,
            ":service/", watched.cluster_name, "/",
        ])
        stacks = Fn.join("", [
            "arn:", stack.partition, ":cloudformation:", stack.region, ":", stack.account,
            ":stack/", prefixed(name_prefix, "PaV3"),
        ])
        for rule_id, pattern in (
            ("EcsDeployFailedRule", events.EventPattern(
                source=["aws.ecs"],
                detail_type=["ECS Deployment State Change"],
                detail={"eventName": ["SERVICE_DEPLOYMENT_FAILED"]},
                resources=events.Match.prefix(cluster_services),
            )),
            ("StackDeployFailedRule", events.EventPattern(
                source=["aws.cloudformation"],
                detail_type=["CloudFormation Stack Status Change"],
                detail={"status-details": {"status": [
                    "CREATE_FAILED", "ROLLBACK_COMPLETE", "ROLLBACK_FAILED",
                    "UPDATE_FAILED", "UPDATE_ROLLBACK_COMPLETE", "UPDATE_ROLLBACK_FAILED",
                ]}},
                resources=events.Match.prefix(stacks),
            )),
        ):
            events.Rule(self, rule_id,
                rule_name=prefixed(name_prefix, ALARM_NAME_START + "deploy-failed-"
                                   + ("ecs" if rule_id.startswith("Ecs") else "stack")),
                description="A deploy failed or was rolled back: runbook docs/runbooks/deploy-failed.md",
                event_pattern=pattern,
                targets=[events_targets.SnsTopic(topic)],
            )

    def _add(self, slug: str, kind: str, description: str, metric: cloudwatch.IMetric, *,
             threshold: float, periods: int,
             comparison: cloudwatch.ComparisonOperator = cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
             missing: cloudwatch.TreatMissingData = cloudwatch.TreatMissingData.NOT_BREACHING) -> None:
        alarm = cloudwatch.Alarm(self, "".join(part.title() for part in slug.split("-")),
            alarm_name=prefixed(self._name_prefix, ALARM_NAME_START + slug),
            alarm_description=f"{kind.capitalize()}: {description} Runbook: docs/runbooks/{slug}.md",
            metric=metric,
            threshold=threshold,
            evaluation_periods=periods,
            comparison_operator=comparison,
            treat_missing_data=missing,
        )
        if self._notify:
            alarm.add_alarm_action(cloudwatch_actions.SnsAction(self._topic))
        self.alarms[slug] = (alarm, kind)

    def _dashboard(self, watched: Watched, app_metric, alb: dict, writer: dict,
                   token_day_config: dict, name_prefix: str, metrics_namespace: str,
                   metrics_environment: str) -> None:
        """One dashboard: what users feel first, then services, database, queue, tokens, calls."""
        five = Duration.minutes(5)
        minute = Duration.minutes(1)

        def search(name: str, statistic: str) -> cloudwatch.MathExpression:
            # One line per value of the metric's other dimensions (provider,
            # step, tier, capability, outcome), whichever it carries.
            return cloudwatch.MathExpression(
                expression=(
                    f"SEARCH('Namespace=\"{metrics_namespace}\" MetricName=\"{name}\" "
                    f"Environment=\"{metrics_environment}\"', '{statistic}', 300)"
                ),
                using_metrics={},
                period=five,
                # The line's own name (its dimension values), after the statistic.
                label=f"{statistic} ${{LABEL}}",
            )

        def searches(names: tuple[str, ...], statistic: str) -> list:
            return [search(name, statistic) for name in names]

        def search_percentiles(name: str) -> list:
            return [search(name, statistic) for statistic in ("p95", "p99")]

        def aws(namespace: str, name: str, statistic: str, label: str, **dimensions: str):
            return cloudwatch.Metric(namespace=namespace, metric_name=name,
                dimensions_map=dimensions, statistic=statistic, period=five, label=label)

        def graph(title: str, metrics: list, **kwargs) -> cloudwatch.GraphWidget:
            return cloudwatch.GraphWidget(title=title, left=metrics, width=8, height=6, **kwargs)

        def services(name: str, statistic: str) -> list:
            return [
                aws("AWS/ECS", name, statistic, service, ClusterName=watched.cluster_name, ServiceName=service)
                for service in watched.dashboard_service_names
            ]

        def percentiles(name: str) -> list:
            return [app_metric(name, statistic, five).with_(label=statistic) for statistic in ("p95", "p99")]

        cap = token_day_config["daily_cap"]
        dashboard = cloudwatch.Dashboard(self, "Dashboard",
            dashboard_name=prefixed(name_prefix, "policy-atlas-v3"),
            default_interval=Duration.hours(24),
        )
        dashboard.add_widgets(
            graph("API requests and server errors", [
                aws("AWS/ApplicationELB", "RequestCount", "Sum", "requests", **alb),
                aws("AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "Sum", "5xx", **alb),
            ]),
            graph("Runs finished, by outcome", [
                app_metric("RunsFinished", "Sum", Duration.hours(1), Outcome=outcome).with_(label=outcome)
                for outcome in OUTCOMES
            ], stacked=True),
            graph("Runs waiting, and runs per live worker", [
                app_metric("RunsWaiting", "Maximum", minute).with_(label="waiting"),
                app_metric("RunsPerLiveWorker", "Average", minute).with_(label="per live worker"),
            ]),
        )
        dashboard.add_widgets(
            graph("Queue wait (seconds)", percentiles("QueueWaitSeconds")),
            graph("Time to first event (seconds)", percentiles("TimeToFirstEventSeconds")),
            graph("Running tasks, by service", services("CPUUtilization", "SampleCount")),
        )
        dashboard.add_widgets(
            graph("Service processor (%)", services("CPUUtilization", "Average")),
            graph("Service memory (%)", services("MemoryUtilization", "Average")),
            graph("Database connections and processor", [
                aws("AWS/RDS", "DatabaseConnections", "Maximum", "connections", **writer),
            ], right=[aws("AWS/RDS", "CPUUtilization", "Average", "processor %", **writer)]),
        )
        dashboard.add_widgets(
            graph("Database free memory and swap (bytes)", [
                aws("AWS/RDS", "FreeableMemory", "Minimum", "free memory", **writer),
                aws("AWS/RDS", "SwapUsage", "Maximum", "swap", **writer),
            ]),
            graph("Ingest queue", [
                watched.ingest_queue.metric_approximate_number_of_messages_visible(
                    period=five, statistic="Maximum", label="waiting"),
            ], right=[watched.ingest_queue.metric_approximate_age_of_oldest_message(
                period=five, statistic="Maximum", label="oldest (s)")]),
            graph("Functions: errors and throttles", [
                watched.ingest_function.metric_errors(period=five, label="ingest errors"),
                watched.ingest_function.metric_throttles(period=five, label="ingest throttles"),
                watched.scheduled_function.metric_errors(period=five, label="scheduled errors"),
            ]),
        )
        dashboard.add_widgets(
            graph("Weighted tokens today (UTC)", [
                app_metric("WeightedTokensDay", "Maximum", five).with_(label="weighted tokens"),
            ], left_annotations=[
                cloudwatch.HorizontalAnnotation(value=cap, label="daily cap"),
                cloudwatch.HorizontalAnnotation(
                    value=cap * token_day_config["alarm_share"], label="new runs wait"),
            ]),
            graph("Token figure age (seconds)", [
                app_metric("TokenDayAgeSeconds", "Maximum", five).with_(label="age"),
            ], left_annotations=[cloudwatch.HorizontalAnnotation(value=1200, label="stale")]),
        )
        dashboard.add_widgets(
            graph("Runs started and resumed, by capability", searches(("RunsStarted", "RunsResumed"), "Sum")),
            graph("Runs running", [app_metric("RunsRunning", "Maximum", minute).with_(label="running")]),
            graph("Weighted tokens, by model tier", [search("WeightedTokens", "Sum")]),
        )
        dashboard.add_widgets(
            graph("Provider calls and errors, by provider and step",
                  searches(("provider.calls", "provider.errors"), "Sum")),
            graph("Provider throttles and retries, by provider and step",
                  searches(("provider.throttles", "provider.retries"), "Sum")),
            graph("Provider call time (seconds, p95 and p99)", search_percentiles("provider.call_seconds")),
        )
        dashboard.add_widgets(
            graph("Wait for a model tier's shared limit (seconds, p95 and p99)",
                  search_percentiles("model_limit.wait_seconds")),
            graph("Places of a tier's shared limit held in one process (largest)",
                  [search("model_limit.held", "Maximum")]),
            graph("Answers stopped at the output cap, by step and tier", [search("model.calls_at_cap", "Sum")]),
        )
        dashboard.add_widgets(
            graph("Wait for a pool place (seconds, p95 and p99)", search_percentiles("pool.wait_seconds")),
            graph("Pool places held, by step", [search("pool.held", "Maximum")]),
        )
