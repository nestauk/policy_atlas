"""Assertions for the Policy Atlas API and migration task wiring."""
import json

import pytest
import tomllib
from pathlib import Path

from infra.policy_atlas_stack import route_models
from tests.unit.test_synth import (
    ANNOUNCEMENTS_APP_TEMPLATE, BEDROCK_APP_TEMPLATE, EMAIL_SWITCHES_OFF_APP_TEMPLATE,
    OPENAI_APP_TEMPLATE, PROD_APP_TEMPLATE, RUN_QUEUE_SETTINGS, SERVICE_MODE_APP_TEMPLATE,
    TEMPLATES, _resources,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

# Every in-app feedback element (FEEDBACK_ELEMENTS in the API settings). All of
# them are on for staging.
STAGING_FEEDBACK = (
    "citation_flag,missing_paper,use_intent,use_intent_toc,use_intent_scoping,"
    "use_follow_up,claim_flag,problem_report,onboarding,rating_chat,rating_section,"
    "rating_finding,rating_toc_link,rating_assessment,rating_source"
)


API_ENVIRONMENT_NAMES = {
    "OIDC_ISSUER",
    "OIDC_JWKS_URL",
    "OIDC_CLIENT_ID",
    "APP_ORIGIN",
    "PA_BACKEND_MODE",
    "RUN_EXECUTOR_MAX",
    "RUN_CEILING",
    "RUNS_PER_USER",
    "TASK_QUOTA_PER_YEAR",
    "FORWARDED_ALLOW_IPS",
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LANGFUSE_TRACING_ENVIRONMENT",
    "POLICY_ATLAS_MODEL_ROUTE",
    "POLICY_ATLAS_UPLOAD_BUCKET",
    "POLICY_ATLAS_FEEDBACK",
    "POLICY_ATLAS_CORRECTION_SCORES",
    "POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS",
    "POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS",
    "POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE",
    "POLICY_ATLAS_VERSION",
    "POLICY_ATLAS_FEATURES_ON",
    "POLICY_ATLAS_INGEST_MODE",
    "POLICY_ATLAS_INGEST_QUEUE_URL",
    "POSTHOG_HOST",
    "WORKER_MODE",
    "DRAIN_SECONDS",
    "RUN_RESUME",
    "EVENTS_NOTIFY",
    "TOKEN_DAY_CAP",
    "TOKEN_DAY_SHARE",
    "METRICS_NAMESPACE",
    "METRICS_ENVIRONMENT",
    # The limits block of the config: every key staging sets (not INGEST_SLOTS,
    # which defaults by processor count).
    "READ_SLOTS",
    "CLASSIFY_SLOTS",
    "INGEST_THREADS",
    "OPTION_SEARCH_WIDTH",
    "TOC_ITEM_WIDTH",
    "ASSESS_WIDTH",
    "OPTION_SEARCH_JOIN_TIMEOUT_S",
    "TOC_JOIN_FLOOR_S",
    "TOC_JOIN_ROUND_S",
    "ASSESS_WALK_LIMIT_S",
    "ASSESS_WAIT_CEILING_S",
    # Tracing (on in staging's config).
    "TRACE_MODEL_IO",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_PROTOCOL",
    "OTEL_SERVICE_NAME",
    "OTEL_RESOURCE_ATTRIBUTES",
}
# The worker walks runs as the API does, so it gets the API's map without the
# names that only serve web requests (in-app feedback is read by API routes only).
WORKER_ENVIRONMENT_NAMES = API_ENVIRONMENT_NAMES - {
    "OIDC_ISSUER", "OIDC_JWKS_URL", "OIDC_CLIENT_ID", "APP_ORIGIN", "FORWARDED_ALLOW_IPS",
    "POLICY_ATLAS_FEEDBACK", "POLICY_ATLAS_CORRECTION_SCORES",
    "POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS", "POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS",
    "POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE", "POLICY_ATLAS_VERSION",
}
APP_SECRET_NAMES = {
    "OPENAI_API_KEY",
    "OPENALEX_EMAIL",
    "OPENALEX_API_KEY",
    "OVERTON_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_HOST",
    "POSTHOG_PROJECT_TOKEN",
}
OPS_ENVIRONMENT_NAMES = {
    "OIDC_ISSUER", "OIDC_JWKS_URL", "OIDC_CLIENT_ID", "APP_ORIGIN", "PUBLIC_SITE_URL",
    "POLICY_ATLAS_SERVICE_ROLE", "POLICY_ATLAS_SELF_SIGNUP",
    "POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR", "OPS_UI_DIR",
    "OPS_CONTENT_SECURITY_POLICY", "OPS_CSP_MODE",
    "RUNS_PER_USER", "TASK_QUOTA_PER_YEAR", "POLICY_ATLAS_FEATURES_ON", "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW", "FORWARDED_ALLOW_IPS", "LOG_LEVEL", "LOG_FORMAT", "PA_BACKEND_MODE",
}

# Set on the ops container only when email.announcements is true. The first three
# are also set on the API container when email.problem_reports is true, with
# PUBLIC_SITE_URL (the ops container always has that one).
ANNOUNCEMENT_ENVIRONMENT = {
    "ANNOUNCEMENT_FROM_ADDRESS": "Policy Atlas <updates@v3.policyatlas.uk>",
    "ANNOUNCEMENT_REPLY_TO": "policyatlas@nesta.org.uk",
    "PUBLIC_API_URL": "https://api.v3.policyatlas.uk",
    "ANNOUNCEMENT_IMAGE_BUCKET": None,
}


def _task_definition(family: str, template: dict | None = None) -> dict:
    """Return the synthesized ECS task definition having ``family``."""
    return next(
        resource["Properties"]
        for _, resource in _resources(template or TEMPLATES["app"], "AWS::ECS::TaskDefinition")
        if resource["Properties"]["Family"] == family
    )


def _container(task_definition: dict) -> dict:
    """Return the only application container in a task definition (not the tracing agent)."""
    containers = [
        container for container in task_definition["ContainerDefinitions"]
        if container["Name"] != "cloudwatch-agent"
    ]
    assert len(containers) == 1
    return containers[0]


def _secret_map(container: dict) -> dict[str, object]:
    """Map synthesized ECS secret environment names to their references."""
    return {secret["Name"]: secret["ValueFrom"] for secret in container["Secrets"]}


def test_api_container_has_the_complete_deployed_plain_environment_map():
    api_container = _container(_task_definition("policy-atlas-v3-api", OPENAI_APP_TEMPLATE))
    environment = {
        item["Name"]: item["Value"] for item in api_container["Environment"]
    }
    # The committed config has problem report email on: the four sender settings.
    sender_names = (set(ANNOUNCEMENT_ENVIRONMENT) - {"ANNOUNCEMENT_IMAGE_BUCKET"}) | {
        "PUBLIC_SITE_URL"
    }
    assert set(environment) == API_ENVIRONMENT_NAMES | sender_names
    assert environment["APP_ORIGIN"] == "https://v3.policyatlas.uk"
    assert environment["PA_BACKEND_MODE"] == "live"
    assert environment["RUN_EXECUTOR_MAX"] == "5"
    assert environment["RUN_CEILING"] == "15"
    assert environment["RUNS_PER_USER"] == "3"
    assert environment["TASK_QUOTA_PER_YEAR"] == "50"
    assert environment["FORWARDED_ALLOW_IPS"] == "1.2.3.4/5"
    assert environment["DB_POOL_SIZE"] == "15"
    assert environment["DB_MAX_OVERFLOW"] == "10"
    assert environment["LOG_LEVEL"] == "INFO"
    assert environment["LOG_FORMAT"] == "json"
    assert environment["LANGFUSE_TRACING_ENVIRONMENT"] == "staging"
    assert environment["POLICY_ATLAS_MODEL_ROUTE"] == "openai-direct"
    assert environment["POLICY_ATLAS_INGEST_MODE"] == "queued"
    assert "IngestQueue" in json.dumps(environment["POLICY_ATLAS_INGEST_QUEUE_URL"])
    assert environment["POLICY_ATLAS_UPLOAD_BUCKET"] == {"Ref": _uploads_bucket_id()}
    assert environment["WORKER_MODE"] == "service"
    assert environment["DRAIN_SECONDS"] == "300"
    assert environment["RUN_RESUME"] == "1"
    assert environment["EVENTS_NOTIFY"] == "1"
    assert environment["TOKEN_DAY_CAP"] == "600000000"
    assert environment["TOKEN_DAY_SHARE"] == "0.85"
    assert environment["METRICS_NAMESPACE"] == "PolicyAtlas"
    assert environment["METRICS_ENVIRONMENT"] == "staging"
    assert environment["READ_SLOTS"] == "6"
    assert environment["ASSESS_WAIT_CEILING_S"] == "43200"
    assert environment["POLICY_ATLAS_FEEDBACK"] == STAGING_FEEDBACK
    assert environment["POLICY_ATLAS_CORRECTION_SCORES"] == "0"
    assert environment["POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS"] == "21"
    assert environment["POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS"] == "180"
    assert environment["POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE"] == "2026-12-09"
    assert environment["POLICY_ATLAS_VERSION"] == ""


def test_only_the_limits_present_in_config_reach_the_containers():
    production = _environment("policy-atlas-v3-api", PROD_APP_TEMPLATE)
    assert (production["READ_SLOTS"], production["CLASSIFY_SLOTS"]) == ("12", "48")
    assert "INGEST_SLOTS" not in production
    assert "INGEST_SLOTS" not in _environment("policy-atlas-v3-worker", PROD_APP_TEMPLATE)


def test_run_queue_settings_reach_both_containers_only_when_config_sets_them():
    expected = {name.upper(): str(value) for name, value in RUN_QUEUE_SETTINGS.items()}
    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        environment = _environment(family, SERVICE_MODE_APP_TEMPLATE)
        assert {name: environment.get(name) for name in expected} == expected
        # Production sets the ceiling and none of the queue's timings.
        production = _environment(family, PROD_APP_TEMPLATE)
        assert production["RUN_CEILING"] == "30"
        assert not (set(expected) - {"RUN_CEILING"}) & set(production)


def test_each_environment_passes_its_own_token_cap_to_the_api_and_the_workers():
    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        production = _environment(family, PROD_APP_TEMPLATE)
        assert (production["TOKEN_DAY_CAP"], production["TOKEN_DAY_SHARE"]) == (
            "1825000000", "0.85",
        )


# Each tier's widest single call site (backend core/limits.py WIDEST_CALL_SITE):
# a model-call limit is never set under it.
WIDEST_CALL_SITE = {
    "model_calls_fast": 48, "model_calls_standard": 16,
    "model_calls_frontier": 16, "model_calls_embed": 8,
}


def test_staging_limits_are_half_of_production_never_under_the_floor():
    environments = json.loads((REPO_ROOT / "infra" / "pa_config.json").read_text())
    staging, production = (
        environments[name]["policy_atlas_config"]["backend"]["limits"] for name in ("staging", "prod")
    )
    assert set(staging) == set(production)
    for name, value in production.items():
        if name.endswith("_s"):
            assert staging[name] == value, name
        else:
            floor = WIDEST_CALL_SITE.get(name, 1 if name == "ingest_threads" else 4)
            assert staging[name] == max(value // 2, floor), name


def test_worker_container_walks_runs_with_the_api_settings_and_its_own_pool():
    worker = _task_definition("policy-atlas-v3-worker", OPENAI_APP_TEMPLATE)
    assert (worker["Cpu"], worker["Memory"]) == ("2048", "8192")
    container = _container(worker)
    assert container["Command"] == ["python", "-m", "policy_atlas.worker"]
    assert "PortMappings" not in container
    assert container["StopTimeout"] == 120
    assert container["HealthCheck"]["Command"] == [
        "CMD", "python", "-m", "policy_atlas.worker", "--healthy",
    ]
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert set(environment) == WORKER_ENVIRONMENT_NAMES
    assert (environment["DB_POOL_SIZE"], environment["DB_MAX_OVERFLOW"]) == ("10", "5")
    api = _environment("policy-atlas-v3-api", OPENAI_APP_TEMPLATE)
    shared = WORKER_ENVIRONMENT_NAMES - {"DB_POOL_SIZE", "DB_MAX_OVERFLOW", "OTEL_SERVICE_NAME"}
    assert {name: environment[name] for name in shared} == {name: api[name] for name in shared}
    assert set(_secret_map(container)) == set(_secret_map(_container(
        _task_definition("policy-atlas-v3-api", OPENAI_APP_TEMPLATE))))


def test_worker_task_role_may_protect_only_tasks_in_its_cluster():
    role = _task_definition("policy-atlas-v3-worker")["TaskRoleArn"]["Fn::GetAtt"][0]
    statements = [
        statement
        for _, policy in _resources(TEMPLATES["app"], "AWS::IAM::Policy")
        if policy["Properties"]["Roles"] == [{"Ref": role}]
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
    ]
    (protection,) = [s for s in statements if any(a.startswith("ecs:") for a in s["Action"])]
    assert sorted(protection["Action"]) == ["ecs:GetTaskProtection", "ecs:UpdateTaskProtection"]
    rendered = json.dumps(protection["Resource"])
    assert ":task/" in rendered and "PolicyAtlasCluster" in rendered


def test_feedback_is_on_for_staging_and_for_prod():
    """Both environments have every element on. An owner turns an element off
    by taking its name out of the list."""
    config = json.loads((REPO_ROOT / "infra/pa_config.json").read_text())
    assert {env: config[env]["policy_atlas_config"]["backend"]["feedback"] for env in config} == {
        "staging": STAGING_FEEDBACK,
        "prod": STAGING_FEEDBACK,
    }
    # The scores of users' corrections are off too.
    assert not any(
        config[env]["policy_atlas_config"]["backend"]["correction_scores"] for env in config
    )


def _environment(family: str, template: dict) -> dict[str, object]:
    """The plain environment map of the only container in ``family``."""
    container = _container(_task_definition(family, template))
    return {item["Name"]: item["Value"] for item in container["Environment"]}


def test_both_services_start_with_the_same_features_in_each_environment():
    """All three on staging, Evidence search only on production, on the API and the ops server."""
    expected = {
        "staging": "evidence_search,options_scoping,theory_of_change",
        "prod": "evidence_search",
    }
    for env_name, template in (("staging", TEMPLATES["app"]), ("prod", PROD_APP_TEMPLATE)):
        for service in ("api", "ops"):
            environment = _environment(f"policy-atlas-v3-{service}", template)
            assert environment["POLICY_ATLAS_FEATURES_ON"] == expected[env_name], (env_name, service)


def test_the_self_signup_sweep_runs_on_production_only():
    expected = {"staging": "0", "prod": "1"}
    for env_name, template in (("staging", TEMPLATES["app"]), ("prod", PROD_APP_TEMPLATE)):
        environment = _environment("policy-atlas-v3-ops", template)
        assert environment["POLICY_ATLAS_SELF_SIGNUP"] == expected[env_name], env_name


def _image_bucket_id(template: dict) -> str:
    """The logical id of the announcement picture bucket."""
    return next(
        logical_id
        for logical_id, _ in _resources(template, "AWS::S3::Bucket")
        if logical_id.startswith("EmailImageBucket")
    )


def _uploads_bucket_id(template: dict | None = None) -> str:
    """The logical id of the uploads bucket."""
    return next(
        name
        for name, resource in _resources(template or TEMPLATES["app"], "AWS::S3::Bucket")
        if resource["Properties"].get("BucketName") == "policy-atlas-v3-staging-uploads"
    )


def test_the_uploads_bucket_is_private_encrypted_https_only_and_retained():
    template = TEMPLATES["app"]
    bucket_id = _uploads_bucket_id()
    bucket = template["Resources"][bucket_id]
    assert bucket["DeletionPolicy"] == "Retain" and bucket["UpdateReplacePolicy"] == "Retain"
    properties = bucket["Properties"]
    assert properties["PublicAccessBlockConfiguration"] == {
        "BlockPublicAcls": True,
        "BlockPublicPolicy": True,
        "IgnorePublicAcls": True,
        "RestrictPublicBuckets": True,
    }
    rules = properties["BucketEncryption"]["ServerSideEncryptionConfiguration"]
    assert rules[0]["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
    assert "VersioningConfiguration" not in properties
    # A bucket policy refuses any request that is not over HTTPS.
    policy = next(
        resource["Properties"]["PolicyDocument"]["Statement"]
        for _, resource in _resources(template, "AWS::S3::BucketPolicy")
        if resource["Properties"]["Bucket"] == {"Ref": bucket_id}
    )
    assert any(
        statement["Effect"] == "Deny"
        and statement["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
        for statement in policy
    )


def test_only_the_api_and_worker_task_roles_may_use_the_uploads_bucket_under_tasks():
    template = TEMPLATES["app"]
    bucket_id = _uploads_bucket_id()
    granted = [
        resource
        for _, resource in _resources(template, "AWS::IAM::Policy")
        if bucket_id in str(resource["Properties"]["PolicyDocument"])
    ]
    assert len(granted) == 2
    walkers = {
        _task_definition(family)["TaskRoleArn"]["Fn::GetAtt"][0]
        for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker")
    }
    assert {policy["Properties"]["Roles"][0]["Ref"] for policy in granted} == walkers
    assert all(len(policy["Properties"]["Roles"]) == 1 for policy in granted)
    for policy in granted:
        statements = policy["Properties"]["PolicyDocument"]["Statement"]
        objects = [s for s in statements if "s3:PutObject" in s["Action"]]
        assert objects and all("/tasks/*" in str(s["Resource"]) for s in objects)


def test_api_container_references_database_and_app_secrets_without_values():
    secrets = _secret_map(_container(_task_definition("policy-atlas-v3-api", OPENAI_APP_TEMPLATE)))
    assert set(secrets) == {"DATABASE_URL", *APP_SECRET_NAMES}

    database_reference = json.dumps(secrets["DATABASE_URL"])
    assert "db_connection_string" in database_reference
    for name in APP_SECRET_NAMES:
        reference = json.dumps(secrets[name])
        assert name in reference
        assert "policy_atlas_v3/app" in reference

    # ECS Secret ValueFrom entries must be Secrets Manager references (an ARN
    # string or an Fn:: structure that mentions the secret), never an inlined
    # literal value.
    for reference in secrets.values():
        rendered = json.dumps(reference)
        assert "secretsmanager" in rendered or "Fn::" in rendered or "Ref" in rendered


def test_ops_container_has_the_complete_least_privilege_environment_and_secret_map():
    container = _container(_task_definition("policy-atlas-v3-ops"))
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    # The committed config has announcements on.
    assert set(environment) == OPS_ENVIRONMENT_NAMES | set(ANNOUNCEMENT_ENVIRONMENT)
    assert environment == {
        **ANNOUNCEMENT_ENVIRONMENT,
        "ANNOUNCEMENT_IMAGE_BUCKET": {"Ref": _image_bucket_id(TEMPLATES["app"])},
        "OIDC_ISSUER": environment["OIDC_ISSUER"],
        "OIDC_JWKS_URL": environment["OIDC_JWKS_URL"],
        "OIDC_CLIENT_ID": environment["OIDC_CLIENT_ID"],
        "APP_ORIGIN": "https://ops.v3.policyatlas.uk",
        # The public site, from domain_name: invite-link addresses and announcement email.
        "PUBLIC_SITE_URL": "https://v3.policyatlas.uk",
        "POLICY_ATLAS_SERVICE_ROLE": "ops",
        # Staging has self-signup off in the committed config; production has it on.
        "POLICY_ATLAS_SELF_SIGNUP": "0",
        "POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR": "100",
        "OPS_UI_DIR": "/app/ops-ui",
        # No API origin and no CAPTCHA hosts: the ops pages call only their
        # own host and the sign-in service.
        "OPS_CONTENT_SECURITY_POLICY": (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self'; "
            "connect-src 'self' https://cognito-idp.eu-west-2.amazonaws.com "
            "https://policy-atlas-v3.auth.eu-west-2.amazoncognito.com "
            "https://auth.v3.policyatlas.uk; "
            "frame-src 'self' https://policy-atlas-v3.auth.eu-west-2.amazoncognito.com "
            "https://auth.v3.policyatlas.uk; "
            "frame-ancestors 'none'; form-action 'self'; object-src 'none'; base-uri 'self'"
        ),
        "OPS_CSP_MODE": "enforce",
        "RUNS_PER_USER": "3",
        "TASK_QUOTA_PER_YEAR": "50",
        "POLICY_ATLAS_FEATURES_ON": "evidence_search,options_scoping,theory_of_change",
        "DB_POOL_SIZE": "5",
        "DB_MAX_OVERFLOW": "5",
        "FORWARDED_ALLOW_IPS": "1.2.3.4/5",
        "LOG_LEVEL": "INFO",
        "LOG_FORMAT": "json",
        "PA_BACKEND_MODE": "stub",
    }
    secrets = _secret_map(container)
    assert set(secrets) == {"DATABASE_URL"}
    assert "OpsDbSecret" in json.dumps(secrets["DATABASE_URL"])
    assert "db_connection_string" in json.dumps(secrets["DATABASE_URL"])


def test_sender_settings_reach_the_ops_and_api_containers_only_when_switched_on():
    ops = _container(_task_definition("policy-atlas-v3-ops", ANNOUNCEMENTS_APP_TEMPLATE))
    environment = {item["Name"]: item["Value"] for item in ops["Environment"]}
    assert set(environment) == OPS_ENVIRONMENT_NAMES | set(ANNOUNCEMENT_ENVIRONMENT)
    bucket_id = _image_bucket_id(ANNOUNCEMENTS_APP_TEMPLATE)
    assert {name: environment[name] for name in ANNOUNCEMENT_ENVIRONMENT} == {
        **ANNOUNCEMENT_ENVIRONMENT, "ANNOUNCEMENT_IMAGE_BUCKET": {"Ref": bucket_id},
    }
    # The API (problem report email) gets the four sender settings, never the bucket.
    api = _container(_task_definition("policy-atlas-v3-api", ANNOUNCEMENTS_APP_TEMPLATE))
    api_environment = {item["Name"]: item["Value"] for item in api["Environment"]}
    assert {
        name: api_environment.get(name) for name in ANNOUNCEMENT_ENVIRONMENT
    } == ANNOUNCEMENT_ENVIRONMENT
    assert api_environment["PUBLIC_SITE_URL"] == "https://v3.policyatlas.uk"
    # Switched off: the ops container has exactly its base settings, the API has none.
    off = _container(_task_definition("policy-atlas-v3-ops", EMAIL_SWITCHES_OFF_APP_TEMPLATE))
    assert {item["Name"] for item in off["Environment"]} == OPS_ENVIRONMENT_NAMES
    api_off = _container(_task_definition("policy-atlas-v3-api", EMAIL_SWITCHES_OFF_APP_TEMPLATE))
    assert not {item["Name"] for item in api_off["Environment"]} & (
        set(ANNOUNCEMENT_ENVIRONMENT) | {"PUBLIC_SITE_URL"}
    )


def test_ops_and_api_task_roles_hold_only_their_expected_cognito_permissions():
    policies = _resources(TEMPLATES["app"], "AWS::IAM::Policy")
    api_role = _task_definition("policy-atlas-v3-api")["TaskRoleArn"]["Fn::GetAtt"][0]
    ops_role = _task_definition("policy-atlas-v3-ops")["TaskRoleArn"]["Fn::GetAtt"][0]
    api_actions = []
    ops_actions = []
    for _, policy in policies:
        roles = policy["Properties"]["Roles"]
        # CloudFormation writes one action as a plain string, several as a list.
        all_actions = [
            action
            for statement in policy["Properties"]["PolicyDocument"]["Statement"]
            for action in (
                [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
            )
        ]
        assert "*" not in all_actions and "cognito-idp:*" not in all_actions
        actions = [action for action in all_actions if action.startswith("cognito-idp:")]
        if {"Ref": api_role} in roles:
            api_actions.extend(actions)
        if {"Ref": ops_role} in roles:
            ops_actions.extend(actions)
            for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
                if any(str(a).startswith("cognito-idp:") for a in (
                    [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
                )):
                    # Scoped to the pool, never a wildcard resource.
                    assert "Arn" in json.dumps(statement["Resource"]) and "UserPool" in json.dumps(statement["Resource"])
                    assert statement["Resource"] != "*"
    assert not api_actions
    assert sorted(ops_actions) == sorted([
        "cognito-idp:AdminCreateUser", "cognito-idp:AdminGetUser",
        "cognito-idp:ListUsers", "cognito-idp:AdminDisableUser",
        "cognito-idp:AdminUserGlobalSignOut", "cognito-idp:AdminEnableUser",
    ])


def test_bedrock_route_adds_only_the_bedrock_key_from_the_app_secret():
    """A Bedrock route passes AWS_BEARER_TOKEN_BEDROCK; OpenAI direct does not."""
    container = _container(_task_definition("policy-atlas-v3-api", BEDROCK_APP_TEMPLATE))
    environment = {item["Name"]: item["Value"] for item in container["Environment"]}
    assert environment["POLICY_ATLAS_MODEL_ROUTE"] == "bedrock"
    secrets = _secret_map(container)
    assert set(secrets) == {"DATABASE_URL", *APP_SECRET_NAMES, "AWS_BEARER_TOKEN_BEDROCK"}
    reference = json.dumps(secrets["AWS_BEARER_TOKEN_BEDROCK"])
    assert "AWS_BEARER_TOKEN_BEDROCK" in reference
    assert "policy_atlas_v3/app" in reference


BEDROCK_ACTIONS = {
    "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:CallWithBearerToken",
}


def _role_statements(template: dict, family: str) -> list[dict]:
    """Every policy statement on the task role of ``family``."""
    role = _task_definition(family, template)["TaskRoleArn"]["Fn::GetAtt"][0]
    return [
        statement
        for _, policy in _resources(template, "AWS::IAM::Policy")
        if {"Ref": role} in policy["Properties"]["Roles"]
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
    ]


def _bedrock_statements(template: dict, family: str) -> list[dict]:
    return [
        statement
        for statement in _role_statements(template, family)
        if any(str(action).startswith("bedrock") for action in (
            [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]
        ))
    ]


def _assert_key_from_role(template: dict) -> None:
    """The API and worker make their Bedrock key from the task role, with the route's rights only."""
    models = route_models("bedrock")
    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        container = _container(_task_definition(family, template))
        environment = {item["Name"]: item["Value"] for item in container["Environment"]}
        assert environment["POLICY_ATLAS_BEDROCK_KEY_SOURCE"] == "role"
        assert "AWS_BEARER_TOKEN_BEDROCK" not in _secret_map(container)

        statements = _bedrock_statements(template, family)
        actions = {
            action
            for statement in statements
            for action in ([statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])
        }
        assert actions == BEDROCK_ACTIONS
        rendered = json.dumps(statements)
        for model in models:
            assert f"inference-profile/{model}" in rendered
        # A key made from the role is refused without the default project's invoke right.
        assert ":project/default" in rendered
        for statement in statements:
            if statement["Action"] == "bedrock:CallWithBearerToken":
                continue  # this action takes no resource but "*"
            assert "*" not in json.dumps(statement["Resource"]).replace("arn:aws:bedrock:*::", "")
        (through_profiles,) = [s for s in statements if "Condition" in s]
        assert "bedrock:InferenceProfileArn" in through_profiles["Condition"]["StringEquals"]
    ops = _container(_task_definition("policy-atlas-v3-ops", template))
    assert "POLICY_ATLAS_BEDROCK_KEY_SOURCE" not in {item["Name"] for item in ops["Environment"]}
    assert not _bedrock_statements(template, "policy-atlas-v3-ops")


def test_staging_makes_its_bedrock_key_from_the_task_role():
    _assert_key_from_role(TEMPLATES["app"])


def test_production_makes_its_bedrock_key_from_the_task_role():
    _assert_key_from_role(PROD_APP_TEMPLATE)


def test_an_environment_that_names_no_key_source_keeps_the_stored_key():
    """No bedrock_key_source: the stored key from the app secret, no setting, no Bedrock rights."""
    for family in ("policy-atlas-v3-api", "policy-atlas-v3-worker"):
        container = _container(_task_definition(family, BEDROCK_APP_TEMPLATE))
        assert "POLICY_ATLAS_BEDROCK_KEY_SOURCE" not in {item["Name"] for item in container["Environment"]}
        reference = json.dumps(_secret_map(container)["AWS_BEARER_TOKEN_BEDROCK"])
        assert "AWS_BEARER_TOKEN_BEDROCK" in reference and "policy_atlas_v3/app" in reference
        assert not _bedrock_statements(BEDROCK_APP_TEMPLATE, family)


def test_task_role_models_are_the_staging_deployment_users_models():
    """The task roles and staging's deployment user may call the same models."""
    staging = json.loads((REPO_ROOT / "infra/pa_config.json").read_text())["staging"]
    assert sorted(route_models("bedrock")) == sorted(staging["bedrock_identities"]["deployment_models"])


def test_posthog_reaches_the_api_in_each_environment_that_names_its_host():
    """Staging and production both name posthog_host, so each API gets the host and the token."""
    for template in (TEMPLATES["app"], PROD_APP_TEMPLATE):
        api = _container(_task_definition("policy-atlas-v3-api", template))
        environment = {item["Name"]: item["Value"] for item in api["Environment"]}
        assert environment["POSTHOG_HOST"] == "https://eu.i.posthog.com"
        assert "policy_atlas_v3/app" in json.dumps(_secret_map(api)["POSTHOG_PROJECT_TOKEN"])


def test_every_configured_model_route_exists_in_the_backend_route_file():
    """A typo in pa_config.json fails here, not as a backend crash after deploy."""
    routes = tomllib.loads(
        (REPO_ROOT / "backend/src/policy_atlas/model_routes.toml").read_text()
    )["routes"]
    config = json.loads((REPO_ROOT / "infra/pa_config.json").read_text())
    for env_name, env_config in config.items():
        route = env_config["policy_atlas_config"]["backend"]["model_route"]
        assert route in routes, f"{env_name}: unknown model route {route!r}"


def test_migration_task_is_one_shot_and_has_only_the_database_secret():
    migration = _task_definition("policy-atlas-v3-migrate", TEMPLATES["migrate"])
    assert migration["Cpu"] == "512"
    assert migration["Memory"] == "1024"

    container = _container(migration)
    assert container["Command"][:2] == ["sh", "-c"]
    assert container["Command"][2].startswith("alembic upgrade head && (python -m policy_atlas.ops.db_role sync || echo")
    assert [item["Name"] for item in container["Environment"]] == ["OPS_DB_SECRET_ARN"]
    # Read from the app stack's Parameter Store export, not a cross-stack reference.
    assert "policyatlasv3deployopsdbsecretarn" in json.dumps(container["Environment"])
    assert "Fn::ImportValue" not in json.dumps(TEMPLATES["migrate"])
    assert all(
        resource["Properties"]["Family"] != "policy-atlas-v3-migrate"
        for _, resource in _resources(TEMPLATES["app"], "AWS::ECS::TaskDefinition")
    )
    secrets = _secret_map(container)
    assert set(secrets) == {"DATABASE_URL"}
    assert "db_connection_string" in json.dumps(secrets["DATABASE_URL"])

    services = {
        service["Properties"]["ServiceName"]
        for _, service in _resources(TEMPLATES["app"], "AWS::ECS::Service")
    }
    assert services == {
        "policy-atlas-v3-api-service", "policy-atlas-v3-worker-service", "policy-atlas-v3-ops-service",
    }


def test_migration_task_role_can_read_and_update_only_the_ops_database_secret():
    migration_role = _task_definition(
        "policy-atlas-v3-migrate", TEMPLATES["migrate"])["TaskRoleArn"]["Fn::GetAtt"][0]
    policies = [
        policy["Properties"]["PolicyDocument"]["Statement"]
        for _, policy in _resources(TEMPLATES["migrate"], "AWS::IAM::Policy")
        if policy["Properties"]["Roles"] == [{"Ref": migration_role}]
    ]
    actions = {
        action
        for statements in policies
        for statement in statements
        for action in statement["Action"]
        if action.startswith("secretsmanager:")
    }
    assert actions == {"secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"}
    assert all(
        "policyatlasv3deployopsdbsecretarn" in json.dumps(statement["Resource"])
        for statements in policies for statement in statements
    )


def test_alb_timeout_and_migration_deploy_export_are_present():
    _, alb = _resources(TEMPLATES["network"], "AWS::ElasticLoadBalancingV2::LoadBalancer")[0]
    attributes = alb["Properties"]["LoadBalancerAttributes"]
    assert {item["Key"]: item["Value"] for item in attributes}["idle_timeout.timeout_seconds"] == "120"

    parameter_names = {
        resource["Properties"]["Name"]
        for _, resource in _resources(TEMPLATES["migrate"], "AWS::SSM::Parameter")
    }
    assert parameter_names == {"/policy_atlas_v3/deploy/migrate_task_def_arn"}


@pytest.mark.parametrize("environment_name", ["staging", "prod"])
def test_each_environment_traces_through_a_cloudwatch_agent_beside_the_api_and_the_workers(
    environment_name,
):
    template = TEMPLATES["app"] if environment_name == "staging" else PROD_APP_TEMPLATE
    for family, service in (("policy-atlas-v3-api", "api"), ("policy-atlas-v3-worker", "worker")):
        task = _task_definition(family, template)
        agent = next(c for c in task["ContainerDefinitions"] if c["Name"] == "cloudwatch-agent")
        assert agent["Image"].startswith("public.ecr.aws/cloudwatch-agent/cloudwatch-agent:")
        assert not agent["Image"].endswith(":latest")
        assert agent["Essential"] is False
        config = json.loads({e["Name"]: e["Value"] for e in agent["Environment"]}["CW_CONFIG_CONTENT"])
        assert config == {"opentelemetry": {"collect": {"otlp": {
            "grpc_endpoint": "127.0.0.1:4317", "http_endpoint": "127.0.0.1:4318",
        }}}}
        app = _container(task)
        assert app["DependsOn"] == [{"Condition": "START", "ContainerName": "cloudwatch-agent"}]
        # The containers' memory fits the task's.
        assert app["Memory"] + agent["Memory"] == int(task["Memory"])
        environment = _environment(family, template)
        assert environment["OTEL_SERVICE_NAME"] == f"policy-atlas-{service}"
        assert environment["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://localhost:4318"
        assert "deployment.environment.name=" in environment["OTEL_RESOURCE_ATTRIBUTES"]
        assert environment["TRACE_MODEL_IO"] == "1"
        role = task["TaskRoleArn"]["Fn::GetAtt"][0]
        managed = json.dumps(template["Resources"][role]["Properties"].get("ManagedPolicyArns", []))
        assert "AWSXrayWriteOnlyAccess" in managed
        assert "CloudWatchAgentServerPolicy" not in managed
        policy_statements = [
            statement
            for _, policy in _resources(template, "AWS::IAM::Policy")
            if {"Ref": role} in policy["Properties"]["Roles"]
            for statement in policy["Properties"]["PolicyDocument"]["Statement"]
        ]
        assert {"Action": "cloudwatch:PutMetricData", "Effect": "Allow", "Resource": "*"} in (
            policy_statements
        )
    function = next(
        resource["Properties"] for _, resource in _resources(template, "AWS::Lambda::Function")
        if resource["Properties"].get("FunctionName") == "policy-atlas-v3-ingest"
    )
    assert function["TracingConfig"] == {"Mode": "Active"}
