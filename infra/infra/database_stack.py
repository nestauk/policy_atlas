# Core database stack. Deploys the following resources:
# * RDS Aurora Provisioned Cluster
# This also takes the following extra steps:
# * Creates a Secrets Manager secret to hold the database credentials
# * Stores the database security group ID in SSM Parameter Store for later use
from aws_cdk import (
    Stack,
    Duration,
    RemovalPolicy,
    aws_rds as rds,
    aws_ec2 as ec2,
    aws_ssm as ssm,
    aws_lambda as _lambda,
    aws_logs as logs,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cloudwatch_actions,
    triggers,
)

from .components.alerts import import_alarm_topic
from .components.nesta_db_jumpbox import NestaDBJumpbox
from .components.nesta_ssm_endpoints import SsmConnectivity
from .naming import CLUSTER_IDENTIFIER, prefixed

WRITER_INSTANCE_IDENTIFIER = "policy-atlas-v3-db-writer"
# Our own parameter group for the writer: log every lock wait longer than
# deadlock_timeout (1 s). Both are instance-level settings in Aurora PostgreSQL.
WRITER_PARAMETERS = {"log_lock_waits": "1", "deadlock_timeout": "1000"}
# Aurora runs a burstable (t3, t4g) writer in Unlimited mode: when its CPU
# credits run out it is not slowed, it is billed for the surplus credits it
# spends. So the alarm is a cost signal: any surplus credit charged in an hour.
WRITER_SURPLUS_CREDITS_ALARM = "policy-atlas-v3-db-writer-surplus-credits"


