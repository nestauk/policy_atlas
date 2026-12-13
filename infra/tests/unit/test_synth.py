"""Synthesized-template assertions for Policy Atlas infrastructure resources.

The stacks are synthesized once at module import.  The harness deliberately
disables CDK bundling and substitutes the pending backend image asset so these
tests require neither AWS credentials nor a Docker daemon.  The backend image
asset stays a real ``DockerImageAsset`` (the API, migration and ingest function
must share it), pointed at a one-line stub Dockerfile instead of ``../backend``.
"""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import aws_cdk as cdk
import pytest
from aws_cdk import Environment, aws_ec2 as ec2, aws_ecr_assets as ecr_assets, aws_ecs as ecs, aws_rds as rds
from aws_cdk.assertions import Template

from infra.components.nesta_db_jumpbox import NestaDBJumpbox
from infra.components.nesta_ssm_endpoints import (
    SsmConnectivity,
    SsmConnectivityMode,
    SsmVpcEndpoints,
)
from infra.app_tags import REQUIRED_TAGS, tag_app
from infra.database_stack import DatabaseStack
from infra.cert_stack import PaV3CertStack
import infra.cognito_auth as cognito_auth
from infra.cognito_auth import CognitoAuth
from infra.analytics_stack import PaV3AnalyticsStack
from infra.migrate_stack import PaV3MigrateStack
from infra.network_stack import NetworkStack
from infra.policy_atlas_stack import PolicyAtlasStack

INFRA_ROOT = Path(__file__).resolve().parents[2]
DUMMY_ACCOUNT = "111111111111"
ENV_NAME = "staging"
VPC_NAME = "policy-atlas-v3-vpc-staging"
SSM_PREFIX = "/policy_atlas_v3/"

# Mirrors port-map.md's namespacing table for the stacks implemented so far.
NAMESPACING_CASES = (
    ("VPC name", VPC_NAME, ("network",)),
    ("ALB", "pa-v3-alb", ("network",)),
    ("Target group", "pa-v3-api-tg", ("app",)),
    ("Aurora cluster id", "policy-atlas-v3-db-cluster", ("database",)),
    ("Aurora writer instance id", "policy-atlas-v3-db-writer", ("database",)),
    ("ECS cluster", "policy-atlas-v3-cluster", ("app",)),
    ("ECS service", "policy-atlas-v3-api-service", ("app",)),
    ("API task family", "policy-atlas-v3-api", ("app",)),
    ("Log group", "/policy_atlas_v3/application", ("app",)),
    ("WAF log group", "aws-waf-logs-policy-atlas-v3", ("app",)),
    ("Domain", "v3.policyatlas.uk", ("network", "app")),
    ("Hosted UI prefix", "policy-atlas-v3", ("app",)),
    ("Metabase target group", "pa-v3-metabase-staging", ("analytics",)),
    ("Metabase service", "policy-atlas-v3-metabase-staging", ("analytics",)),
    ("Metabase log group", "/policy_atlas_v3/metabase/staging", ("analytics",)),
    ("Metabase domain", "metabase.v3.policyatlas.uk", ("analytics",)),
)


def _load_config(filename: str) -> dict:
    with open(INFRA_ROOT / filename) as config_file:
        return json.load(config_file)[ENV_NAME]


def _load_environments(filename: str) -> dict:
    with open(INFRA_ROOT / filename) as config_file:
        return json.load(config_file)


def _resources(template: dict, resource_type: str) -> list[tuple[str, dict]]:
    return [
        (logical_id, resource)
        for logical_id, resource in template["Resources"].items()
        if resource["Type"] == resource_type
    ]


def _service(template: dict, service_name: str) -> dict:
    """The ECS service named ``service_name``."""
    return next(
        resource
        for _, resource in _resources(template, "AWS::ECS::Service")
        if resource["Properties"]["ServiceName"] == service_name
    )


def _task_definition_by_family(template: dict, family: str) -> dict:
    """The ECS task definition of ``family``."""
    return next(
        resource
        for _, resource in _resources(template, "AWS::ECS::TaskDefinition")
        if resource["Properties"]["Family"] == family
    )


def _port_5432_ingress(template: dict) -> list[dict]:
    return [
        resource["Properties"]
        for _, resource in _resources(template, "AWS::EC2::SecurityGroupIngress")
        if resource["Properties"].get("FromPort") == 5432
        and resource["Properties"].get("ToPort") == 5432
    ]


# Values for the optional run-queue settings (backend.limits), set only in the
# worker-service test config; the committed config sets none of them.
RUN_QUEUE_SETTINGS = {
    "lease_seconds": 61, "heartbeat_seconds": 11, "claim_scan_seconds": 16,
    "claim_streak_seconds": 91, "run_ceiling": 30, "step_end_write_wait_seconds": 901,
}


# Keep this setup at module scope: CDK synth is expensive and all tests below
# reuse the same immutable template dictionaries.
os.environ["CDK_DEFAULT_ACCOUNT"] = DUMMY_ACCOUNT
os.environ["JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION"] = "1"
NETWORK_CONFIG = _load_config("network_config.json")
DB_CONFIG = _load_config("db_config.json")
WRITER_MAX_CONNECTIONS = DB_CONFIG["writer_max_connections"]
PA_CONFIG = _load_config("pa_config.json")
METABASE_CONFIG = _load_config("metabase_config.json")
# Five CIDRs exercise the split: one full rule of four and a second rule of one.
ANALYTICS_ALLOWLIST_SIZE = 5
OPS_ALLOWLIST_SIZE = 5
# The cdk.json flag that makes the sign-in address record point straight at the Cognito
# custom domain (no helper Lambda), as a real deploy does. Only this flag: the rest of
# cdk.json's context would change templates other tests pin.
SIGN_IN_ALIAS_FLAG = "@aws-cdk/aws-route53-targets:userPoolDomainNameMethodWithoutCustomResource"
CDK_CONTEXT = {SIGN_IN_ALIAS_FLAG: _load_environments("cdk.json")["context"][SIGN_IN_ALIAS_FLAG]}
APP = cdk.App(context={**CDK_CONTEXT, "aws:cdk:bundling-stacks": []})
# As infra/app.py tags its app root.
tag_app(APP, PA_CONFIG["tags"])
ENV = Environment(account=DUMMY_ACCOUNT, region=NETWORK_CONFIG["aws_region"])
CERT_ENV = Environment(account=DUMMY_ACCOUNT, region="us-east-1")
NETWORK_STACK = NetworkStack(
    APP,
    "PaV3NetworkStack",
    network_config=NETWORK_CONFIG,
    env=ENV,
    aws_region=NETWORK_CONFIG["aws_region"],
    env_name=ENV_NAME,
)
DATABASE_STACK = DatabaseStack(
    APP,
    "PaV3DatabaseStack",
    db_config=DB_CONFIG,
    env=ENV,
    env_name=ENV_NAME,
    ssm_connectivity=NETWORK_STACK.ssm_connectivity,
)
CERT_STACK = PaV3CertStack(
    APP,
    "PaV3CertStack",
    network_config=NETWORK_CONFIG,
    env=CERT_ENV,
    cross_region_references=True,
)
# Each config names our own sign-in address (ADR 0049), which needs its
# certificate; CERT_STACK stays without one, as the saved sign-in baseline expects.
AUTH_CERT_STACK = PaV3CertStack(
    APP,
    "PaV3CertStackAuth",
    network_config=NETWORK_CONFIG,
    auth_domain=PA_CONFIG["policy_atlas_config"]["sign_in"]["domain"],
    env=CERT_ENV,
    cross_region_references=True,
)
DUMMY_IMAGE = ecs.ContainerImage.from_registry(
    "public.ecr.aws/docker/library/nginx:stable"
)
# Synth only hashes and copies an image asset's directory (nothing is built),
# but ../backend is large; a stub directory keeps the asset real and synth fast.
STUB_IMAGE_DIR = tempfile.mkdtemp(prefix="pa-infra-stub-image-")
Path(STUB_IMAGE_DIR, "Dockerfile").write_text("FROM scratch\n")
_REAL_DOCKER_IMAGE_ASSET = ecr_assets.DockerImageAsset
BACKEND_IMAGE_ASSET_CALLS: list[dict] = []


def _stub_backend_image_asset(scope, construct_id, **kwargs):
    BACKEND_IMAGE_ASSET_CALLS.append(kwargs)
    return _REAL_DOCKER_IMAGE_ASSET(
        scope, construct_id, **{**kwargs, "directory": STUB_IMAGE_DIR}
    )


