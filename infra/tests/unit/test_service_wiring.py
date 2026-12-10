"""Assertions for the Policy Atlas API and migration task wiring."""
import json
import tomllib
from pathlib import Path

from tests.unit.test_synth import (
    ANNOUNCEMENTS_APP_TEMPLATE, BEDROCK_APP_TEMPLATE, EMAIL_SWITCHES_OFF_APP_TEMPLATE,
    OPENAI_APP_TEMPLATE, PROD_APP_TEMPLATE, TEMPLATES, _resources,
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
    """Return the only application container in a task definition."""
    containers = task_definition["ContainerDefinitions"]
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
    assert environment["RUN_EXECUTOR_MAX"] == "10"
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
    assert environment["POLICY_ATLAS_FEEDBACK"] == STAGING_FEEDBACK
    assert environment["POLICY_ATLAS_CORRECTION_SCORES"] == "0"
    assert environment["POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS"] == "21"
    assert environment["POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS"] == "180"
    assert environment["POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE"] == "2026-12-09"
    assert environment["POLICY_ATLAS_VERSION"] == ""


def test_feedback_is_on_for_staging_and_off_for_prod():
    """Staging has every element on. Production ships dark: an owner turns an
    element on by name."""
    config = json.loads((REPO_ROOT / "infra/pa_config.json").read_text())
    assert {env: config[env]["policy_atlas_config"]["backend"]["feedback"] for env in config} == {
        "staging": STAGING_FEEDBACK,
        "prod": "",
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


def test_only_the_api_task_role_may_use_the_uploads_bucket_under_tasks():
    template = TEMPLATES["app"]
    bucket_id = _uploads_bucket_id()
    granted = [
        resource
        for _, resource in _resources(template, "AWS::IAM::Policy")
        if bucket_id in str(resource["Properties"]["PolicyDocument"])
    ]
    assert len(granted) == 1
    roles = granted[0]["Properties"]["Roles"]
    api = _task_definition("policy-atlas-v3-api")
    role_id = api["TaskRoleArn"]["Fn::GetAtt"][0]
    assert roles == [{"Ref": role_id}]
    statements = granted[0]["Properties"]["PolicyDocument"]["Statement"]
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


def test_posthog_reaches_the_api_only_where_the_config_names_its_host():
    """Staging names posthog_host; production does not, and must not name the token."""
    staging = _container(_task_definition("policy-atlas-v3-api", TEMPLATES["app"]))
    staging_environment = {item["Name"]: item["Value"] for item in staging["Environment"]}
    assert staging_environment["POSTHOG_HOST"] == "https://eu.i.posthog.com"
    assert "policy_atlas_v3/app" in json.dumps(_secret_map(staging)["POSTHOG_PROJECT_TOKEN"])

    prod = _container(_task_definition("policy-atlas-v3-api", PROD_APP_TEMPLATE))
    assert "POSTHOG_HOST" not in {item["Name"] for item in prod["Environment"]}
    assert "POSTHOG_PROJECT_TOKEN" not in _secret_map(prod)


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
    migration = _task_definition("policy-atlas-v3-migrate")
    assert migration["Cpu"] == "512"
    assert migration["Memory"] == "1024"

    container = _container(migration)
    assert container["Command"][:2] == ["sh", "-c"]
    assert container["Command"][2].startswith("alembic upgrade head && (python -m policy_atlas.ops.db_role sync || echo")
    assert [item["Name"] for item in container["Environment"]] == ["OPS_DB_SECRET_ARN"]
    assert "OpsDbSecret" in json.dumps(container["Environment"])
    secrets = _secret_map(container)
    assert set(secrets) == {"DATABASE_URL"}
    assert "db_connection_string" in json.dumps(secrets["DATABASE_URL"])

    services = _resources(TEMPLATES["app"], "AWS::ECS::Service")
    assert len(services) == 2
    assert all(service["Properties"]["DesiredCount"] == 0 for _, service in services)


def test_migration_task_role_can_read_and_update_only_the_ops_database_secret():
    migration_role = _task_definition("policy-atlas-v3-migrate")["TaskRoleArn"]["Fn::GetAtt"][0]
    policies = [
        policy["Properties"]["PolicyDocument"]["Statement"]
        for _, policy in _resources(TEMPLATES["app"], "AWS::IAM::Policy")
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
    assert all("OpsDbSecret" in json.dumps(statement["Resource"]) for statements in policies for statement in statements)


def test_alb_timeout_and_migration_deploy_export_are_present_without_autoscaling():
    _, alb = _resources(TEMPLATES["network"], "AWS::ElasticLoadBalancingV2::LoadBalancer")[0]
    attributes = alb["Properties"]["LoadBalancerAttributes"]
    assert {item["Key"]: item["Value"] for item in attributes}["idle_timeout.timeout_seconds"] == "120"

    parameter_names = {
        resource["Properties"]["Name"]
        for _, resource in _resources(TEMPLATES["app"], "AWS::SSM::Parameter")
    }
    assert "/policy_atlas_v3/deploy/migration_task_def_arn" in parameter_names

    resource_types = {
        resource["Type"]
        for template in TEMPLATES.values()
        for resource in template["Resources"].values()
    }
    assert not any(name.startswith("AWS::ApplicationAutoScaling::") for name in resource_types)
