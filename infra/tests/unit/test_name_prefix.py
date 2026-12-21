"""The name prefix: empty leaves every fixed name as it was; a prefix renames them all."""
import re
from unittest.mock import patch

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.analytics_stack import PaV3AnalyticsStack
from infra.bedrock_identities_stack import BedrockIdentitiesStack
from infra.cert_stack import PaV3CertStack
from infra.database_stack import DatabaseStack
from infra.naming import check_name_prefix, prefixed
from infra.migrate_stack import PaV3MigrateStack
from infra.network_stack import NetworkStack
from infra.policy_atlas_stack import PolicyAtlasStack
from tests.unit.test_synth import (
    WRITER_MAX_CONNECTIONS,
    ANALYTICS_ALLOWLIST_SIZE,
    CDK_CONTEXT,
    CERT_ENV,
    DB_CONFIG,
    DUMMY_IMAGE,
    ENV,
    ENV_NAME,
    METABASE_CONFIG,
    NETWORK_CONFIG,
    OPS_ALLOWLIST_SIZE,
    PA_CONFIG,
    TEMPLATES,
    _stub_backend_image_asset,
)

FIXED_NAME = re.compile(r"policy[-_]atlas[-_]v3|pa-v3")
NAME_KEYS = {
    "Name", "DBClusterIdentifier", "DBInstanceIdentifier", "ClusterName", "ServiceName",
    "Family", "LogGroupName", "QueueName", "FunctionName", "AlarmName", "TopicName",
    "BudgetName", "MonitorName", "SubscriptionName", "UserName", "BucketName", "SecretName",
}
# Every fixed name in the staging templates, as it was before the prefix existed.
# With name_prefix "" (staging and production) these names must not change; a new
# resource only adds its own.
STAGING_FIXED_NAMES = sorted([
    "/policy_atlas_v3/scheduled",
    "policy-atlas-v3-api-5xx-rate",
    "policy-atlas-v3-api-no-tasks",
    "policy-atlas-v3-api-memory",
    "policy-atlas-v3-at-worker-limit",
    "policy-atlas-v3-calls-at-cap",
    "policy-atlas-v3-container-out-of-memory",
    "policy-atlas-v3-provider-throttles",
    "policy-atlas-v3-worker-memory",
    "policy-atlas-v3-worker-no-tasks",
    "policy-atlas-v3-db-connections",
    "policy-atlas-v3-db-cpu",
    "policy-atlas-v3-db-free-memory",
    "policy-atlas-v3-db-swap",
    "policy-atlas-v3-deploy-failed-ecs",
    "policy-atlas-v3-deploy-failed-stack",
    "policy-atlas-v3-first-event-p95",
    "policy-atlas-v3-ingest-function-errors",
    "policy-atlas-v3-ingest-function-throttles",
    "policy-atlas-v3-ingest-queue-age",
    "policy-atlas-v3-queue-wait-p95",
    "policy-atlas-v3-runs-failed-rate",
    "policy-atlas-v3-runs-waiting",
    "policy-atlas-v3-scheduled",
    "policy-atlas-v3-scheduled-function-errors",
    "policy-atlas-v3-token-day-share",
    "policy-atlas-v3-token-day-stale",
    "/aws/rds/cluster/policy-atlas-v3-db-cluster/postgresql",
    "/policy_atlas_v3/alerts/email",
    "/policy_atlas_v3/alerts/topic_arn",
    "/policy_atlas_v3/application",
    "/policy_atlas_v3/auth/client_id",
    "/policy_atlas_v3/auth/hosted_domain",
    "/policy_atlas_v3/auth/issuer",
    "/policy_atlas_v3/auth/jwks_url",
    "/policy_atlas_v3/auth/user_pool_id",
    "/policy_atlas_v3/db/secret_name",
    "/policy_atlas_v3/db/security_group_id",
    "/policy_atlas_v3/deploy/cluster_arn",
    "/policy_atlas_v3/deploy/distribution_id",
    "/policy_atlas_v3/deploy/fonts_bucket_name",
    "/policy_atlas_v3/deploy/frontend_bucket_name",
    "/policy_atlas_v3/deploy/migration_sg_id",
    "/policy_atlas_v3/deploy/migrate_task_def_arn",
    "/policy_atlas_v3/deploy/ops_db_secret_arn",
    "/policy_atlas_v3/deploy/ops_domain",
    "/policy_atlas_v3/deploy/ops_service_name",
    "/policy_atlas_v3/deploy/ops_target_group_arn",
    "/policy_atlas_v3/deploy/private_subnet_ids",
    "/policy_atlas_v3/ingest",
    "/policy_atlas_v3/metabase/allowed_cidrs",
    "/policy_atlas_v3/metabase/staging",
    "/policy_atlas_v3/network/fck_nat_sg_id",
    "/policy_atlas_v3/ops/allowed_cidrs",
    "/policy_atlas_v3/shared_alb/arn",
    "/policy_atlas_v3/shared_alb/canonical_hosted_zone_id",
    "/policy_atlas_v3/shared_alb/dns_name",
    "/policy_atlas_v3/shared_alb/https_listener_arn",
    "/policy_atlas_v3/shared_alb/security_group_id",
    "/policy_atlas_v3/vpc_id",
    "aws-waf-logs-policy-atlas-v3",
    "pa-v3-alb",
    "pa-v3-api-tg",
    "pa-v3-metabase-staging",
    "pa-v3-ops-tg",
    "policy-atlas-v3-alarms",
    "policy-atlas-v3-anomalies",
    "policy-atlas-v3-api",
    "policy-atlas-v3-api-service",
    "policy-atlas-v3-cluster",
    "policy-atlas-v3-db-cluster",
    "policy-atlas-v3-db-writer",
    "policy-atlas-v3-db-writer-surplus-credits",
    "policy-atlas-v3-ingest",
    "policy-atlas-v3-ingest-dlq",
    "policy-atlas-v3-ingest-dlq-depth",
    "policy-atlas-v3-metabase-staging",
    "policy-atlas-v3-migrate",
    "policy-atlas-v3-monthly",
    "policy-atlas-v3-nat-network-out",
    "policy-atlas-v3-ops",
    "policy-atlas-v3-ops-service",
    "policy-atlas-v3-security-headers",
    "policy-atlas-v3-services",
    "policy-atlas-v3-staging-uploads",
    "policy-atlas-v3-vpc-staging",
    "policy-atlas-v3-worker",
    "policy-atlas-v3-worker-service",
    "policy_atlas_v3/ops_db",
])