with patch("aws_cdk.aws_ecs.ContainerImage.from_asset", return_value=DUMMY_IMAGE), patch(
    "aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset
):
    APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStack",
        pa_config=PA_CONFIG,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        # As infra/app.py passes it where the analytics stack is deployed.
        metabase_host=(
            f"{METABASE_CONFIG['metabase_subdomain']}.{METABASE_CONFIG['domain_name']}"
        ),
        cross_region_references=True,
    )
    MIGRATE_STACK = PaV3MigrateStack(APP, "PaV3MigrateStack", env=ENV)
    # The same app stack pinned to each model route, to show the Bedrock key is
    # wired only on a Bedrock route, whatever route the shipped
    # config has. Not part of TEMPLATES: the namespacing and rendering checks
    # below stay about the shipped staging config.
    ROUTE_APP_STACKS = {}
    for route, stack_id in (("bedrock", "PaV3AppStackBedrock"), ("openai-direct", "PaV3AppStackOpenAI")):
        route_config = json.loads(json.dumps(PA_CONFIG))
        route_config["policy_atlas_config"]["backend"]["model_route"] = route
        # The stored key: staging's own key source is checked on TEMPLATES["app"].
        route_config["policy_atlas_config"]["backend"].pop("bedrock_key_source", None)
        ROUTE_APP_STACKS[route] = PolicyAtlasStack(
            APP,
            stack_id,
            pa_config=route_config,
            certificate=CERT_STACK.certificate,
            auth_certificate=AUTH_CERT_STACK.auth_certificate,
            env=ENV,
            env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
            ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            cross_region_references=True,
        )
    # The same app stack with the other ingest mode, so the API
    # task's environment is checked for both values whatever the config says.
    in_process_config = json.loads(json.dumps(PA_CONFIG))
    in_process_config["policy_atlas_config"]["backend"]["ingest_mode"] = "in_process"
    IN_PROCESS_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackInProcess",
        pa_config=in_process_config,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    email_config = json.loads(json.dumps(PA_CONFIG))
    email_config["policy_atlas_config"]["email"]["enabled"] = True
    EMAIL_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackEmail",
        pa_config=email_config,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    # The email-off case on its own, whatever the committed environment says
    # (staging turned SES on).
    no_email_config = json.loads(json.dumps(PA_CONFIG))
    no_email_config["policy_atlas_config"]["email"]["enabled"] = False
    NO_EMAIL_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackNoEmail",
        pa_config=no_email_config,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    # Announcement sending and picture hosting, whatever the committed
    # environment says: both on, pictures only (the state after sending is
    # rolled back), and both off. The website certificate comes from
    # AUTH_CERT_STACK, so CERT_STACK keeps the exports the saved sign-in
    # baseline holds.
    EMAIL_SWITCH_APP_STACKS = {}
    for announcements, pictures, stack_id in (
        (True, True, "PaV3AppStackAnnouncements"),
        (False, True, "PaV3AppStackPicturesOnly"),
        (False, False, "PaV3AppStackEmailSwitchesOff"),
    ):
        switch_config = json.loads(json.dumps(PA_CONFIG))
        switch_config["policy_atlas_config"]["email"]["announcements"] = announcements
        switch_config["policy_atlas_config"]["email"]["pictures"] = pictures
        # Problem report email from the API follows the sending switch here.
        switch_config["policy_atlas_config"]["email"]["problem_reports"] = announcements
        EMAIL_SWITCH_APP_STACKS[(announcements, pictures)] = PolicyAtlasStack(
            APP,
            stack_id,
            pa_config=switch_config,
            certificate=AUTH_CERT_STACK.certificate,
            auth_certificate=AUTH_CERT_STACK.auth_certificate,
            env=ENV,
            env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
            ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            cross_region_references=True,
        )
    enforce_config = json.loads(json.dumps(PA_CONFIG))
    enforce_config["policy_atlas_config"]["csp_mode"] = "enforce"
    ENFORCE_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackEnforce",
        pa_config=enforce_config,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    coupling_config = json.loads(json.dumps(PA_CONFIG))
    coupling_config["policy_atlas_config"]["cognito_domain_prefix"] = "pa-csp-coupling-test"
    COUPLING_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackCspCoupling",
        pa_config=coupling_config,
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    # The same app stack with the worker service on and automatic rollback on,
    # the shape production reaches at the end of its rollout.
    service_mode_config = json.loads(json.dumps(PA_CONFIG))
    service_mode_config["policy_atlas_config"]["worker_mode"] = "service"
    service_mode_config["policy_atlas_config"]["auto_rollback"] = True
    # The optional run-queue settings, which the committed config leaves unset.
    service_mode_config["policy_atlas_config"]["backend"]["limits"].update(RUN_QUEUE_SETTINGS)
    SERVICE_MODE_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackServiceMode",
        pa_config=service_mode_config,
        # Not CERT_STACK: one more reader would add an export the sign-in baseline holds.
        certificate=AUTH_CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    # The shape the first deploy of the run queue needs (deploy.sh refuses it
    # otherwise), and the way back: runs inside the API, resume, notices and
    # automatic rollback off.
    first_deploy_config = json.loads(json.dumps(PA_CONFIG))
    first_deploy_config["policy_atlas_config"].update(
        worker_mode="in_process", run_resume=False, events_notify=False, auto_rollback=False,
    )
    FIRST_DEPLOY_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackFirstDeploy",
        pa_config=first_deploy_config,
        certificate=AUTH_CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    prod_config = _load_environments("pa_config.json")["prod"]
    PROD_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackProdCsp",
        pa_config=prod_config,
        # As infra/app.py passes them for production.
        notify_all_alarms=True,
        writer_max_connections=_load_environments("db_config.json")["prod"]["writer_max_connections"],
        certificate=CERT_STACK.certificate,
        auth_certificate=AUTH_CERT_STACK.auth_certificate,
        env=ENV,
        env_name=ENV_NAME,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    # An environment with no sign_in block, a report-only CSP, the default email
    # sender and no CAPTCHA: the state the saved sign-in baseline was written from. It takes the website certificate
    # from AUTH_CERT_STACK because one more reader of CERT_STACK would add an
    # export to that stack's template, which the baseline also holds.
    no_sign_in_config = json.loads(json.dumps(prod_config))
    del no_sign_in_config["policy_atlas_config"]["sign_in"]
    no_sign_in_config["policy_atlas_config"]["csp_mode"] = "report-only"
    # No analytics either: the baseline is the stack with each optional part off.
    no_sign_in_config["policy_atlas_config"].pop("posthog_host", None)
    no_sign_in_config["policy_atlas_config"]["email"]["enabled"] = False
    no_sign_in_config["policy_atlas_config"]["backend"]["waf"]["captcha"] = False
    NO_SIGN_IN_APP_STACK = PolicyAtlasStack(
        APP,
        "PaV3AppStackNoSignIn",
        pa_config=no_sign_in_config,
        certificate=AUTH_CERT_STACK.certificate,
        env=ENV,
        env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
        ops_allowlist_size=OPS_ALLOWLIST_SIZE,
        cross_region_references=True,
    )
    ANALYTICS_STACK = PaV3AnalyticsStack(
        APP,
        "PaV3AnalyticsStack",
        metabase_config=METABASE_CONFIG,
        env=ENV,
        env_name=ENV_NAME,
        allowlist_size=ANALYTICS_ALLOWLIST_SIZE,
    )

ASSEMBLY = APP.synth()
TEMPLATES = {
    "network": Template.from_stack(NETWORK_STACK).to_json(),
    "database": Template.from_stack(DATABASE_STACK).to_json(),
    "cert": Template.from_stack(CERT_STACK).to_json(),
    "app": Template.from_stack(APP_STACK).to_json(),
    "analytics": Template.from_stack(ANALYTICS_STACK).to_json(),
    "migrate": Template.from_stack(MIGRATE_STACK).to_json(),
}
BEDROCK_APP_TEMPLATE = Template.from_stack(ROUTE_APP_STACKS["bedrock"]).to_json()
OPENAI_APP_TEMPLATE = Template.from_stack(ROUTE_APP_STACKS["openai-direct"]).to_json()
IN_PROCESS_APP_TEMPLATE = Template.from_stack(IN_PROCESS_APP_STACK).to_json()
SERVICE_MODE_APP_TEMPLATE = Template.from_stack(SERVICE_MODE_APP_STACK).to_json()
FIRST_DEPLOY_APP_TEMPLATE = Template.from_stack(FIRST_DEPLOY_APP_STACK).to_json()
EMAIL_APP_TEMPLATE = Template.from_stack(EMAIL_APP_STACK).to_json()
NO_EMAIL_APP_TEMPLATE = Template.from_stack(NO_EMAIL_APP_STACK).to_json()
ANNOUNCEMENTS_APP_TEMPLATE = Template.from_stack(EMAIL_SWITCH_APP_STACKS[(True, True)]).to_json()
PICTURES_ONLY_APP_TEMPLATE = Template.from_stack(EMAIL_SWITCH_APP_STACKS[(False, True)]).to_json()
EMAIL_SWITCHES_OFF_APP_TEMPLATE = Template.from_stack(EMAIL_SWITCH_APP_STACKS[(False, False)]).to_json()
ENFORCE_APP_TEMPLATE = Template.from_stack(ENFORCE_APP_STACK).to_json()
COUPLING_APP_TEMPLATE = Template.from_stack(COUPLING_APP_STACK).to_json()
PROD_APP_TEMPLATE = Template.from_stack(PROD_APP_STACK).to_json()
NO_SIGN_IN_APP_TEMPLATE = Template.from_stack(NO_SIGN_IN_APP_STACK).to_json()
RENDERED_TEMPLATES = {
    stack_name: json.dumps(template, sort_keys=True)
    for stack_name, template in TEMPLATES.items()
}
ALL_RENDERED_TEMPLATES = "\n".join(RENDERED_TEMPLATES.values())


def test_all_stacks_synth_without_aws_calls():
    assert all(template["Resources"] for template in TEMPLATES.values())


def test_every_taggable_resource_carries_the_team_and_project_tags():
    for environment in _load_environments("pa_config.json").values():
        assert all(environment["tags"].get(name) for name in REQUIRED_TAGS)
    taggable = [
        construct
        for construct in APP.node.find_all()
        if isinstance(construct, cdk.CfnResource) and cdk.TagManager.is_taggable(construct)
    ]
    assert taggable
    for resource in taggable:
        tag_values = resource.tags.tag_values()
        assert tag_values.get("Team") == PA_CONFIG["tags"]["Team"], resource.node.path
        assert tag_values.get("Project") == PA_CONFIG["tags"]["Project"], resource.node.path
    # And the tags reach the rendered templates.
    for stack_name, template in TEMPLATES.items():
        for logical_id, resource in template["Resources"].items():
            tags = resource.get("Properties", {}).get("Tags")
            if isinstance(tags, list):
                keys = {tag.get("Key") for tag in tags}
                assert set(REQUIRED_TAGS) <= keys, f"{stack_name}/{logical_id}"


def test_analytics_is_enabled_in_every_environment_with_its_own_config():
    environments = _load_environments("pa_config.json")
    metabase_environments = _load_environments("metabase_config.json")
    for env_name, application in environments.items():
        assert application["deploy_analytics"] is True
        assert (
            metabase_environments[env_name]["domain_name"]
            == application["policy_atlas_config"]["domain_name"]
        )


def test_namespacing_table_is_rendered_in_its_designated_stacks():
    for surface, v3_name, stack_names in NAMESPACING_CASES:
        for stack_name in stack_names:
            assert v3_name in RENDERED_TEMPLATES[stack_name], (
                f"{surface} ({v3_name}) missing from {stack_name} template"
            )


def test_ssm_parameters_use_only_the_v3_prefix():
    parameter_names = [
        resource["Properties"]["Name"]
        for template in TEMPLATES.values()
        for _, resource in _resources(template, "AWS::SSM::Parameter")
    ]
    assert parameter_names
    assert all(name.startswith(SSM_PREFIX) for name in parameter_names)
    assert SSM_PREFIX in ALL_RENDERED_TEMPLATES


def test_no_template_contains_a_v2_ssm_prefix_or_backend_task_family():
    assert "/policy_atlas/" not in ALL_RENDERED_TEMPLATES
    assert '"Family": "policy-atlas-backend"' not in ALL_RENDERED_TEMPLATES


def test_removed_service_discovery_resources_are_absent():
    resource_types = [
        resource["Type"]
        for template in TEMPLATES.values()
        for resource in template["Resources"].values()
    ]
    assert not [name for name in resource_types if name.startswith("AWS::ServiceDiscovery::")]


def _scaling(template: dict) -> dict[str, tuple[int, int, dict]]:
    """Each scaled service's (smallest, largest, target tracking rule), by service name."""
    targets = dict(_resources(template, "AWS::ApplicationAutoScaling::ScalableTarget"))
    policies = _resources(template, "AWS::ApplicationAutoScaling::ScalingPolicy")
    scaling = {}
    for target_id, target in targets.items():
        properties = target["Properties"]
        service_id = properties["ResourceId"]["Fn::Join"][1][-1]["Fn::GetAtt"][0]
        service_name = template["Resources"][service_id]["Properties"]["ServiceName"]
        (rule,) = [
            policy["Properties"]["TargetTrackingScalingPolicyConfiguration"]
            for _, policy in policies
            if policy["Properties"]["ScalingTargetId"] == {"Ref": target_id}
        ]
        scaling[service_name] = (properties["MinCapacity"], properties["MaxCapacity"], rule)
    return scaling


def test_autoscaling_pins_the_api_and_holds_the_workers_at_zero_in_process():
    """Worker mode "in_process": the API walks the runs, one process, no scale-in below it."""
    # Only the app stack scales anything; it scales the API and the workers, never ops.
    for stack_name, template in TEMPLATES.items():
        if stack_name != "app":
            assert not _resources(template, "AWS::ApplicationAutoScaling::ScalableTarget"), stack_name
    assert set(_scaling(TEMPLATES["app"])) == {"policy-atlas-v3-api-service", "policy-atlas-v3-worker-service"}
    scaling = _scaling(FIRST_DEPLOY_APP_TEMPLATE)
    assert scaling["policy-atlas-v3-api-service"][:2] == (1, 1)
    assert scaling["policy-atlas-v3-worker-service"][:2] == (0, 0)