class DatabaseStack(Stack):
    def __init__(self, scope: Stack, id: str,
                 db_config: dict, env_name: str,
                 ssm_connectivity: SsmConnectivity,
                 notify_all_alarms: bool = False, name_prefix: str = "", **kwargs) -> None:
        super().__init__(scope, id, **kwargs)

        # LH 08/05/2026: As per PR 172, removed the vpc_id lookup and instead look up the VPC directly.
        # There were dependency problems with the lookup ID step via SSM.
        cluster_identifier = prefixed(name_prefix, CLUSTER_IDENTIFIER)
        writer_identifier = prefixed(name_prefix, WRITER_INSTANCE_IDENTIFIER)

        vpc = ec2.Vpc.from_lookup(self, "VPC", region=db_config['aws_region'],
            vpc_name=prefixed(name_prefix, "policy-atlas-v3-vpc-" + env_name))

        # Create a security group for the RDS cluster.
        db_security_group = ec2.SecurityGroup(self, "DBSecurityGroup",
            vpc=vpc,
            description="Security group for PA DB cluster",
            allow_all_outbound=True
        )

        if db_config["readers"] == 0:
            readers = None
        else:
            readers = []
            for _ in range(db_config["readers"]):
                readers.append(
                    rds.ClusterInstance.provisioned(
                        "PolicyAtlasDBReaderInstance" + str(_),
                        instance_type=ec2.InstanceType(db_config["reader_instance_size"]),
                        instance_identifier=prefixed(name_prefix, f"policy-atlas-v3-db-reader-{_}"),
                    )
                )

        # The writer's class is per environment (db_config.json). Changing the
        # class, or the parameter group the first time, restarts the writer.
        writer = rds.ClusterInstance.provisioned(
            "PolicyAtlasDBWriterInstance",
            instance_type=ec2.InstanceType(db_config["writer_instance_size"]),
            instance_identifier=writer_identifier,
            parameters=WRITER_PARAMETERS,
        )

        # Made here, with a retention period, before the cluster sends its
        # Postgres log to it; cloudwatch_logs_retention would add a helper Lambda.
        postgres_log_group = logs.LogGroup(self, "PostgresLogGroup",
            log_group_name=f"/aws/rds/cluster/{cluster_identifier}/postgresql",
            retention=logs.RetentionDays.ONE_MONTH,
        )

        # Create the RDS Aurora cluster.
        cluster = rds.DatabaseCluster(self, "PolicyAtlasDBCluster",
            engine=rds.DatabaseClusterEngine.aurora_postgres(
                version=rds.AuroraPostgresEngineVersion.VER_17_9),
            writer=writer,
            readers=readers,
            default_database_name="policy_atlas_db",
            credentials=rds.Credentials.from_generated_secret("dbadmin"),
            removal_policy=RemovalPolicy.SNAPSHOT,
            # Review-stack hardening (026 step 7): encryption at rest, delete
            # guard, backups (retention days from db_config.json). NB StorageEncrypted cannot be toggled in
            # place, and the pinned cluster/instance identifiers mean
            # CloudFormation cannot swap in a replacement either (the
            # create-before-delete collides on the name — the update FAILS).
            # Apply via the one-time destroy→redeploy in DEPLOYMENT.md § 4,
            # scheduled while the DB holds smoke data only.
            storage_encrypted=True,
            deletion_protection=True,
            backup=rds.BackupProps(retention=Duration.days(db_config["backup_retention_days"])),
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
            cluster_identifier=cluster_identifier,
            security_groups=[db_security_group],
            cloudwatch_logs_exports=["postgresql"],
        )
        cluster.node.add_dependency(postgres_log_group)

        # --- Load secret Lambda (writes db_connection_string into the RDS secret) ---
        load_secret_function = _lambda.Function(self, "LoadSecretFunction",
            runtime=_lambda.Runtime.PYTHON_3_12,
            handler="load_secret.load_secret",
            code=_lambda.Code.from_asset("infra/deploy_functions/load_secret"),
            environment={
                "SECRET_NAME": cluster.secret.secret_name
            }
        )

        cluster.secret.grant_read(load_secret_function)
        cluster.secret.grant_write(load_secret_function)

        # --- Triggers: ordering ---
        # LoadSecretTrigger runs after the cluster. There are no task definitions
        # left in this stack for it to execute before.

        triggers.Trigger(self, "LoadSecretTrigger",
            handler=load_secret_function,
            execute_after=[cluster],
        )

        # --- Migration security group ---
        migration_sg = ec2.SecurityGroup(self, "MigrationLambdaSG",
            vpc=vpc,
            description="Security group for DB migration Lambda",
            allow_all_outbound=True
        )

        db_security_group.add_ingress_rule(
            peer=migration_sg,
            connection=ec2.Port.tcp(5432),
            description="Allow migration Lambda to connect to RDS"
        )

        # Provide IAM-gated database access without public ingress.
        NestaDBJumpbox(self, "NestaDBJumpbox",
            vpc=vpc,
            ssm_connectivity=ssm_connectivity,
            db_cluster=cluster,
            remote_mode=True,
            local_mode=False,
            db_port=5432,
            local_port=15432,
        )

        # Emails only where every alarm notifies (production). A writer of a
        # class with no credits publishes no figure, and the alarm stays quiet.
        surplus_credits_alarm = cloudwatch.Alarm(self, "WriterSurplusCreditsAlarm",
            alarm_name=prefixed(name_prefix, WRITER_SURPLUS_CREDITS_ALARM),
            alarm_description=(
                "Act this week: the Aurora writer was billed for surplus CPU credits in the "
                "last hour: it has run above its baseline for longer than its credits last. "
                "Runbook: docs/runbooks/db-writer-surplus-credits.md"
            ),
            metric=cloudwatch.Metric(
                namespace="AWS/RDS",
                metric_name="CPUSurplusCreditsCharged",
                dimensions_map={"DBInstanceIdentifier": writer_identifier},
                statistic="Sum",
                period=Duration.hours(1),
            ),
            threshold=0,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        if notify_all_alarms:
            surplus_credits_alarm.add_alarm_action(cloudwatch_actions.SnsAction(import_alarm_topic(self, name_prefix)))

        # --- SSM parameter exports ---

        ssm.StringParameter(self, "DBSecurityGroupParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/db/security_group_id"),
            string_value=db_security_group.security_group_id
        )

        ssm.StringParameter(self, "DBSecretNameParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/db/secret_name"),
            string_value=cluster.secret.secret_name
        )

        # The migration SG lives here (this stack owns it); PolicyAtlasStack
        # (B.3) reads it to attach to the one-shot ECS Alembic migration task.
        ssm.StringParameter(self, "MigrationSGParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/migration_sg_id"),
            string_value=migration_sg.security_group_id
        )
