"""The scheduled function: two small jobs that run on a timer.

In plain words: one Lambda function (the backend container image, started with
another command, as the ingest function is) that EventBridge Scheduler, AWS's
timer service, calls with one of two jobs:

* ``{"job": "token_day"}`` every 5 minutes. It adds up the account's Bedrock
  token metrics for the current day (in UTC, Coordinated Universal Time),
  weighted as the daily cap counts them, writes the figure to the database's
  ``token_day`` row and publishes it as a metric. The run queue reads the row
  to hold new runs back near the cap.
* ``{"job": "prune_snapshots"}`` once a day. It deletes stored full texts
  that no task has linked to for 90 days (the backend's
  ``policy_atlas/ops/prune_snapshots.py``, which can also be run by hand).

The function reaches the database the way the ingest function does: its own
security group, the database secret's ARN in its environment and the right to
read that secret.
"""

from aws_cdk import (
    Duration,
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_scheduler as scheduler,
    aws_scheduler_targets as scheduler_targets,
    aws_secretsmanager as secretsmanager,
)
from aws_cdk import TimeZone
from constructs import Construct

from infra.naming import prefixed

FUNCTION_NAME = "policy-atlas-v3-scheduled"
LOG_GROUP_NAME = "/policy_atlas_v3/scheduled"
HANDLER_COMMAND = ["python", "-m", "awslambdaric", "policy_atlas.ops.scheduled.handler"]
# The pruning walks the document store in batches; the token sum takes seconds.
FUNCTION_TIMEOUT = Duration.minutes(15)
FUNCTION_MEMORY_MB = 1024
TOKEN_DAY_EVERY = Duration.minutes(5)


class ScheduledJobs(Construct):
    """The scheduled function, its security group, log group and two schedules.

    Attributes:
        function: The scheduled Lambda function.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        vpc: ec2.IVpc,
        image_asset: ecr_assets.DockerImageAsset,
        db_secret: secretsmanager.ISecret,
        db_security_group: ec2.ISecurityGroup,
        metrics_namespace: str,
        metrics_environment: str,
        name_prefix: str = "",
    ) -> None:
        """Build the function and its schedules.

        Args:
            scope: The app stack.
            id: Construct id.
            vpc: The environment's network.
            image_asset: The backend image (one build for every consumer).
            db_secret: The database secret; the function gets its ARN and may read it.
            db_security_group: The database's security group, which admits the function.
            metrics_namespace: Where the function publishes its metrics.
            metrics_environment: The value of their ``Environment`` dimension.
            name_prefix: The environment's name prefix (infra/naming.py).
        """
        super().__init__(scope, id)

        # Outbound only: 443 for AWS's own services (through the NAT) and 5432
        # to the database group. Nothing connects in.
        security_group = ec2.SecurityGroup(self, "SecurityGroup",
            vpc=vpc,
            description="Policy Atlas scheduled function",
            allow_all_outbound=False,
        )
        security_group.add_egress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(443),
            "Allow the Policy Atlas scheduled function to reach AWS services")
        security_group.add_egress_rule(db_security_group, ec2.Port.tcp(5432),
            "Allow the Policy Atlas scheduled function to connect to RDS")
        db_security_group.add_ingress_rule(security_group, ec2.Port.tcp(5432),
            "Allow the Policy Atlas scheduled function to connect to RDS")

        self.function = lambda_.DockerImageFunction(self, "Function",
            function_name=prefixed(name_prefix, FUNCTION_NAME),
            code=lambda_.DockerImageCode.from_ecr(
                image_asset.repository,
                tag_or_digest=image_asset.image_tag,
                cmd=HANDLER_COMMAND,
            ),
            architecture=lambda_.Architecture.X86_64,
            memory_size=FUNCTION_MEMORY_MB,
            timeout=FUNCTION_TIMEOUT,
            # A failed run is not retried: the next 5-minute run, or tomorrow's
            # pruning, does the same work again.
            retry_attempts=0,
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
            security_groups=[security_group],
            log_group=logs.LogGroup(self, "LogGroup",
                log_group_name=prefixed(name_prefix, LOG_GROUP_NAME),
                retention=logs.RetentionDays.ONE_MONTH,
            ),
            environment={
                # The ARN only: the function fetches the secret at cold start.
                "POLICY_ATLAS_DB_SECRET_ARN": db_secret.secret_arn,
                # Its metrics go out as Embedded Metric Format log lines.
                "METRICS_NAMESPACE": metrics_namespace,
                "METRICS_ENVIRONMENT": metrics_environment,
                "LOG_FORMAT": "json",
            },
        )
        db_secret.grant_read(self.function)
        # Reading the account's Bedrock token metrics; CloudWatch's read call
        # cannot be narrowed to one namespace.
        self.function.add_to_role_policy(iam.PolicyStatement(
            actions=["cloudwatch:GetMetricData"],
            resources=["*"],
        ))

        for schedule_id, job, expression in (
            ("TokenDaySchedule", "token_day", scheduler.ScheduleExpression.rate(TOKEN_DAY_EVERY)),
            ("PruneSnapshotsSchedule", "prune_snapshots", scheduler.ScheduleExpression.cron(
                hour="3", minute="30", time_zone=TimeZone.EUROPE_LONDON)),
        ):
            scheduler.Schedule(self, schedule_id,
                schedule=expression,
                description=f"Policy Atlas scheduled function: {job}",
                target=scheduler_targets.LambdaInvoke(self.function,
                    input=scheduler.ScheduleTargetInput.from_object({"job": job}),
                    retry_attempts=0,
                ),
            )