def test_autoscaling_rules_and_ranges_with_the_worker_service_on():
    scaling = _scaling(SERVICE_MODE_APP_TEMPLATE)
    backend = PA_CONFIG["policy_atlas_config"]["backend"]
    worker = PA_CONFIG["policy_atlas_config"]["worker"]

    api_min, api_max, api_rule = scaling["policy-atlas-v3-api-service"]
    assert (api_min, api_max) == (backend["min_count"], backend["max_count"])
    assert api_rule["PredefinedMetricSpecification"] == {
        "PredefinedMetricType": "ECSServiceAverageCPUUtilization"
    }
    assert api_rule["TargetValue"] == 60
    assert api_rule["ScaleInCooldown"] == 600

    worker_min, worker_max, worker_rule = scaling["policy-atlas-v3-worker-service"]
    assert (worker_min, worker_max) == (worker["min_count"], worker["max_count"])
    metric = worker_rule["CustomizedMetricSpecification"]
    assert (metric["Namespace"], metric["MetricName"]) == ("PolicyAtlas", "RunsPerLiveWorker")
    assert metric["Dimensions"] == [{"Name": "Environment", "Value": "staging"}]
    assert metric["Statistic"] == "Average"
    assert worker_rule["TargetValue"] == backend["run_executor_max"] * 0.8


def test_each_environment_sets_a_smallest_and_largest_count_for_both_services():
    for env_name, environment in _load_environments("pa_config.json").items():
        app_config = environment["policy_atlas_config"]
        for block in (app_config["backend"], app_config["worker"]):
            assert 1 <= block["min_count"] <= block["max_count"], env_name


def test_database_stack_only_contains_load_secret_lambda_and_no_ecs_resources():
    # `triggers.Trigger` adds CDK's own provider Lambda.  It is framework
    # plumbing, not an application/deploy Lambda; all authored functions must
    # therefore reduce to this one load-secret handler.
    lambda_functions = [
        function
        for function in _resources(TEMPLATES["database"], "AWS::Lambda::Function")
        if not function[0].startswith("AWSCDKTriggerCustomResourceProvider")
    ]
    assert len(lambda_functions) == 1
    assert lambda_functions[0][0].startswith("LoadSecretFunction")
    database_resource_types = {
        resource["Type"] for resource in TEMPLATES["database"]["Resources"].values()
    }
    assert "AWS::ECS::Service" not in database_resource_types
    assert "AWS::ECS::TaskDefinition" not in database_resource_types


def test_no_rendered_container_or_environment_mentions_removed_products():
    lowered = ALL_RENDERED_TEMPLATES.lower()
    for removed_name in ("supabase", "postgrest", "clerk"):
        assert removed_name not in lowered


def test_app_stack_deploy_invariant_values_are_template_pinned():
    # Autoscaling owns the API's count, so the template names none.
    api = _service(FIRST_DEPLOY_APP_TEMPLATE, "policy-atlas-v3-api-service")["Properties"]
    assert "DesiredCount" not in api
    # Worker mode "in_process": the API walks the runs, so a deploy stops the
    # old process before it starts the new one, as before.
    deployment = api["DeploymentConfiguration"]
    assert deployment["MinimumHealthyPercent"] == 0
    assert deployment["MaximumPercent"] == 100
    # Rollback is off for the first deploy of the run queue (auto_rollback false).
    assert deployment["DeploymentCircuitBreaker"] == {"Enable": True, "Rollback": False}

    # The worker service is held at zero while the API walks the runs.
    worker = _service(FIRST_DEPLOY_APP_TEMPLATE, "policy-atlas-v3-worker-service")["Properties"]
    assert worker["DesiredCount"] == 0
    assert "LoadBalancers" not in worker
    assert worker["AvailabilityZoneRebalancing"] == "DISABLED"
    worker_deployment = worker["DeploymentConfiguration"]
    assert worker_deployment["MinimumHealthyPercent"] == 100
    assert worker_deployment["MaximumPercent"] == 200
    assert worker_deployment["DeploymentCircuitBreaker"] == {"Enable": True, "Rollback": False}
    assert worker_deployment["EarlySuccessCriteria"] == {
        "Enable": True, "HealthyPercent": 100, "SourceServiceRevisionCleanup": "DEFERRED",
    }

    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        task_definition = _task_definition_by_family(TEMPLATES["app"], family)
        assert task_definition["Properties"]["ContainerDefinitions"][0]["StopTimeout"] == 120
    api_task = _task_definition_by_family(FIRST_DEPLOY_APP_TEMPLATE, "policy-atlas-v3-api")["Properties"]
    assert (api_task["Cpu"], api_task["Memory"]) == ("2048", "8192")

    _, target_group = next(
        resource
        for resource in _resources(TEMPLATES["app"], "AWS::ElasticLoadBalancingV2::TargetGroup")
        if resource[1]["Properties"].get("Name") == "pa-v3-api-tg"
    )
    assert target_group["Properties"]["HealthCheckPath"] == "/healthz"
    attributes = {
        item["Key"]: item["Value"] for item in target_group["Properties"]["TargetGroupAttributes"]
    }
    assert attributes["deregistration_delay.timeout_seconds"] == "60"


def test_worker_mode_service_shrinks_the_api_and_rolls_both_services():
    api = _service(SERVICE_MODE_APP_TEMPLATE, "policy-atlas-v3-api-service")["Properties"]
    assert "DesiredCount" not in api
    assert api["DeploymentConfiguration"]["MinimumHealthyPercent"] == 100
    assert api["DeploymentConfiguration"]["MaximumPercent"] == 200
    assert api["DeploymentConfiguration"]["DeploymentCircuitBreaker"] == {"Enable": True, "Rollback": True}
    api_task = _task_definition_by_family(SERVICE_MODE_APP_TEMPLATE, "policy-atlas-v3-api")["Properties"]
    assert (api_task["Cpu"], api_task["Memory"]) == ("1024", "2048")
    worker = _service(SERVICE_MODE_APP_TEMPLATE, "policy-atlas-v3-worker-service")["Properties"]
    assert "DesiredCount" not in worker
    assert worker["DeploymentConfiguration"]["DeploymentCircuitBreaker"] == {"Enable": True, "Rollback": True}


@pytest.mark.parametrize("env_name,template,workers,ceiling", [
    ("staging", TEMPLATES["app"], (1, 3), "15"),
    ("prod", PROD_APP_TEMPLATE, (1, 6), "30"),
])
def test_each_environment_walks_runs_in_the_worker_service(env_name, template, workers, ceiling):
    app_config = _load_environments("pa_config.json")[env_name]["policy_atlas_config"]
    # The settings the first deploy needed off are on after it.
    assert (app_config["worker_mode"], app_config["run_resume"], app_config["events_notify"],
            app_config["auto_rollback"]) == ("service", True, True, True)
    scaling = _scaling(template)
    assert scaling["policy-atlas-v3-api-service"][:2] == (1, 2)
    assert scaling["policy-atlas-v3-worker-service"][:2] == workers
    # The workers add one when they average 80% of the cap of 5.
    assert scaling["policy-atlas-v3-worker-service"][2]["TargetValue"] == 4
    api_task = _task_definition_by_family(template, "policy-atlas-v3-api")["Properties"]
    assert (api_task["Cpu"], api_task["Memory"]) == ("1024", "2048")
    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        container = _task_definition_by_family(template, family)["Properties"]["ContainerDefinitions"][0]
        environment = {item["Name"]: item["Value"] for item in container["Environment"]}
        assert (environment["RUN_EXECUTOR_MAX"], environment["RUN_CEILING"]) == ("5", ceiling), family
        assert (environment["WORKER_MODE"], environment["RUN_RESUME"], environment["EVENTS_NOTIFY"]) == (
            "service", "1", "1"), family


@pytest.mark.parametrize("env_name", ["staging", "prod"])
def test_database_connections_at_the_largest_counts_stay_under_the_alarm_line(env_name):
    app_config = _load_environments("pa_config.json")[env_name]["policy_atlas_config"]
    writer_limit = _load_environments("db_config.json")[env_name]["writer_max_connections"]
    backend, worker, ops = app_config["backend"], app_config["worker"], app_config["ops"]

    def pools(block: dict, count: int) -> int:
        return count * (block["db_pool_size"] + block["db_max_overflow"])

    steady = pools(worker, worker["max_count"]) + pools(backend, backend["max_count"])
    # A rolling deploy runs the old and new tasks side by side; ops stays at one.
    deploy_peak = 2 * steady + pools(ops, ops["desired_count"])
    assert deploy_peak <= writer_limit * app_config["alarms"]["db_connections_percent"] / 100
    # Each run fits the ceiling: the workers' caps add up to it.
    assert worker["max_count"] * backend["run_executor_max"] == backend["limits"]["run_ceiling"]