def _walk(node, found: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in NAME_KEYS and isinstance(value, str) and FIXED_NAME.search(value):
                found.add(value)
            walk_tag = key == "Tags" and isinstance(value, list)
            for tag in value if walk_tag else []:
                if isinstance(tag, dict) and tag.get("Key") == "Name" and FIXED_NAME.search(str(tag.get("Value"))):
                    found.add(tag["Value"])
            _walk(value, found)
    elif isinstance(node, list):
        for item in node:
            _walk(item, found)


def _fixed_names(templates) -> set[str]:
    found: set[str] = set()
    for template in templates:
        _walk(template["Resources"], found)
        for parameter in template.get("Parameters", {}).values():
            default = parameter.get("Default")
            if isinstance(default, str) and FIXED_NAME.search(default):
                found.add(default)
    return found


def _config_strings(node) -> set[str]:
    if isinstance(node, str):
        return {node}
    values = node.values() if isinstance(node, dict) else node if isinstance(node, list) else []
    return set().union(*(_config_strings(value) for value in values)) if values else set()


def _prefixed_templates(name_prefix: str) -> list[dict]:
    app = cdk.App(context={**CDK_CONTEXT, "aws:cdk:bundling-stacks": []})
    network = NetworkStack(
        app, "Network", network_config=NETWORK_CONFIG, env=ENV, aws_region="eu-west-2",
        env_name=ENV_NAME, name_prefix=name_prefix,
    )
    database = DatabaseStack(
        app, "Database", db_config=DB_CONFIG, env=ENV, env_name=ENV_NAME,
        ssm_connectivity=network.ssm_connectivity, notify_all_alarms=True, name_prefix=name_prefix,
    )
    certificates = PaV3CertStack(
        app, "Certificates", network_config=NETWORK_CONFIG,
        auth_domain=PA_CONFIG["policy_atlas_config"]["sign_in"]["domain"],
        env=CERT_ENV, cross_region_references=True,
    )
    with patch("aws_cdk.aws_ecs.ContainerImage.from_asset", return_value=DUMMY_IMAGE), patch(
        "aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset
    ):
        application = PolicyAtlasStack(
            app, "Application", pa_config=PA_CONFIG, certificate=certificates.certificate,
            auth_certificate=certificates.auth_certificate, cross_region_references=True,
            env=ENV, env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS, ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            metabase_host="metabase.example", name_prefix=name_prefix,
        )
        migrate = PaV3MigrateStack(app, "Migrate", env=ENV, name_prefix=name_prefix)
    analytics = PaV3AnalyticsStack(
        app, "Analytics", metabase_config=METABASE_CONFIG, env=ENV, env_name=ENV_NAME,
        allowlist_size=ANALYTICS_ALLOWLIST_SIZE, name_prefix=name_prefix,
    )
    identities = BedrockIdentitiesStack(
        app, "Identities", identities_config=PA_CONFIG["bedrock_identities"], env=ENV,
        name_prefix=name_prefix,
    )
    return [
        Template.from_stack(stack).to_json()
        for stack in (network, database, application, migrate, analytics, identities)
    ]


def test_staging_and_production_leave_the_prefix_empty():
    from tests.unit.test_synth import _load_environments

    for environment in _load_environments("pa_config.json").values():
        assert environment["name_prefix"] == ""


def test_with_no_prefix_every_fixed_name_is_unchanged():
    assert sorted(_fixed_names(TEMPLATES.values())) == STAGING_FIXED_NAMES


def test_a_prefix_renames_every_fixed_name_and_collides_with_none():
    templates = _prefixed_templates("load")
    names = _fixed_names(templates)
    # Values that come from config (the hand-made parameters, the uploads
    # bucket) are the copy's own config block's to change.
    from_config = _config_strings(PA_CONFIG) | _config_strings(NETWORK_CONFIG) | _config_strings(METABASE_CONFIG)
    not_prefixed = {
        name for name in names - from_config
        if not (name.startswith(("load-", "/load/", "aws-waf-logs-load-"))
                or name.startswith("/aws/rds/cluster/load-"))
    }
    assert not not_prefixed
    assert not (names - from_config) & set(STAGING_FIXED_NAMES)
    users = [
        resource["Properties"]["UserName"]
        for resource in templates[-1]["Resources"].values()
        if resource["Type"] == "AWS::IAM::User"
    ]
    assert users and all(user.startswith("load-") for user in users)


def test_prefix_rules():
    assert prefixed("", "pa-v3-alb") == "pa-v3-alb"
    assert prefixed("load", "pa-v3-alb") == "load-pa-v3-alb"
    assert prefixed("load", "/policy_atlas_v3/vpc_id") == "/load/policy_atlas_v3/vpc_id"
    # The longest fixed load balancer or target group name stays within 32 characters.
    assert len(prefixed("abcdefgh", "pa-v3-metabase-staging")) <= 32
    for bad in ("Load", "load-1", "toolongprefix", "1load"):
        with pytest.raises(ValueError):
            check_name_prefix(bad)


def test_a_prefix_that_the_fixed_names_begin_with_is_refused():
    # "policy-atlas-v3-db-cluster" would read as the copy "policy"'s cluster.
    for bad in ("policy", "pa"):
        with pytest.raises(ValueError, match="begin with"):
            check_name_prefix(bad)
