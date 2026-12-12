"""The migration stack: only the task definition that changes the database schema.

It is its own stack so a deploy can put the new image's migration in place and
run it before CloudFormation changes the services (scripts/deploy.sh). The same
task definition runs the deploy's other one-off commands (the path check, the
deploy stop, the take-over and the ops login check) with another command.

Values from other stacks come from Parameter Store, never from a cross-stack
reference: the database secret's name (database stack), the ops login secret
(app stack) and the shared log group's fixed name.
"""
from aws_cdk import (
    Stack,
    aws_ecr_assets as ecr_assets,
    aws_ecs as ecs,
    aws_iam as iam,
    aws_logs as logs,
    aws_secretsmanager as secretsmanager,
    aws_ssm as ssm,
)
from constructs import Construct

from infra.naming import prefixed

#: Where deploy.sh finds the task definition.
MIGRATE_TASK_DEF_PARAMETER = "/policy_atlas_v3/deploy/migrate_task_def_arn"


class PaV3MigrateStack(Stack):
    """The one-off migration task definition, deployed before the app stack.

    Args:
        scope: The CDK app.
        construct_id: The stack id.
        release: The release number the image carries (``RELEASE``).
        name_prefix: The environment's name prefix ("" for staging and production).
        lease_seconds: ``backend.limits.lease_seconds`` when config sets it; the
            deploy stop reads it (``LEASE_SECONDS``) to tell a live worker's run.
        **kwargs: Passed to ``Stack``.
    """

    def __init__(self, scope: Construct, construct_id: str, release: str = "0",
                 name_prefix: str = "", lease_seconds: float | None = None,
                 **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        db_secret = secretsmanager.Secret.from_secret_name_v2(self, "DBSecret",
            secret_name=ssm.StringParameter.value_for_string_parameter(
                self, prefixed(name_prefix, "/policy_atlas_v3/db/secret_name")),
        )
        ops_db_secret_arn = ssm.StringParameter.value_for_string_parameter(
            self, prefixed(name_prefix, "/policy_atlas_v3/deploy/ops_db_secret_arn"))
        log_group = logs.LogGroup.from_log_group_name(self, "ApplicationLogGroup",
            prefixed(name_prefix, "/policy_atlas_v3/application"))

        # The same build as the app stack's (same directory and build argument),
        # so the asset is built and pushed once.
        image = ecs.ContainerImage.from_docker_image_asset(ecr_assets.DockerImageAsset(
            self, "BackendImageAsset",
            directory="../backend",
            platform=ecr_assets.Platform.LINUX_AMD64,
            build_args={"RELEASE": release},
        ))

        migration_task_def = ecs.FargateTaskDefinition(
            self, "PolicyAtlasMigrationTaskDef",
            cpu=512,
            memory_limit_mib=1024,
            family=prefixed(name_prefix, "policy-atlas-v3-migrate"),
        )
        migration_task_def.add_container("policy-atlas-migration-container",
            image=image,
            # The login sync is idempotent and re-asserts the previous state on
            # failure, so it never fails the task after a committed migration:
            # a public outage must not follow an ops-only step.
            # deploy.sh checks the secret before starting ops.
            command=["sh", "-c", "alembic upgrade head && (python -m policy_atlas.ops.db_role sync || echo 'WARN: ops login sync failed; the ops service keeps its previous login')"],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="Migrate", log_group=log_group),
            environment={
                "OPS_DB_SECRET_ARN": ops_db_secret_arn,
                **({"LEASE_SECONDS": str(lease_seconds)} if lease_seconds is not None else {}),
            },
            secrets={
                "DATABASE_URL": ecs.Secret.from_secrets_manager(
                    db_secret, field="db_connection_string"
                ),
            },
        )
        migration_task_def.task_role.add_to_principal_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"],
            resources=[ops_db_secret_arn],
        ))

        ssm.StringParameter(self, "MigrateTaskDefArnParameter",
            parameter_name=prefixed(name_prefix, MIGRATE_TASK_DEF_PARAMETER),
            string_value=migration_task_def.task_definition_arn,
        )