def test_an_unknown_limit_setting_is_rejected_at_synth():
    config = json.loads(json.dumps(PA_CONFIG))
    config["policy_atlas_config"]["backend"]["limits"]["read_slot"] = 3
    with pytest.raises(ValueError, match="read_slot"):
        with patch("aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset):
            PolicyAtlasStack(
                cdk.App(context=CDK_CONTEXT), "PaV3AppStackBadLimit", pa_config=config,
                certificate=CERT_STACK.certificate, env=ENV, env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
                ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            )


def test_the_migration_task_gets_the_lease_setting_only_when_config_sets_it():
    def environment(template: dict) -> dict:
        task = _task_definition_by_family(template, "policy-atlas-v3-migrate")["Properties"]
        (container,) = task["ContainerDefinitions"]
        return {item["Name"]: item["Value"] for item in container["Environment"]}

    assert "LEASE_SECONDS" not in environment(TEMPLATES["migrate"])
    with patch("aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset):
        stack = PaV3MigrateStack(
            cdk.App(context=CDK_CONTEXT), "PaV3MigrateStackLease", lease_seconds=61, env=ENV,
        )
    assert environment(Template.from_stack(stack).to_json())["LEASE_SECONDS"] == "61"


@pytest.mark.parametrize("ceiling", [None, 0, -1], ids=["absent", "zero", "negative"])
def test_more_than_one_worker_without_a_run_ceiling_is_rejected_at_synth(ceiling):
    config = json.loads(json.dumps(PA_CONFIG))
    config["policy_atlas_config"]["worker_mode"] = "service"
    assert config["policy_atlas_config"]["worker"]["max_count"] > 1
    limits = config["policy_atlas_config"]["backend"]["limits"]
    limits.pop("run_ceiling")
    if ceiling is not None:
        limits["run_ceiling"] = ceiling
    with pytest.raises(ValueError, match="backend.limits.run_ceiling"):
        with patch("aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset):
            PolicyAtlasStack(
                cdk.App(context=CDK_CONTEXT), f"PaV3AppStackNoCeiling{ceiling}".replace("-", "m"),
                pa_config=config,
                certificate=CERT_STACK.certificate, env=ENV, env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
                ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            )


def test_more_than_one_worker_with_a_run_ceiling_synthesises():
    # The worker-service test stack sets run_ceiling with worker.max_count above 1.
    worker = _service(SERVICE_MODE_APP_TEMPLATE, "policy-atlas-v3-worker-service")
    assert worker["Properties"]["ServiceName"] == "policy-atlas-v3-worker-service"
    assert PA_CONFIG["policy_atlas_config"]["worker"]["max_count"] > 1
    assert "run_ceiling" in RUN_QUEUE_SETTINGS


def test_an_unknown_worker_mode_is_rejected_at_synth():
    config = json.loads(json.dumps(PA_CONFIG))
    config["policy_atlas_config"]["worker_mode"] = "threads"
    with pytest.raises(ValueError, match="worker_mode"):
        with patch("aws_cdk.aws_ecr_assets.DockerImageAsset", side_effect=_stub_backend_image_asset):
            PolicyAtlasStack(
                cdk.App(context=CDK_CONTEXT), "PaV3AppStackBadWorkerMode", pa_config=config,
                certificate=CERT_STACK.certificate, env=ENV, env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
                ops_allowlist_size=OPS_ALLOWLIST_SIZE,
            )


def test_metabase_database_is_separate_encrypted_and_guarded():
    analytics = TEMPLATES["analytics"]
    assert not _resources(analytics, "AWS::RDS::DBCluster")
    databases = _resources(analytics, "AWS::RDS::DBInstance")
    assert len(databases) == 1
    _, database = databases[0]
    properties = database["Properties"]
    assert properties["Engine"] == "postgres"
    assert properties["DBName"] == "metabase"
    assert properties["DBInstanceClass"] == "db.t4g.micro"
    assert str(properties["AllocatedStorage"]) == "30"
    assert properties["MaxAllocatedStorage"] == 100
    assert properties["StorageEncrypted"] is True
    assert properties["MultiAZ"] is False
    assert properties["PubliclyAccessible"] is False
    assert properties["DeletionProtection"] is True
    assert properties["BackupRetentionPeriod"] == 7
    assert properties["EngineLifecycleSupport"] == (
        "open-source-rds-extended-support-disabled"
    )
    assert database["DeletionPolicy"] == "Snapshot"


def test_metabase_task_uses_logs_and_secrets_without_plaintext_credentials():
    analytics = TEMPLATES["analytics"]
    _, task_definition = _resources(
        analytics, "AWS::ECS::TaskDefinition"
    )[0]
    container = task_definition["Properties"]["ContainerDefinitions"][0]
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    secrets = {item["Name"]: item["ValueFrom"] for item in container["Secrets"]}

    assert container["Cpu"] == 1024
    assert container["Memory"] == 2048
    assert container["StopTimeout"] == 120
    assert "metabase?sslmode=require" in json.dumps(
        environment["MB_DB_CONNECTION_URI"]
    )
    assert environment["MB_SITE_URL"] == "https://metabase.v3.policyatlas.uk"
    assert environment["MB_ANON_TRACKING_ENABLED"] == "false"
    assert environment["MB_CHECK_FOR_UPDATES"] == "false"
    assert environment["MB_LOAD_SAMPLE_CONTENT"] == "false"
    assert set(secrets) == {
        "MB_DB_PASS",
        "MB_DB_USER",
        "MB_ENCRYPTION_SECRET_KEY",
    }
    assert not set(secrets) & set(environment)
    assert container["LogConfiguration"]["LogDriver"] == "awslogs"

    encryption_secret = next(
        resource
        for logical_id, resource in _resources(
            analytics, "AWS::SecretsManager::Secret"
        )
        if logical_id.startswith("MetabaseEncryptionSecret")
    )
    assert encryption_secret["DeletionPolicy"] == "Retain"
    # A fixed Name plus Retain would make destroy + redeploy fail on "already
    # exists", and deleting the orphan to unblock it would lose the key.
    assert "Name" not in encryption_secret["Properties"]
    generator = encryption_secret["Properties"]["GenerateSecretString"]
    assert generator["PasswordLength"] == 64
    assert generator["ExcludePunctuation"] is True


def test_metabase_service_is_private_and_avoids_overlapping_migrations():
    analytics = TEMPLATES["analytics"]
    _, service = _resources(analytics, "AWS::ECS::Service")[0]
    properties = service["Properties"]
    assert properties["DesiredCount"] == 1
    assert properties["AvailabilityZoneRebalancing"] == "DISABLED"
    # Ten minutes: Metabase's first-start migration on 1 vCPU can outlast the
    # previous five, and the circuit breaker would roll the deploy back.
    assert properties["HealthCheckGracePeriodSeconds"] == 600
    deployment = properties["DeploymentConfiguration"]
    assert deployment["DeploymentCircuitBreaker"] == {
        "Enable": True,
        "Rollback": True,
    }
    assert deployment["MaximumPercent"] == 100
    assert deployment["MinimumHealthyPercent"] == 0
    networking = properties["NetworkConfiguration"]["AwsvpcConfiguration"]
    assert networking["AssignPublicIp"] == "DISABLED"


def test_metabase_network_rules_are_security_group_scoped():
    analytics = TEMPLATES["analytics"]
    metabase_security_group_id = next(
        logical_id
        for logical_id, _ in _resources(analytics, "AWS::EC2::SecurityGroup")
        if logical_id.startswith("MetabaseSecurityGroup")
    )
    ingress = [
        resource["Properties"]
        for _, resource in _resources(
            analytics, "AWS::EC2::SecurityGroupIngress"
        )
    ]
    metabase_ingress = [rule for rule in ingress if rule["FromPort"] == 3000]
    database_ingress = [rule for rule in ingress if rule["FromPort"] == 5432]
    assert len(metabase_ingress) == 1
    assert len(database_ingress) == 2
    assert all("CidrIp" not in rule and "CidrIpv6" not in rule for rule in ingress)
    assert all(
        rule["SourceSecurityGroupId"]
        == {"Fn::GetAtt": [metabase_security_group_id, "GroupId"]}
        for rule in database_ingress
    )


def test_metabase_hostname_health_check_and_dns_are_pinned():
    analytics = TEMPLATES["analytics"]
    _, target_group = _resources(
        analytics, "AWS::ElasticLoadBalancingV2::TargetGroup"
    )[0]
    target_properties = target_group["Properties"]
    assert target_properties["HealthCheckPath"] == "/api/health"
    assert target_properties["Matcher"]["HttpCode"] == "200"
    assert target_properties["TargetType"] == "ip"

    listener_rules = sorted(
        _resources(analytics, "AWS::ElasticLoadBalancingV2::ListenerRule"),
        key=lambda item: item[1]["Properties"]["Priority"],
    )
    # The first rule's logical id predates the split; changing it would make
    # CloudFormation replace the live rule and collide on priority 20.
    assert listener_rules[0][0] == (
        "SharedHTTPSListenerMetabaseTargetGroupAttachmentDAB29AA1"
    )
    assert [rule["Properties"]["Priority"] for _, rule in listener_rules] == [20, 21]

    allowlist_references = set()
    selected_positions = []
    for _, rule in listener_rules:
        conditions = rule["Properties"]["Conditions"]
        assert conditions[0] == {
            "Field": "host-header",
            "HostHeaderConfig": {"Values": ["metabase.v3.policyatlas.uk"]},
        }
        assert conditions[1]["Field"] == "source-ip"
        rule_values = conditions[1]["SourceIpConfig"]["Values"]
        assert 1 <= len(rule_values) <= 4
        for value in rule_values:
            position, reference = value["Fn::Select"]
            selected_positions.append(position)
            allowlist_references.add(reference["Ref"])
    assert selected_positions == list(range(ANALYTICS_ALLOWLIST_SIZE))
    assert len(allowlist_references) == 1
    allowlist_parameter = analytics["Parameters"][allowlist_references.pop()]
    assert allowlist_parameter == {
        "Type": "AWS::SSM::Parameter::Value<List<String>>",
        "Default": "/policy_atlas_v3/metabase/allowed_cidrs",
    }

    app_listener_rules = _resources(TEMPLATES["app"], "AWS::ElasticLoadBalancingV2::ListenerRule")
    api_rule = next(
        rule for _, rule in app_listener_rules
        if rule["Properties"]["Priority"] == 10
    )
    assert all(condition["Field"] != "source-ip" for condition in api_rule["Properties"]["Conditions"])

    _, record = _resources(analytics, "AWS::Route53::RecordSet")[0]
    assert record["Properties"]["Name"] == "metabase.v3.policyatlas.uk."
    assert record["Properties"]["Type"] == "A"
    assert "AliasTarget" in record["Properties"]


@pytest.mark.parametrize("allowlist_size", [0, 9, "5"])
def test_metabase_rejects_an_allowlist_size_outside_the_cap(allowlist_size):
    with pytest.raises(ValueError, match="allowlist_size"):
        PaV3AnalyticsStack(
            cdk.App(),
            "PaV3AnalyticsStack",
            metabase_config=METABASE_CONFIG,
            env=ENV,
            env_name=ENV_NAME,
            allowlist_size=allowlist_size,
        )


def test_metabase_has_bounded_log_retention_and_no_source_credentials():
    analytics = TEMPLATES["analytics"]
    _, log_group = _resources(analytics, "AWS::Logs::LogGroup")[0]
    assert log_group["Properties"]["RetentionInDays"] == 30
    rendered = RENDERED_TEMPLATES["analytics"]
    assert "/policy_atlas_v3/db/secret_name" not in rendered
    assert "DATABASE_URL" not in rendered
    assert METABASE_CONFIG["container"]["image_tag"] == "v0.63.15.7"
    assert METABASE_CONFIG["allowed_cidrs_parameter_name"] == (
        "/policy_atlas_v3/metabase/allowed_cidrs"
    )


def test_aurora_security_group_has_only_expected_5432_ingress():
    # Every stack is enumerated: a new 5432 consumer anywhere must be added
    # here explicitly rather than slip past a sum over two templates.
    rules_by_stack = {
        stack_name: _port_5432_ingress(template)
        for stack_name, template in TEMPLATES.items()
    }
    assert {name: len(rules) for name, rules in rules_by_stack.items()} == {
        "network": 0,
        "database": 2,
        "cert": 0,
        "app": 3,
        "analytics": 2,
        "migrate": 0,
    }
    database_rules = rules_by_stack["database"]
    app_rules = rules_by_stack["app"]
    analytics_rules = rules_by_stack["analytics"]

    db_security_group_id = next(
        logical_id
        for logical_id, _ in _resources(TEMPLATES["database"], "AWS::EC2::SecurityGroup")
        if logical_id.startswith("DBSecurityGroup")
    )
    db_group_reference = {"Fn::GetAtt": [db_security_group_id, "GroupId"]}
    assert all(rule["GroupId"] == db_group_reference for rule in database_rules)

    migration_rule = next(
        rule for rule in database_rules if "MigrationLambdaSG" in json.dumps(rule)
    )
    jumpbox_rule = next(
        rule for rule in database_rules if "NestaDBJumpbox" in json.dumps(rule)
    )
    assert "MigrationLambdaSG" in json.dumps(migration_rule["SourceSecurityGroupId"])
    assert "NestaDBJumpbox" in json.dumps(jumpbox_rule["SourceSecurityGroupId"])
    assert not any(
        "SsmParameterValuepolicyatlasv3networkfcknatsgid" in json.dumps(rule)
        for rule in database_rules
    )

    # Consumer stacks reach the Aurora security group through its SSM export.
    aurora_reference = "SsmParameterValuepolicyatlasv3dbsecuritygroupid"
    assert all(aurora_reference in json.dumps(rule["GroupId"]) for rule in app_rules)
    api_rule = next(rule for rule in app_rules if "BackendSG" in json.dumps(rule))
    ingest_rule = next(rule for rule in app_rules if "IngestSecurityGroup" in json.dumps(rule))
    scheduled_rule = next(rule for rule in app_rules if "ScheduledSecurityGroup" in json.dumps(rule))
    assert "ScheduledSecurityGroup" in json.dumps(scheduled_rule["SourceSecurityGroupId"])
    assert "BackendSG" in json.dumps(api_rule["SourceSecurityGroupId"])
    assert "IngestSecurityGroup" in json.dumps(ingest_rule["SourceSecurityGroupId"])

    # The analytics stack opens 5432 twice: once into its own Metabase
    # application database, once into Aurora for the future curated read
    # role. Both rules come only from the Metabase service security group.
    metabase_sg_id = next(
        logical_id
        for logical_id, _ in _resources(TEMPLATES["analytics"], "AWS::EC2::SecurityGroup")
        if logical_id.startswith("MetabaseSecurityGroup")
    )
    metabase_db_sg_id = next(
        logical_id
        for logical_id, _ in _resources(TEMPLATES["analytics"], "AWS::EC2::SecurityGroup")
        if logical_id.startswith("MetabaseDatabaseSecurityGroup")
    )
    metabase_source = {"Fn::GetAtt": [metabase_sg_id, "GroupId"]}
    assert all(rule["SourceSecurityGroupId"] == metabase_source for rule in analytics_rules)
    aurora_rules = [
        rule for rule in analytics_rules if aurora_reference in json.dumps(rule["GroupId"])
    ]
    assert len(aurora_rules) == 1
    metabase_db_rules = [rule for rule in analytics_rules if rule not in aurora_rules]
    assert len(metabase_db_rules) == 1
    assert metabase_db_rules[0]["GroupId"] == {
        "Fn::GetAtt": [metabase_db_sg_id, "GroupId"]
    }


def test_consumer_stacks_import_the_shared_alb_from_the_same_ssm_exports():
    shared_alb_exports = {
        "/policy_atlas_v3/shared_alb/arn",
        "/policy_atlas_v3/shared_alb/security_group_id",
        "/policy_atlas_v3/shared_alb/dns_name",
        "/policy_atlas_v3/shared_alb/canonical_hosted_zone_id",
        "/policy_atlas_v3/shared_alb/https_listener_arn",
    }
    for stack_name in ("app", "analytics"):
        ssm_defaults = {
            parameter["Default"]
            for parameter in TEMPLATES[stack_name]["Parameters"].values()
            if parameter["Type"] == "AWS::SSM::Parameter::Value<String>"
        }
        assert shared_alb_exports <= ssm_defaults, stack_name


def test_backend_to_aurora_route_is_vpc_local_and_nat_independent():
    db_sg_id, db_sg = next(
        resource
        for resource in _resources(TEMPLATES["database"], "AWS::EC2::SecurityGroup")
        if resource[0].startswith("DBSecurityGroup")
    )
    backend_sg_id, backend_sg = next(
        resource
        for resource in _resources(TEMPLATES["app"], "AWS::EC2::SecurityGroup")
        if resource[0].startswith("BackendSG")
    )
    _, db_subnet_group = _resources(
        TEMPLATES["database"], "AWS::RDS::DBSubnetGroup"
    )[0]
    backend_service = _service(TEMPLATES["app"], "policy-atlas-v3-api-service")
    backend_networking = backend_service["Properties"]["NetworkConfiguration"][
        "AwsvpcConfiguration"
    ]

    # Both ENIs are placed in the same private VPC/subnets. AWS's implicit VPC
    # local route carries this traffic; the default route through fck-nat is
    # relevant only to internet-bound traffic.
    assert db_sg["Properties"]["VpcId"] == backend_sg["Properties"]["VpcId"]
    assert set(db_subnet_group["Properties"]["SubnetIds"]) == set(
        backend_networking["Subnets"]
    )
    private_routes = [
        resource["Properties"]
        for logical_id, resource in _resources(
            TEMPLATES["network"], "AWS::EC2::Route"
        )
        if "PrivateSubnet" in logical_id
    ]
    assert private_routes
    assert all(
        route["DestinationCidrBlock"] == "0.0.0.0/0"
        and "FckNatInterface" in json.dumps(route["NetworkInterfaceId"])
        for route in private_routes
    )
    assert backend_networking["AssignPublicIp"] == "DISABLED"
    assert backend_networking["SecurityGroups"] == [
        {"Fn::GetAtt": [backend_sg_id, "GroupId"]}
    ]

    api_rule = next(
        rule for rule in _port_5432_ingress(TEMPLATES["app"]) if "BackendSG" in json.dumps(rule)
    )
    assert api_rule["SourceSecurityGroupId"] == {
        "Fn::GetAtt": [backend_sg_id, "GroupId"]
    }
    assert "SsmParameterValuepolicyatlasv3dbsecuritygroupid" in json.dumps(
        api_rule["GroupId"]
    )
    assert db_sg_id not in json.dumps(api_rule["GroupId"])
    assert "fcknat" not in json.dumps(api_rule).lower()


def test_jumpbox_document_fixes_the_remote_target_and_port():
    documents = _resources(TEMPLATES["database"], "AWS::SSM::Document")
    assert len(documents) == 1
    document_id, document = documents[0]
    properties = document["Properties"]
    content = properties["Content"]

    # Omitting Name lets CloudFormation make this reusable construct unique.
    assert "Name" not in properties
    assert properties["DocumentType"] == "Session"
    assert properties["DocumentFormat"] == "JSON"
    assert properties["TargetType"] == "/AWS::EC2::Instance"
    assert properties["UpdateMethod"] == "NewVersion"
    assert content["sessionType"] == "Port"
    assert set(content["parameters"]) == {"localPortNumber"}
    assert content["parameters"]["localPortNumber"]["default"] == "15432"
    assert content["properties"]["type"] == "LocalPortForwarding"
    cluster_id = _resources(TEMPLATES["database"], "AWS::RDS::DBCluster")[0][0]
    assert content["properties"]["host"] == {
        "Fn::GetAtt": [cluster_id, "Endpoint.Address"]
    }
    assert content["properties"]["portNumber"] == "5432"
    assert content["properties"]["localPortNumber"] == "{{ localPortNumber }}"

    outputs = json.dumps(TEMPLATES["database"]["Outputs"], sort_keys=True)
    assert "PortForwardingCommand" in outputs
    assert "NestaDBJumpbox" in outputs
    assert document_id in outputs
    assert "AWS-StartPortForwardingSessionToRemoteHost" not in outputs
    assert "Endpoint.Address" not in outputs
    assert "host=" not in outputs
    assert "portNumber=" not in outputs


def test_jumpbox_networking_is_deny_by_default_and_database_scoped():
    database_template = TEMPLATES["database"]
    jumpbox_sg_id, jumpbox_sg = next(
        resource
        for resource in _resources(database_template, "AWS::EC2::SecurityGroup")
        if "NestaDBJumpbox" in resource[0]
    )
    assert jumpbox_sg["Properties"]["SecurityGroupEgress"] == [
        {
            "CidrIp": "0.0.0.0/0",
            "Description": "Allow jumpbox to connect to the internet for SSM",
            "FromPort": 443,
            "IpProtocol": "tcp",
            "ToPort": 443,
        }
    ]

    database_egress = next(
        resource["Properties"]
        for _, resource in _resources(
            database_template, "AWS::EC2::SecurityGroupEgress"
        )
        if resource["Properties"].get("GroupId")
        == {"Fn::GetAtt": [jumpbox_sg_id, "GroupId"]}
    )
    assert database_egress["FromPort"] == 5432
    assert database_egress["ToPort"] == 5432
    assert "DBSecurityGroup" in json.dumps(
        database_egress["DestinationSecurityGroupId"]
    )

    _, instance = next(
        resource
        for resource in _resources(database_template, "AWS::EC2::Instance")
        if "NestaDBJumpbox" in resource[0]
    )
    instance_properties = instance["Properties"]
    assert instance_properties["InstanceType"] == "t4g.nano"
    assert "arm64" in json.dumps(instance_properties["ImageId"])
    assert instance_properties["NetworkInterfaces"][0][
        "AssociatePublicIpAddress"
    ] is False
    _, launch_template = _resources(
        database_template, "AWS::EC2::LaunchTemplate"
    )[0]
    assert launch_template["Properties"]["LaunchTemplateData"]["MetadataOptions"][
        "HttpTokens"
    ] == "required"

    _, instance_role = next(
        resource
        for resource in _resources(database_template, "AWS::IAM::Role")
        if "NestaDBJumpbox" in resource[0]
    )
    assert "AmazonSSMManagedInstanceCore" in json.dumps(
        instance_role["Properties"]["ManagedPolicyArns"]
    )


def test_staging_uses_nat_without_interface_endpoints():
    assert NETWORK_STACK.ssm_connectivity.mode is SsmConnectivityMode.NAT
    endpoints = [
        resource["Properties"]
        for _, resource in _resources(TEMPLATES["network"], "AWS::EC2::VPCEndpoint")
    ]
    # Only the free S3 gateway endpoint, routed from the private subnets.
    assert len(endpoints) == 1
    assert endpoints[0]["VpcEndpointType"] == "Gateway"
    assert "s3" in json.dumps(endpoints[0]["ServiceName"])
    assert len(endpoints[0]["RouteTableIds"]) == NETWORK_CONFIG["azs"]
    assert not _resources(TEMPLATES["database"], "AWS::EC2::VPCEndpoint")


def test_network_stack_owns_endpoints_when_configured():
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    config = {**NETWORK_CONFIG, "ssm_connectivity": "interface_endpoints"}
    stack = NetworkStack(
        app,
        "ProductionNetworkStack",
        network_config=config,
        env=ENV,
        aws_region=config["aws_region"],
        env_name="production",
    )

    template = Template.from_stack(stack).to_json()
    assert stack.ssm_connectivity.mode is SsmConnectivityMode.INTERFACE_ENDPOINTS
    assert stack.ssm_endpoints is not None
    interface_endpoints = [
        resource
        for _, resource in _resources(template, "AWS::EC2::VPCEndpoint")
        if resource["Properties"].get("VpcEndpointType") == "Interface"
    ]
    assert len(interface_endpoints) == 2


def test_production_database_imports_only_the_network_managed_node_group():
    app = cdk.App(context={"aws:cdk:bundling-stacks": []})
    config = {**NETWORK_CONFIG, "ssm_connectivity": "interface_endpoints"}
    network_stack = NetworkStack(
        app,
        "ProductionNetworkStack",
        network_config=config,
        env=ENV,
        aws_region=config["aws_region"],
        env_name="production",
    )
    database_stack = DatabaseStack(
        app,
        "ProductionDatabaseStack",
        db_config=DB_CONFIG,
        env=ENV,
        env_name="production",
        ssm_connectivity=network_stack.ssm_connectivity,
    )

    app.synth()
    network_template = Template.from_stack(network_stack).to_json()
    database_template = Template.from_stack(database_stack).to_json()
    interface_endpoints = [
        resource
        for _, resource in _resources(network_template, "AWS::EC2::VPCEndpoint")
        if resource["Properties"].get("VpcEndpointType") == "Interface"
    ]
    assert len(interface_endpoints) == 2
    assert not _resources(database_template, "AWS::EC2::VPCEndpoint")

    _, instance = next(
        resource
        for resource in _resources(database_template, "AWS::EC2::Instance")
        if "NestaDBJumpbox" in resource[0]
    )
    attached_groups = instance["Properties"]["NetworkInterfaces"][0]["GroupSet"]
    imported_groups = [
        group for group in attached_groups if "Fn::ImportValue" in group
    ]
    assert len(imported_groups) == 1
    assert "ManagedNodeEndpointSG" in json.dumps(imported_groups[0])


def test_endpoint_connectivity_is_network_owned_and_attached_to_jumpbox():
    app = cdk.App()
    stack = cdk.Stack(app, "EndpointJumpboxStack", env=ENV)
    vpc = ec2.Vpc(stack, "Vpc", max_azs=1)
    endpoints = SsmVpcEndpoints(stack, "SsmEndpoints", vpc=vpc)
    db_sg = ec2.SecurityGroup(stack, "DatabaseSG", vpc=vpc)
    cluster = rds.DatabaseCluster.from_database_cluster_attributes(
        stack,
        "ImportedCluster",
        cluster_identifier="imported-cluster",
        cluster_endpoint_address="database.example.internal",
        port=5432,
    )

    NestaDBJumpbox(
        stack,
        "EndpointJumpbox",
        vpc=vpc,
        ssm_connectivity=endpoints.connectivity,
        db_cluster=cluster,
        db_sg=db_sg,
    )

    template = Template.from_stack(stack).to_json()
    endpoint_sg_id = next(
        logical_id
        for logical_id, _ in _resources(template, "AWS::EC2::SecurityGroup")
        if "SSMEndpointSG" in logical_id
    )
    managed_node_sg_id = next(
        logical_id
        for logical_id, _ in _resources(template, "AWS::EC2::SecurityGroup")
        if "ManagedNodeEndpointSG" in logical_id
    )
    jumpbox_sg_id = next(
        logical_id
        for logical_id, _ in _resources(template, "AWS::EC2::SecurityGroup")
        if "EndpointJumpboxEndpointJumpboxSG" in logical_id
    )

    interface_endpoints = _resources(template, "AWS::EC2::VPCEndpoint")
    assert len(interface_endpoints) == 2
    endpoint_services = json.dumps(interface_endpoints, sort_keys=True)
    assert ".ssm" in endpoint_services
    assert ".ssmmessages" in endpoint_services
    assert all(
        resource["Properties"]["VpcEndpointType"] == "Interface"
        and resource["Properties"]["PrivateDnsEnabled"] is True
        and resource["Properties"]["SecurityGroupIds"]
        == [{"Fn::GetAtt": [endpoint_sg_id, "GroupId"]}]
        for _, resource in interface_endpoints
    )

    endpoint_ingress = next(
        resource["Properties"]
        for _, resource in _resources(template, "AWS::EC2::SecurityGroupIngress")
        if resource["Properties"].get("GroupId")
        == {"Fn::GetAtt": [endpoint_sg_id, "GroupId"]}
    )
    assert endpoint_ingress["SourceSecurityGroupId"] == {
        "Fn::GetAtt": [managed_node_sg_id, "GroupId"]
    }
    assert endpoint_ingress["FromPort"] == endpoint_ingress["ToPort"] == 443

    managed_node_egress = next(
        resource["Properties"]
        for _, resource in _resources(template, "AWS::EC2::SecurityGroupEgress")
        if resource["Properties"].get("GroupId")
        == {"Fn::GetAtt": [managed_node_sg_id, "GroupId"]}
    )
    assert managed_node_egress["DestinationSecurityGroupId"] == {
        "Fn::GetAtt": [endpoint_sg_id, "GroupId"]
    }
    assert managed_node_egress["FromPort"] == managed_node_egress["ToPort"] == 443

    _, instance = next(
        resource
        for resource in _resources(template, "AWS::EC2::Instance")
        if "EndpointJumpbox" in resource[0]
    )
    attached_groups = instance["Properties"]["NetworkInterfaces"][0]["GroupSet"]
    assert {"Fn::GetAtt": [jumpbox_sg_id, "GroupId"]} in attached_groups
    assert {"Fn::GetAtt": [managed_node_sg_id, "GroupId"]} in attached_groups
    assert "0.0.0.0/0" not in json.dumps(
        [
            resource
            for resource in _resources(template, "AWS::EC2::SecurityGroupEgress")
            if resource[1]["Properties"].get("FromPort") == 443
        ]
    )


def test_ssm_connectivity_rejects_incomplete_or_ambiguous_policies():
    app = cdk.App()
    stack = cdk.Stack(app, "InvalidConnectivityStack")
    vpc = ec2.Vpc(stack, "Vpc", max_azs=1)
    security_group = ec2.SecurityGroup(stack, "ManagedNodeSG", vpc=vpc)

    with pytest.raises(ValueError, match="must not provide"):
        SsmConnectivity(
            mode=SsmConnectivityMode.NAT,
            managed_node_security_group=security_group,
        )
    with pytest.raises(ValueError, match="requires a managed-node"):
        SsmConnectivity(mode=SsmConnectivityMode.INTERFACE_ENDPOINTS)
    with pytest.raises(ValueError, match="must be a SsmConnectivityMode"):
        SsmConnectivity(mode="nat")


def test_jumpbox_local_mode_does_not_require_a_remote_endpoint():
    app = cdk.App()
    stack = cdk.Stack(app, "LocalOnlyJumpboxStack", env=ENV)
    vpc = ec2.Vpc(stack, "Vpc", max_azs=1)
    db_sg = ec2.SecurityGroup(stack, "DatabaseSG", vpc=vpc)

    NestaDBJumpbox(
        stack,
        "LocalOnlyJumpbox",
        vpc=vpc,
        ssm_connectivity=SsmConnectivity.via_nat(),
        db_sg=db_sg,
        remote_mode=False,
        local_mode=True,
    )

    template = Template.from_stack(stack).to_json()
    assert not _resources(template, "AWS::SSM::Document")
    assert "PortForwardingCommand" not in json.dumps(
        template.get("Outputs", {}), sort_keys=True
    )


def test_imported_cluster_accepts_an_explicit_security_group_override():
    app = cdk.App()
    stack = cdk.Stack(app, "ImportedClusterJumpboxStack", env=ENV)
    vpc = ec2.Vpc(stack, "Vpc", max_azs=1)
    db_sg = ec2.SecurityGroup(stack, "DatabaseSG", vpc=vpc)
    cluster = rds.DatabaseCluster.from_database_cluster_attributes(
        stack,
        "ImportedCluster",
        cluster_identifier="imported-cluster",
        cluster_endpoint_address="database.example.internal",
        port=5432,
    )

    NestaDBJumpbox(
        stack,
        "ImportedClusterJumpbox",
        vpc=vpc,
        ssm_connectivity=SsmConnectivity.via_nat(),
        db_cluster=cluster,
        db_sg=db_sg,
    )

    template = Template.from_stack(stack).to_json()
    assert len(_resources(template, "AWS::SSM::Document")) == 1


@pytest.mark.parametrize("port", [False, 0, 65536, "5432"])
def test_jumpbox_rejects_invalid_database_ports(port):
    app = cdk.App()
    stack = cdk.Stack(app, f"InvalidPortJumpboxStack{str(port).replace('-', '')}")
    vpc = ec2.Vpc(stack, "Vpc", max_azs=1)
    db_sg = ec2.SecurityGroup(stack, "DatabaseSG", vpc=vpc)

    with pytest.raises(ValueError, match="db_port must be an integer"):
        NestaDBJumpbox(
            stack,
            "InvalidPortJumpbox",
            vpc=vpc,
            ssm_connectivity=SsmConnectivity.via_nat(),
            db_sg=db_sg,
            remote_mode=False,
            local_mode=True,
            db_port=port,
        )


def test_fck_nat_role_has_ssm_managed_instance_policy():
    # The fck-nat instance role is the only IAM role this stack synthesizes;
    # pin that so the any-role check below cannot silently pass on an
    # unrelated role if the stack grows one.
    roles = _resources(TEMPLATES["network"], "AWS::IAM::Role")
    assert len(roles) == 1
    document = json.dumps(roles[0][1]["Properties"], sort_keys=True)
    assert "AmazonSSMManagedInstanceCore" in document


def test_aurora_cluster_is_snapshot_on_deletion():
    _, cluster = _resources(TEMPLATES["database"], "AWS::RDS::DBCluster")[0]
    assert cluster["DeletionPolicy"] == "Snapshot"


def test_aurora_cluster_is_encrypted_guarded_and_backed_up():
    # Review-stack hardening pins (026 step 7): encryption at rest, deletion
    # protection, 7-day backups — template-asserted like the 5432 invariant.
    _, cluster = _resources(TEMPLATES["database"], "AWS::RDS::DBCluster")[0]
    properties = cluster["Properties"]
    assert properties["StorageEncrypted"] is True
    assert properties["DeletionProtection"] is True
    assert properties["BackupRetentionPeriod"] == 7


def test_writer_logs_lock_waits_through_its_own_parameter_group():
    (_, writer), = [
        resource
        for resource in _resources(TEMPLATES["database"], "AWS::RDS::DBInstance")
        if resource[1]["Properties"].get("DBInstanceIdentifier") == "policy-atlas-v3-db-writer"
    ]
    group_ref = writer["Properties"]["DBParameterGroupName"]["Ref"]
    group = TEMPLATES["database"]["Resources"][group_ref]
    assert group["Type"] == "AWS::RDS::DBParameterGroup"
    assert group["Properties"]["Parameters"] == {"log_lock_waits": "1", "deadlock_timeout": "1000"}


def test_postgres_log_goes_to_a_log_group_with_a_retention_period():
    database = TEMPLATES["database"]
    (cluster_id, cluster), = _resources(database, "AWS::RDS::DBCluster")
    assert cluster["Properties"]["EnableCloudwatchLogsExports"] == ["postgresql"]
    (log_group_id, log_group), = _resources(database, "AWS::Logs::LogGroup")
    assert log_group["Properties"]["LogGroupName"] == (
        "/aws/rds/cluster/policy-atlas-v3-db-cluster/postgresql"
    )
    assert log_group["Properties"]["RetentionInDays"] == 30
    # The group exists before the cluster starts sending to it.
    assert log_group_id in cluster["DependsOn"]


def test_every_log_group_the_stacks_make_has_a_retention_period():
    for stack_name, template in TEMPLATES.items():
        for logical_id, log_group in _resources(template, "AWS::Logs::LogGroup"):
            assert log_group["Properties"].get("RetentionInDays"), f"{stack_name}/{logical_id}"


def test_writer_class_is_per_environment():
    environments = _load_environments("db_config.json")
    assert environments["prod"]["writer_instance_size"] == "t4g.large"
    assert environments["staging"]["writer_instance_size"] == "t3.medium"
    (_, writer), = [
        resource
        for resource in _resources(TEMPLATES["database"], "AWS::RDS::DBInstance")
        if resource[1]["Properties"].get("DBInstanceIdentifier") == "policy-atlas-v3-db-writer"
    ]
    assert writer["Properties"]["DBInstanceClass"] == "db.t3.medium"


def test_aurora_engine_pin_matches_the_live_version():
    # Read from both accounts with `aws rds describe-db-clusters`.
    _, cluster = _resources(TEMPLATES["database"], "AWS::RDS::DBCluster")[0]
    assert cluster["Properties"]["EngineVersion"] == "17.9"


def test_production_aurora_cluster_keeps_35_days_of_backups():
    # Staging is synthesized above; build the production database stack too
    # (needs no AWS credentials, same as staging) and read its retention.
    prod_db_config = _load_environments("db_config.json")["prod"]
    prod_stack = DatabaseStack(
        cdk.App(),
        "PaV3DatabaseStackProd",
        db_config=prod_db_config,
        env=ENV,
        env_name="prod",
        ssm_connectivity=NETWORK_STACK.ssm_connectivity,
    )
    _, cluster = _resources(
        Template.from_stack(prod_stack).to_json(), "AWS::RDS::DBCluster"
    )[0]
    assert cluster["Properties"]["BackupRetentionPeriod"] == 35


def test_api_trusts_forwarded_headers_only_from_the_vpc_range():
    _, task_definition = _resources(TEMPLATES["app"], "AWS::ECS::TaskDefinition")[0]
    container = task_definition["Properties"]["ContainerDefinitions"][0]
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    # The synth uses CDK's placeholder VPC lookup, whose range is 1.2.3.4/5.
    assert environment["FORWARDED_ALLOW_IPS"] == "1.2.3.4/5"


def test_https_listener_uses_the_recommended_tls_policy():
    listeners = [
        resource["Properties"]
        for _, resource in _resources(
            TEMPLATES["network"], "AWS::ElasticLoadBalancingV2::Listener"
        )
        if resource["Properties"]["Port"] == 443
    ]
    assert [listener["SslPolicy"] for listener in listeners] == [
        "ELBSecurityPolicy-TLS13-1-2-2021-06"
    ]


def test_vpc_lookup_context_queries_are_filtered_by_vpc_name_tag():
    # `CloudAssembly.manifest` presently cannot deserialize manifests containing
    # lookup-only stack artifacts (their templateFile is undefined).  CDK's
    # documented cloud-assembly contract is the emitted manifest.json, whose
    # `missing` list is exactly the context queries the CLI resolves.
    manifest_path = Path(ASSEMBLY.directory) / "manifest.json"
    missing_context = json.loads(manifest_path.read_text())["missing"]
    vpc_queries = [
        query for query in missing_context if query["provider"] == "vpc-provider"
    ]
    assert vpc_queries, "expected Vpc.from_lookup to emit vpc-provider context queries"
    for query in vpc_queries:
        assert query["props"]["filter"]["tag:Name"] == VPC_NAME


def test_cognito_user_pool_is_operator_managed_and_retained():
    _, user_pool = _resources(TEMPLATES["app"], "AWS::Cognito::UserPool")[0]
    properties = user_pool["Properties"]
    assert user_pool["DeletionPolicy"] == "Retain"
    assert properties["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"] is True
    assert properties["AutoVerifiedAttributes"] == ["email"]
    assert properties["UsernameAttributes"] == ["email"]
    assert properties["AccountRecoverySetting"] == {
        "RecoveryMechanisms": [{"Name": "verified_email", "Priority": 1}]
    }


def test_cognito_default_email_has_no_ses_configuration_or_templates():
    _, user_pool = _resources(NO_EMAIL_APP_TEMPLATE, "AWS::Cognito::UserPool")[0]
    properties = user_pool["Properties"]
    assert "EmailConfiguration" not in properties
    assert "InviteMessageTemplate" not in properties["AdminCreateUserConfig"]
    # CDK emits Cognito's built-in verification-code default because this pool
    # auto-verifies email. The branded body is absent until SES is enabled.
    verification = properties["VerificationMessageTemplate"]
    assert verification["EmailSubject"] == "Verify your new account"
    assert verification["EmailMessage"] == "The verification code to your new account is {####}"
    assert "LambdaConfig" not in properties


def test_cognito_ses_email_renders_branded_templates():
    _, user_pool = _resources(EMAIL_APP_TEMPLATE, "AWS::Cognito::UserPool")[0]
    properties = user_pool["Properties"]
    email_configuration = properties["EmailConfiguration"]
    assert email_configuration["EmailSendingAccount"] == "DEVELOPER"
    assert email_configuration["From"] == "Policy Atlas <no-reply@v3.policyatlas.uk>"
    source_arn = email_configuration["SourceArn"]
    assert "Fn::Join" in source_arn
    source_arn_json = json.dumps(source_arn)
    for expected in (
        ":ses:eu-west-2:111111111111:identity/v3.policyatlas.uk",
        "AWS::Partition",
    ):
        assert expected in source_arn_json

    invitation = properties["AdminCreateUserConfig"]["InviteMessageTemplate"]
    assert invitation["EmailSubject"] == "Your Policy Atlas account"
    for expected in (
        "{username}",
        "{####}",
        "https://v3.policyatlas.uk",
        "https://v3.policyatlas.uk/brand/email-logo.png",
    ):
        assert expected in invitation["EmailMessage"]
    assert "__SIGN_IN_URL__" not in invitation["EmailMessage"]
    assert "__LOGO_URL__" not in invitation["EmailMessage"]

    verification = properties["VerificationMessageTemplate"]
    assert verification["EmailSubject"] == "Your Policy Atlas verification code"
    assert "{####}" in verification["EmailMessage"]
    assert verification["DefaultEmailOption"] == "CONFIRM_WITH_CODE"
    assert "LambdaConfig" not in properties


def test_cognito_email_creates_no_ses_identity_or_dkim_record():
    templates = [
        json.loads(template_path.read_text())
        for template_path in Path(ASSEMBLY.directory).rglob("*.template.json")
    ]
    for template in templates:
        for resource in template.get("Resources", {}).values():
            assert resource["Type"] != "AWS::SES::EmailIdentity"
            if resource["Type"] == "AWS::Route53::RecordSet":
                assert "_domainkey" not in json.dumps(resource["Properties"]["Name"])


def test_cognito_email_template_requires_code_placeholder(tmp_path, monkeypatch):
    (tmp_path / "invitation.subject.txt").write_text("Invitation")
    (tmp_path / "invitation.html").write_text("Welcome {username}")
    (tmp_path / "verification.subject.txt").write_text("Verification")
    (tmp_path / "verification.html").write_text("Verification")
    monkeypatch.setattr(cognito_auth, "EMAIL_DIRECTORY", tmp_path)

    app = cdk.App()
    stack = cdk.Stack(app, "InvalidEmailTemplateStack")
    with pytest.raises(ValueError, match=r"invitation.html.*\{####\}"):
        CognitoAuth(
            stack,
            "CognitoAuth",
            domain_name="policy.example.test",
            domain_prefix="invalid-email-template-test",
            email={
                "enabled": True,
                "sender_domain": "policy.example.test",
                "from_address": "no-reply@policy.example.test",
                "from_name": "Policy Atlas",
            },
        )


def test_cognito_password_policy_keeps_default_rules_with_30_day_temporary_passwords():
    _, user_pool = _resources(TEMPLATES["app"], "AWS::Cognito::UserPool")[0]
    assert user_pool["Properties"]["DeletionProtection"] == "ACTIVE"
    assert user_pool["Properties"]["Policies"]["PasswordPolicy"] == {
        "MinimumLength": 12,
        "RequireLowercase": True,
        "RequireUppercase": True,
        "RequireNumbers": True,
        "RequireSymbols": True,
        "TemporaryPasswordValidityDays": 30,
    }


def test_cognito_spa_client_is_public_code_flow_with_exact_redirects():
    _, client = _resources(TEMPLATES["app"], "AWS::Cognito::UserPoolClient")[0]
    properties = client["Properties"]
    urls = [
        "https://v3.policyatlas.uk", "https://v3.policyatlas.uk/",
        "https://ops.v3.policyatlas.uk", "https://ops.v3.policyatlas.uk/",
    ]
    assert properties["GenerateSecret"] is False
    assert properties["AllowedOAuthFlowsUserPoolClient"] is True
    assert properties["AllowedOAuthFlows"] == ["code"]
    assert properties["AllowedOAuthScopes"] == ["openid", "email", "profile"]
    assert properties["CallbackURLs"] == urls
    assert properties["LogoutURLs"] == urls
    # Pins explicit token validities (refresh length 14 d) and no
    # user-enumeration oracle.
    assert properties["AccessTokenValidity"] == 60
    assert properties["RefreshTokenValidity"] == 20160  # 14 d, rendered in minutes
    assert properties["TokenValidityUnits"] == {
        "AccessToken": "minutes",
        "RefreshToken": "minutes",
    }
    assert properties["PreventUserExistenceErrors"] == "ENABLED"


def test_ops_service_hostname_allowlist_and_dns_are_pinned():
    app = TEMPLATES["app"]
    listener_rules = sorted(
        [rule for _, rule in _resources(app, "AWS::ElasticLoadBalancingV2::ListenerRule")
         if rule["Properties"]["Priority"] >= 30],
        key=lambda rule: rule["Properties"]["Priority"],
    )
    assert [rule["Properties"]["Priority"] for rule in listener_rules] == [30, 31]
    references = set()
    positions = []
    for rule in listener_rules:
        conditions = rule["Properties"]["Conditions"]
        assert conditions[0] == {
            "Field": "host-header",
            "HostHeaderConfig": {"Values": ["ops.v3.policyatlas.uk"]},
        }
        assert conditions[1]["Field"] == "source-ip"
        for value in conditions[1]["SourceIpConfig"]["Values"]:
            position, reference = value["Fn::Select"]
            positions.append(position)
            references.add(reference["Ref"])
    assert positions == list(range(OPS_ALLOWLIST_SIZE))
    assert len(references) == 1
    assert app["Parameters"][references.pop()] == {
        "Type": "AWS::SSM::Parameter::Value<List<String>>",
        "Default": "/policy_atlas_v3/ops/allowed_cidrs",
    }
    ops_record = next(
        resource for _, resource in _resources(app, "AWS::Route53::RecordSet")
        if resource["Properties"]["Name"] == "ops.v3.policyatlas.uk."
    )
    assert ops_record["Properties"]["Type"] == "A"


@pytest.mark.parametrize("allowlist_size", [0, 9, "5"])
def test_ops_rejects_an_allowlist_size_outside_the_cap(allowlist_size):
    with pytest.raises(ValueError, match="ops_allowlist_size"):
        PolicyAtlasStack(
            cdk.App(), "InvalidOpsAllowlist", pa_config=PA_CONFIG,
            certificate=CERT_STACK.certificate, env=ENV, env_name=ENV_NAME, writer_max_connections=WRITER_MAX_CONNECTIONS,
            ops_allowlist_size=allowlist_size,
        )


def test_cognito_hosted_ui_uses_the_fixed_prefix():
    _, domain = _resources(TEMPLATES["app"], "AWS::Cognito::UserPoolDomain")[0]
    assert domain["Properties"]["Domain"] == "policy-atlas-v3"


def test_cognito_auth_uses_supplied_public_and_hosted_ui_domains():
    app = cdk.App()
    stack = cdk.Stack(app, "ConfigurableCognitoStack")
    CognitoAuth(
        stack,
        "CognitoAuth",
        domain_name="policy.example.test",
        domain_prefix="policy-atlas-production-test",
    )
    template = Template.from_stack(stack).to_json()

    _, client = _resources(template, "AWS::Cognito::UserPoolClient")[0]
    urls = ["https://policy.example.test", "https://policy.example.test/"]
    assert client["Properties"]["CallbackURLs"] == urls
    assert client["Properties"]["LogoutURLs"] == urls

    _, domain = _resources(template, "AWS::Cognito::UserPoolDomain")[0]
    assert domain["Properties"]["Domain"] == "policy-atlas-production-test"


def _distribution_config(template: dict) -> dict:
    _, distribution = _resources(template, "AWS::CloudFront::Distribution")[0]
    return distribution["Properties"]["DistributionConfig"]


def test_cloudfront_uses_oac_with_spa_fallback_and_certificate():
    app_template = TEMPLATES["app"]
    # One origin access control each for the site bucket and the picture bucket.
    assert len(_resources(app_template, "AWS::CloudFront::OriginAccessControl")) == 2
    assert not _resources(app_template, "AWS::CloudFront::CloudFrontOriginAccessIdentity")

    _, distribution = _resources(app_template, "AWS::CloudFront::Distribution")[0]
    config = distribution["Properties"]["DistributionConfig"]
    assert config["Aliases"] == ["v3.policyatlas.uk", "www.v3.policyatlas.uk"]
    assert config["DefaultRootObject"] == "index.html"
    assert "PaV3CertStack" in json.dumps(
        config["ViewerCertificate"]["AcmCertificateArn"]
    )
    assert [origin["DomainName"]["Fn::GetAtt"][0][:-8] for origin in config["Origins"]] == [
        "FrontendBucket", "EmailImageBucket",
    ]
    assert all("OriginAccessControlId" in origin for origin in config["Origins"])
    assert [behavior["PathPattern"] for behavior in config["CacheBehaviors"]] == [
        "/index.html", "/email-images/*",
    ]
    # Every behaviour uses the one custom headers policy.
    security_headers_policy_id = config["DefaultCacheBehavior"]["ResponseHeadersPolicyId"]
    assert security_headers_policy_id != "67f7725c-6f97-4210-82d7-5512b31e9d03"
    assert all(
        behavior["ResponseHeadersPolicyId"] == security_headers_policy_id
        for behavior in config["CacheBehaviors"]
    )
    assert security_headers_policy_id in [
        {"Ref": logical_id}
        for logical_id, _ in _resources(app_template, "AWS::CloudFront::ResponseHeadersPolicy")
    ]
    assert {
        (response["ErrorCode"], response["ResponseCode"], response["ResponsePagePath"])
        for response in config["CustomErrorResponses"]
    } == {
        (403, 200, "/index.html"),
        (404, 200, "/index.html"),
    }

    # Plain-HTTP requests are redirected to HTTPS on every behaviour, and the
    # oldest accepted TLS version is pinned.
    assert config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] == "redirect-to-https"
    assert all(
        behavior["ViewerProtocolPolicy"] == "redirect-to-https"
        for behavior in config["CacheBehaviors"]
    )
    assert config["ViewerCertificate"]["MinimumProtocolVersion"] == "TLSv1.2_2021"

    index_behavior = next(b for b in config["CacheBehaviors"] if b["PathPattern"] == "/index.html")
    index_policy_id, index_policy = _resources(app_template, "AWS::CloudFront::CachePolicy")[0]
    assert index_behavior["CachePolicyId"] == {"Ref": index_policy_id}
    assert index_policy["Properties"]["CachePolicyConfig"]["MaxTTL"] == 60

    # With pictures switched off: only the site bucket's origin and behaviours.
    off_template = EMAIL_SWITCHES_OFF_APP_TEMPLATE
    assert len(_resources(off_template, "AWS::CloudFront::OriginAccessControl")) == 1
    off_config = _distribution_config(off_template)
    assert len(off_config["Origins"]) == 1
    assert [behavior["PathPattern"] for behavior in off_config["CacheBehaviors"]] == ["/index.html"]


def test_frontend_apex_and_www_have_a_and_aaaa_cloudfront_aliases():
    distribution_id = _resources(
        TEMPLATES["app"], "AWS::CloudFront::Distribution"
    )[0][0]
    cloudfront_aliases = [
        resource["Properties"]
        for _, resource in _resources(TEMPLATES["app"], "AWS::Route53::RecordSet")
        if resource["Properties"].get("AliasTarget", {}).get("DNSName")
        == {"Fn::GetAtt": [distribution_id, "DomainName"]}
    ]
    names_to_types = {}
    for record in cloudfront_aliases:
        names_to_types.setdefault(record["Name"], set()).add(record["Type"])
    assert names_to_types == {
        "v3.policyatlas.uk.": {"A", "AAAA"},
        "www.v3.policyatlas.uk.": {"A", "AAAA"},
    }


def _bucket_deletion_policies(template: dict) -> dict[str, str]:
    """Map each bucket's role (its logical id without the hash) to its deletion policy."""
    return {
        logical_id[:-8]: bucket["DeletionPolicy"]
        for logical_id, bucket in _resources(template, "AWS::S3::Bucket")
    }


def test_frontend_and_fonts_buckets_are_private_and_fonts_are_destroyed():
    buckets = _resources(TEMPLATES["app"], "AWS::S3::Bucket")
    assert all(
        bucket["Properties"]["PublicAccessBlockConfiguration"] == {
            "BlockPublicAcls": True,
            "BlockPublicPolicy": True,
            "IgnorePublicAcls": True,
            "RestrictPublicBuckets": True,
        }
        for _, bucket in buckets
    )
    # Users' uploads and announcement pictures have their own tests (in
    # test_service_wiring and test_email); both are retained.
    assert _bucket_deletion_policies(TEMPLATES["app"]) == {
        "FrontendBucket": "Retain",
        "FontsBucket": "Delete",
        "UploadsBucket": "Retain",
        "EmailImageBucket": "Retain",
    }
    # With pictures switched off there is no picture bucket.
    assert _bucket_deletion_policies(EMAIL_SWITCHES_OFF_APP_TEMPLATE) == {
        "FrontendBucket": "Retain",
        "FontsBucket": "Delete",
        "UploadsBucket": "Retain",
    }


def test_auth_and_deploy_ssm_exports_are_present():
    parameter_names = {
        resource["Properties"]["Name"]
        for _, resource in _resources(TEMPLATES["app"], "AWS::SSM::Parameter")
    }
    assert {
        "/policy_atlas_v3/auth/user_pool_id",
        "/policy_atlas_v3/auth/issuer",
        "/policy_atlas_v3/auth/jwks_url",
        "/policy_atlas_v3/auth/client_id",
        "/policy_atlas_v3/auth/hosted_domain",
        "/policy_atlas_v3/deploy/frontend_bucket_name",
        "/policy_atlas_v3/deploy/fonts_bucket_name",
        "/policy_atlas_v3/deploy/distribution_id",
        "/policy_atlas_v3/deploy/ops_service_name",
        "/policy_atlas_v3/deploy/ops_target_group_arn",
        "/policy_atlas_v3/deploy/ops_db_secret_arn",
        "/policy_atlas_v3/deploy/ops_domain",
    } <= parameter_names


def test_ops_database_secret_has_only_the_generated_password_shape():
    _, secret = next(
        item for item in _resources(TEMPLATES["app"], "AWS::SecretsManager::Secret")
        if item[1]["Properties"].get("Name") == "policy_atlas_v3/ops_db"
    )
    generator = secret["Properties"]["GenerateSecretString"]
    assert generator == {
        "ExcludePunctuation": True,
        "GenerateStringKey": "password",
        "PasswordLength": 40,
        "SecretStringTemplate": '{"username": "pa_ops"}',
    }


def test_www_requests_are_redirected_to_the_apex():
    functions = _resources(TEMPLATES["app"], "AWS::CloudFront::Function")
    assert len(functions) == 1
    function_id, function = functions[0]
    code = function["Properties"]["FunctionCode"]
    assert "www." in code and "301" in code

    redirect = [{
        "EventType": "viewer-request",
        "FunctionARN": {"Fn::GetAtt": [function_id, "FunctionARN"]},
    }]
    # The site's pages redirect; announcement pictures are served on either host.
    config = _distribution_config(TEMPLATES["app"])
    associations = {
        behavior.get("PathPattern", "default"): behavior.get("FunctionAssociations")
        for behavior in [config["DefaultCacheBehavior"], *config["CacheBehaviors"]]
    }
    assert associations == {"default": redirect, "/index.html": redirect, "/email-images/*": None}


def test_cert_stack_is_dns_validated_for_the_apex_and_www():
    _, certificate = _resources(TEMPLATES["cert"], "AWS::CertificateManager::Certificate")[0]
    properties = certificate["Properties"]
    assert properties["DomainName"] == "v3.policyatlas.uk"
    assert properties["SubjectAlternativeNames"] == ["www.v3.policyatlas.uk"]
    assert properties["ValidationMethod"] == "DNS"


def test_cert_stack_uses_its_namespaced_cloudformation_id():
    manifest_path = Path(ASSEMBLY.directory) / "manifest.json"
    artifacts = json.loads(manifest_path.read_text())["artifacts"]
    assert "PaV3CertStack" in artifacts


def _firewall_hosts(template: dict) -> list[str]:
    _, acl = _resources(template, "AWS::WAFv2::WebACL")[0]
    general = next(rule for rule in acl["Properties"]["Rules"] if rule["Name"] == "general-rate")
    scope = general["Statement"]["RateBasedStatement"]["ScopeDownStatement"]
    return [item["ByteMatchStatement"]["SearchString"] for item in scope["OrStatement"]["Statements"]]


def test_firewall_covers_the_api_and_ops_hosts_and_metabase_where_it_is_deployed():
    # The Metabase name is the one its own listener rule routes on.
    assert _firewall_hosts(TEMPLATES["app"]) == [
        "api.v3.policyatlas.uk", "ops.v3.policyatlas.uk", "metabase.v3.policyatlas.uk",
    ]
    # No `metabase_host`: an environment without the analytics stack.
    assert _firewall_hosts(ENFORCE_APP_TEMPLATE) == [
        "api.v3.policyatlas.uk", "ops.v3.policyatlas.uk",
    ]


def test_the_stacks_that_read_the_alarm_topic_deploy_after_the_network_stack(tmp_path):
    # The real app (infra/app.py) for production: the database and app stacks
    # read the alarm topic's Parameter Store value, which the network stack writes.
    import os
    import subprocess
    import sys

    out = tmp_path / "cdk.out"
    env = {**os.environ, "CDK_DEFAULT_ACCOUNT": "111111111111", "CDK_OUTDIR": str(out),
           "JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION": "1"}
    context = {"env_name": "prod", "stage": "all", "ops_allowlist_size": "1", "metabase_allowlist_size": "1"}
    env["CDK_CONTEXT_JSON"] = json.dumps(context)
    subprocess.run([sys.executable, "app.py"], cwd=Path(__file__).resolve().parents[2], env=env, check=True,
                   capture_output=True)
    artifacts = json.loads((out / "manifest.json").read_text())["artifacts"]
    for stack in ("PaV3DatabaseStack", "PaV3AppStack"):
        assert "PaV3NetworkStack" in artifacts[stack].get("dependencies", []), stack
