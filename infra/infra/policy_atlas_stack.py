# Application stack. Deploys the following resources:
# * Policy Atlas backend (FastAPI) as an ECS Fargate service, and the worker
#   service that walks runs, each with its autoscaling rule
# * Route53 A record for the API (pointing to the shared ALB in NetworkStack)
# * Security groups: backend containers
# * DB security group ingress rule so backend can reach RDS (port 5432)
# * Listener rule on the shared ALB for host-header routing
# * The queued document-ingest worker: queue, dead-letter queue,
#   Lambda function and its dead-letter alarm (components/ingest_worker.py)
# The migration task definition is in its own stack (migrate_stack.py).
#
# Pre-requisites (deployed separately):
# * NetworkStack (provides shared ALB, HTTPS listener, security group via SSM)
# * DatabaseStack (provides /policy_atlas_v3/db/secret_name and
#   /policy_atlas_v3/db/security_group_id in SSM)
#
# Frontend (Next.js, served from S3/CloudFront) and its DNS are added in Phase B
# alongside PaV3CertStack — this stack no longer builds or serves the frontend.
import json
import tomllib
from pathlib import Path

from aws_cdk import (
    Stack,
    Duration,
    RemovalPolicy,
    aws_ec2 as ec2,
    aws_ecs as ecs,
    aws_ecr_assets as ecr_assets,
    aws_elasticloadbalancingv2 as elbv2,
    aws_secretsmanager as secretsmanager,
    aws_ssm as ssm,
    aws_route53 as r53,
    aws_route53_targets as r53_targets,
    aws_s3 as s3,
    aws_cloudfront as cloudfront,
    aws_cloudfront_origins as cloudfront_origins,
    aws_certificatemanager as acm,
    aws_logs as logs,
    aws_iam as iam,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cloudwatch_actions,
)
from aws_cdk import Fn
from infra.bedrock_identities_stack import deployment_model_statements
from infra.cognito_auth import CognitoAuth, sign_in_block
from infra.components.alerts import import_alarm_topic
from infra.components.email import Email
from infra.components.ingest_worker import IngestWorker
from infra.components.monitoring import Monitoring, Watched, check_alarm_settings
from infra.components.scheduled_jobs import ScheduledJobs
from infra.components.shared_alb import import_shared_alb
from infra.components.security_headers import SecurityHeaders, content_security_policy
from infra.components.waf import ApiFirewall
from infra.naming import prefixed

# How the API reads documents' full text: "in_process" parses them
# inside the API task as before; "queued" sends one message per document to
# the ingest function. Set per environment in pa_config.json.
INGEST_MODES = ("in_process", "queued")
BACKEND_MODES = ("live", "stub")
# Where runs are walked: "in_process" inside the API process (the worker
# service stays at zero), "service" in the separate worker service.
WORKER_MODES = ("in_process", "service")
WORKER_SERVICE_NAME = "policy-atlas-v3-worker-service"
BEDROCK_KEY_SOURCES = ("stored", "role")
# The backend's route file: which models each model route calls.
ROUTE_FILE = Path(__file__).resolve().parents[2] / "backend" / "src" / "policy_atlas" / "model_routes.toml"
# The longest Fargate allows: the app's shutdown (traces flushed, runs stopped
# at a step end) needs most of it.
STOP_TIMEOUT = Duration.seconds(120)
# Limits the backend reads, each with a default in code (backend.limits in
# pa_config.json, written in lower case; only the keys present are passed).
LIMIT_SETTINGS = {
    "read_slots", "classify_slots", "ingest_slots", "ingest_threads",
    "option_search_width", "toc_item_width", "assess_width",
    "option_search_join_timeout_s", "toc_join_floor_s", "toc_join_round_s",
    "assess_walk_limit_s", "assess_wait_ceiling_s",
    # Model calls in flight across the deployment, by model tier. No value
    # until the load test measures them: unset, the app sets no limit. Each
    # must be at least the tier's widest call site (backend core/limits.py).
    "model_calls_fast", "model_calls_standard", "model_calls_frontier", "model_calls_embed",
    # The run queue's timings and the most runs the whole deployment holds at
    # once (backend api/settings.py). Unset, the app's defaults apply, and
    # run_ceiling equals one worker's cap (run_executor_max).
    "lease_seconds", "heartbeat_seconds", "claim_scan_seconds", "claim_streak_seconds",
    "run_ceiling", "step_end_write_wait_seconds",
}
# The workers scale on one metric the app publishes (as an Embedded Metric
# Format log line): runs queued or running, divided by the live workers.
SCALING_METRIC_NAMESPACE = "PolicyAtlas"
SCALING_METRIC_NAME = "RunsPerLiveWorker"
SCALING_METRIC_DIMENSION = "Environment"
# Workers are added when they average more than this share of the runs one
# process may walk at once (RUN_EXECUTOR_MAX).
WORKER_TARGET_SHARE = 0.8
# Tracing (tracing.enabled in pa_config.json): the CloudWatch agent runs
# beside the API and worker containers and takes their OpenTelemetry traces and
# span metrics on localhost. Its "opentelemetry" section (agent 1.300070.0 or
# later) sends the traces to X-Ray's OTLP endpoint, whose Transaction Search
# keeps them in CloudWatch Logs (it must be on in the account first), and the
# metrics to CloudWatch's OTLP metrics endpoint. The image is pinned.
TRACING_AGENT_IMAGE = "public.ecr.aws/cloudwatch-agent/cloudwatch-agent:1.300075.0b2061"
TRACING_AGENT_MEMORY_MIB = 256
TRACING_AGENT_CONFIG = {"opentelemetry": {"collect": {"otlp": {
    "grpc_endpoint": "127.0.0.1:4317", "http_endpoint": "127.0.0.1:4318",
}}}}


def route_models(route_name: str) -> list[str]:
    """The Bedrock model ids a route in the backend's route file calls.

    Read from backend/src/policy_atlas/model_routes.toml, the file the app
    itself reads, so the task roles may call exactly the models the route names:
    its tiers, its embedding model, its query-generation model and any model a
    step names.

    Args:
        route_name: A route name, such as ``bedrock``.

    Returns:
        The model ids, without repeats, in the order the file gives them.
    """
    route = tomllib.loads(ROUTE_FILE.read_text())["routes"][route_name]
    tiers = route.get("text", {})
    models = [*tiers.values()]
    for table in (route.get("embeddings", {}), route.get("search_queries", {})):
        if table.get("model"):
            models.append(table["model"])
    for step in route.get("steps", {}).values():
        named = step.get("model") if isinstance(step, dict) else step
        if isinstance(named, str) and named not in tiers:
            models.append(named)
    return list(dict.fromkeys(models))


class PolicyAtlasStack(Stack):
    def __init__(self, scope: Stack, id: str, pa_config: dict,
                 certificate: acm.ICertificate, env_name: str,
                 ops_allowlist_size: int = 1,
                 auth_certificate: acm.ICertificate | None = None,
                 metabase_host: str | None = None,
                 name_prefix: str = "",
                 release: str = "0",
                 notify_all_alarms: bool = False,
                 writer_max_connections: int = 0,
                 **kwargs) -> None:
        super().__init__(scope, id, **kwargs)

        pa_app_config = pa_config["policy_atlas_config"]
        domain_name = pa_app_config["domain_name"]
        be_config = pa_app_config["backend"]
        ops_config = pa_app_config["ops"]
        self_signup_config = pa_app_config["self_signup"]
        sign_in_config = sign_in_block(pa_app_config.get("sign_in"))
        auth_domain = sign_in_config.get("domain")

        if type(ops_allowlist_size) is not int or not 1 <= ops_allowlist_size <= 8:
            raise ValueError("ops_allowlist_size must be an integer from 1 to 8")

        ops_service_name = prefixed(name_prefix, "policy-atlas-v3-ops-service")

        be_domain = f"{pa_app_config['backend_subdomain']}.{domain_name}"
        ops_domain = f"{ops_config['subdomain']}.{domain_name}"

        vpc = ec2.Vpc.from_lookup(self, "VPC", region=pa_config['aws_region'],
            vpc_name=prefixed(name_prefix, "policy-atlas-v3-vpc-" + env_name))

        hosted_zone = r53.HostedZone.from_lookup(self, "HostedZone",
            domain_name=domain_name
        )

        # --- Import shared ALB from NetworkStack (SSM-resolved at deploy time) ---
        shared_alb_imports = import_shared_alb(self, name_prefix)
        shared_alb_sg = shared_alb_imports.security_group
        shared_alb = shared_alb_imports.load_balancer
        shared_listener = shared_alb_imports.listener

        # The firewall in front of the API, the ops pages and Metabase
        # (ADR 0047). Reads backend.waf from pa_config.json; nothing from it
        # reaches the container. metabase_host is None where the analytics
        # stack is not deployed.
        ApiFirewall(self, "ApiFirewall",
            load_balancer_arn=shared_alb.load_balancer_arn,
            hosts=[be_domain, ops_domain, *([metabase_host] if metabase_host else [])],
            domain_name=domain_name,
            waf_config=be_config.get("waf"),
            name_prefix=name_prefix,
        )

        # --- Import DB resources from DatabaseStack ---
        db_secret_name = ssm.StringParameter.value_for_string_parameter(self,
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/db/secret_name")
        )

        db_secret = secretsmanager.Secret.from_secret_name_v2(self, "DBSecret",
            secret_name=db_secret_name
        )

        db_sg_id = ssm.StringParameter.value_for_string_parameter(self,
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/db/security_group_id")
        )

        db_security_group = ec2.SecurityGroup.from_security_group_id(
            self, "DBSecurityGroup", security_group_id=db_sg_id,
            allow_all_outbound=False
        )

        app_secret = secretsmanager.Secret.from_secret_name_v2(
            self, "AppSecret", secret_name=be_config["secret_name"]
        )

        # Which AI models the backend uses: a route name from the backend's
        # committed file backend/src/policy_atlas/model_routes.toml.
        # "openai-direct" calls OpenAI with OPENAI_API_KEY; a "bedrock-*" route
        # calls Amazon Bedrock with AWS_BEARER_TOKEN_BEDROCK. The Bedrock key is
        # only passed when a Bedrock route is chosen, because ECS refuses to start
        # a task whose secret names a field the secret does not have: add the
        # field to the app secret first, then switch the route in pa_config.json.
        model_route = be_config.get("model_route", "openai-direct")
        ingest_mode = be_config.get("ingest_mode")
        # In-app feedback: a comma-separated list of the elements that are on
        # (backend/src/policy_atlas/api/settings.py, FEEDBACK_ELEMENTS). Empty
        # means every element is off. scripts/deploy.sh reads the same value
        # for the frontend build (VITE_FEEDBACK), so the two sides agree.
        feedback = be_config.get("feedback", "")
        # Copies a user's correction of a model output to Langfuse as a score
        # (backend/src/policy_atlas/api/correction_scores.py). Off by default.
        correction_scores = "1" if be_config.get("correction_scores", False) else "0"
        # The three-week follow-up (the "use_follow_up" element): the days
        # after an output when its question becomes due and stops being due,
        # and the first day whose outputs get one. An empty release date
        # means that no output is ever due. Staging can set the delay to 0 to
        # test the question on a new output.
        follow_up_delay_days = str(be_config.get("follow_up_delay_days", 21))
        follow_up_window_days = str(be_config.get("follow_up_window_days", 60))
        follow_up_release_date = be_config.get("follow_up_release_date", "")
        # The git tag or commit of this deploy (scripts/deploy.sh passes it as
        # CDK context). Stored on each feedback event. Empty when not given.
        pa_version = self.node.try_get_context("pa_version") or ""
        # The features that start on for everyone (ADR 0052): all on staging,
        # Evidence search only on production. An operator can change a default
        # on the ops pages, and a stored default wins over this list. The API
        # and the ops server get the same value, so both give the same answer.
        features_on = ",".join(be_config["features_on"])
        backend_mode = be_config.get("backend_mode", "live")
        if backend_mode not in BACKEND_MODES:
            raise ValueError(
                f"backend.backend_mode must be one of {BACKEND_MODES} in pa_config.json, "
                f"got {backend_mode!r}."
            )
        if ingest_mode not in INGEST_MODES:
            raise ValueError(
                f"backend.ingest_mode must be one of {INGEST_MODES} in pa_config.json, "
                f"got {ingest_mode!r}."
            )
        worker_config = pa_app_config["worker"]
        worker_mode = pa_app_config["worker_mode"]
        if worker_mode not in WORKER_MODES:
            raise ValueError(
                f"worker_mode must be one of {WORKER_MODES} in pa_config.json, got {worker_mode!r}."
            )
        workers_separate = worker_mode == "service"
        # The API runs no walk once the workers are separate, so it is smaller.
        api_size = be_config["service_mode_size"] if workers_separate else be_config
        # Off only for the first deploy of the run queue, which no older image can
        # run against; a new task that fails its health check otherwise rolls back.
        auto_rollback = pa_app_config["auto_rollback"]
        check_alarm_settings(pa_app_config["alarms"])
        # The database alarm's line follows the writer's connection limit.
        if type(writer_max_connections) is not int or writer_max_connections < 1:
            raise ValueError("writer_max_connections (db_config.json) must be a whole number above 0")
        tracing = pa_app_config["tracing"]
        tracing_on = tracing["enabled"]
        # The app container gives up the agent's share of the task's memory.
        agent_memory = TRACING_AGENT_MEMORY_MIB if tracing_on else 0

        def tracing_environment(service: str) -> dict:
            # TRACE_MODEL_IO: whether model-call spans (prompt and answer text)
            # also go to the traces, as they go to Langfuse.
            environment = {"TRACE_MODEL_IO": "1" if tracing["model_io"] else "0"}
            if tracing_on:
                environment.update({
                    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318",
                    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
                    "OTEL_SERVICE_NAME": f"policy-atlas-{service}",
                    "OTEL_RESOURCE_ATTRIBUTES": (
                        f"deployment.environment.name={metrics_environment},service.namespace=policy-atlas"
                    ),
                })
            return environment

        def add_tracing_agent(task_def: ecs.FargateTaskDefinition, app_container: ecs.ContainerDefinition) -> None:
            if not tracing_on:
                return
            agent = task_def.add_container("cloudwatch-agent",
                image=ecs.ContainerImage.from_registry(TRACING_AGENT_IMAGE),
                memory_limit_mib=TRACING_AGENT_MEMORY_MIB,
                # A fault in tracing never stops the service.
                essential=False,
                environment={"CW_CONFIG_CONTENT": json.dumps(TRACING_AGENT_CONFIG)},
                logging=ecs.LogDrivers.aws_logs(stream_prefix="CloudWatchAgent",
                                                log_group=shared_log_group),
            )
            # START, not HEALTHY: the agent image has no health check.
            app_container.add_container_dependencies(ecs.ContainerDependency(
                container=agent, condition=ecs.ContainerDependencyCondition.START))
            # Least privilege for what the agent sends with the task role: traces
            # (X-Ray's five write actions) and the span metrics, which AWS's
            # OpenTelemetry metrics page names as cloudwatch:PutMetricData. Not
            # CloudWatchAgentServerPolicy: it adds log, EC2 and Parameter Store
            # rights the app does not need.
            task_def.task_role.add_managed_policy(
                iam.ManagedPolicy.from_aws_managed_policy_name("AWSXrayWriteOnlyAccess"))
            task_def.task_role.add_to_principal_policy(iam.PolicyStatement(
                actions=["cloudwatch:PutMetricData"], resources=["*"]))

        limits = be_config.get("limits", {})
        unknown_limits = set(limits) - LIMIT_SETTINGS
        if unknown_limits:
            raise ValueError(f"backend.limits has unknown settings: {sorted(unknown_limits)}")
        # Unset, the run ceiling is one worker's cap: a second worker would add
        # no room, and the scaling rule would add it just when none may claim.
        ceiling = limits.get("run_ceiling")
        ceiling_set = isinstance(ceiling, int) and not isinstance(ceiling, bool) and ceiling > 0
        if workers_separate and worker_config["max_count"] > 1 and not ceiling_set:
            raise ValueError(
                "worker_mode service with worker.max_count above 1 needs backend.limits.run_ceiling "
                "as a whole number above 0 "
                "(infra/DEPLOYMENT.md, 'The run ceiling and more than one worker')."
            )
        # The value of the scaling metric's one dimension: a load-test copy in
        # the same account keeps its own.
        metrics_environment = prefixed(name_prefix, env_name)
        app_secrets = {
            "DATABASE_URL": ecs.Secret.from_secrets_manager(db_secret, field="db_connection_string"),
            "OPENAI_API_KEY": ecs.Secret.from_secrets_manager(app_secret, field="OPENAI_API_KEY"),
            "OPENALEX_EMAIL": ecs.Secret.from_secrets_manager(app_secret, field="OPENALEX_EMAIL"),
            "OPENALEX_API_KEY": ecs.Secret.from_secrets_manager(app_secret, field="OPENALEX_API_KEY"),
            "OVERTON_API_KEY": ecs.Secret.from_secrets_manager(app_secret, field="OVERTON_API_KEY"),
            "LANGFUSE_PUBLIC_KEY": ecs.Secret.from_secrets_manager(app_secret, field="LANGFUSE_PUBLIC_KEY"),
            "LANGFUSE_SECRET_KEY": ecs.Secret.from_secrets_manager(app_secret, field="LANGFUSE_SECRET_KEY"),
            # LANGFUSE_HOST, not LANGFUSE_BASE_URL: tracing.py accepts both;
            # the provisioned secret carries v2's key name (E.1 deviation,
            # verification.md) — adapting here beats patching a live secret.
            "LANGFUSE_HOST": ecs.Secret.from_secrets_manager(app_secret, field="LANGFUSE_HOST"),
        }
        # Where the Bedrock key comes from (backend core/bedrock_key.py):
        # "stored" passes the long-term key a person made from the app secret;
        # "role" passes no key, and the app makes a short-term key itself from
        # its task role, which then needs the deployment's Bedrock rights.
        bedrock_key_source = be_config.get("bedrock_key_source", "stored")
        if bedrock_key_source not in BEDROCK_KEY_SOURCES:
            raise ValueError(
                f"backend.bedrock_key_source must be one of {BEDROCK_KEY_SOURCES} in "
                f"pa_config.json, got {bedrock_key_source!r}."
            )
        key_from_role = bedrock_key_source == "role"
        if key_from_role and not model_route.startswith("bedrock"):
            raise ValueError("backend.bedrock_key_source 'role' needs a Bedrock model_route.")
        if model_route.startswith("bedrock") and not key_from_role:
            app_secrets["AWS_BEARER_TOKEN_BEDROCK"] = ecs.Secret.from_secrets_manager(
                app_secret, field="AWS_BEARER_TOKEN_BEDROCK"
            )
        # PostHog (product analytics) is on in an environment whose config names
        # posthog_host. The token is passed only then, for the same reason as the
        # Bedrock key: add POSTHOG_PROJECT_TOKEN to the app secret first, then set
        # posthog_host in pa_config.json.
        posthog_host = pa_app_config.get("posthog_host")
        if posthog_host:
            app_secrets["POSTHOG_PROJECT_TOKEN"] = ecs.Secret.from_secrets_manager(
                app_secret, field="POSTHOG_PROJECT_TOKEN"
            )

        shared_log_group = logs.LogGroup(self, "PolicyAtlasLogGroup",
            log_group_name=prefixed(name_prefix, "/policy_atlas_v3/application"),
            retention=logs.RetentionDays.ONE_MONTH,
        )

        cluster = ecs.Cluster(self, "PolicyAtlasCluster", vpc=vpc,
            cluster_name=prefixed(name_prefix, "policy-atlas-v3-cluster")
        )

        # --- Security groups ---
        # Backend containers allow inbound only from the shared ALB.

        be_sg = ec2.SecurityGroup(self, "BackendSG",
            vpc=vpc,
            description="Policy Atlas backend containers",
            allow_all_outbound=True
        )
        be_sg.add_ingress_rule(shared_alb_sg, ec2.Port.tcp(be_config["internal_port"]),
            "Allow shared ALB to reach FastAPI containers"
        )

        # Allow backend containers to connect to RDS on port 5432.
        db_security_group.add_ingress_rule(be_sg, ec2.Port.tcp(5432),
            "Allow Policy Atlas backend containers to connect to RDS"
        )

        # --- Backend ---

        auth = CognitoAuth(
            self,
            "CognitoAuth",
            domain_name=domain_name,
            domain_prefix=pa_app_config["cognito_domain_prefix"],
            email=pa_app_config.get("email"),
            extra_domains=[ops_domain],
            sign_in=sign_in_config,
            auth_certificate=auth_certificate,
            hosted_zone=hosted_zone,
            name_prefix=name_prefix,
        )
        # One image build for every consumer: the API, the worker, the ops
        # service, the ingest function (which starts it with another command)
        # and the migration stack's task. RELEASE is the deploy's release
        # number, a number that only grows; a worker sees a newer release
        # running and drains.
        backend_image_asset = ecr_assets.DockerImageAsset(self, "BackendImageAsset",
            directory="../backend",
            platform=ecr_assets.Platform.LINUX_AMD64,
            build_args={"RELEASE": release},
        )
        backend_image = ecs.ContainerImage.from_docker_image_asset(backend_image_asset)

        ingest = IngestWorker(self, "Ingest",
            vpc=vpc,
            image_asset=backend_image_asset,
            db_secret=db_secret,
            db_security_group=db_security_group,
            model_route=model_route,
            max_concurrency=be_config["ingest_max_concurrency"],
            tracing=tracing_on,
            name_prefix=name_prefix,
        )
        # Every environment emails a dead-lettered document.
        alarm_topic = import_alarm_topic(self, name_prefix)
        ingest.dead_letter_alarm.add_alarm_action(
            cloudwatch_actions.SnsAction(alarm_topic)
        )

        # Files users give a task (one bucket for every capability). Private,
        # encrypted, HTTPS only, and kept if the stack is ever deleted: they are
        # users' work. Only the backend
        # reads it; the browser never does.
        uploads_bucket = s3.Bucket(self, "UploadsBucket",
            bucket_name=be_config["upload_bucket_name"],
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=False,
            removal_policy=RemovalPolicy.RETAIN,
        )

        be_task_def = ecs.FargateTaskDefinition(self, "PolicyAtlasBackendTaskDef",
            cpu=api_size["cpu"],
            memory_limit_mib=api_size["memory_limit_mib"],
            family=prefixed(name_prefix, "policy-atlas-v3-api"),
        )

        # What a process that walks runs needs: the API (which walks them in
        # worker mode "in_process") and the worker service get the same map.
        walk_environment = {
            # "stub" only in a load-test copy: no model or search calls.
            "PA_BACKEND_MODE": backend_mode,
            "RUN_EXECUTOR_MAX": str(be_config["run_executor_max"]),
            **{name.upper(): str(value) for name, value in limits.items()},
            "RUNS_PER_USER": str(be_config["runs_per_user"]),
            "TASK_QUOTA_PER_YEAR": str(be_config["task_quota_per_year"]),
            "LOG_LEVEL": "INFO",
            "LOG_FORMAT": "json",
            # Tags deployed traces so they filter apart from local-dev
            # runs inside the shared dev Langfuse project.
            "LANGFUSE_TRACING_ENVIRONMENT": env_name,
            "POLICY_ATLAS_MODEL_ROUTE": model_route,
            "POLICY_ATLAS_UPLOAD_BUCKET": uploads_bucket.bucket_name,
            "POLICY_ATLAS_FEATURES_ON": features_on,
            "POLICY_ATLAS_INGEST_MODE": ingest_mode,
            "POLICY_ATLAS_INGEST_QUEUE_URL": ingest.queue.queue_url,
            **({"POSTHOG_HOST": posthog_host} if posthog_host else {}),
            **({"POLICY_ATLAS_BEDROCK_KEY_SOURCE": "role"} if key_from_role else {}),
            "WORKER_MODE": worker_mode,
            # How long a process that holds runs keeps going after it is told
            # to stop, before it stops its runs at a step end.
            "DRAIN_SECONDS": str(pa_app_config["drain_seconds"]),
            # Resume: a run that lost its process is walked again (on) or
            # marked interrupted (off). Notify: streams are woken by the
            # database (on) or read the table on a short timer (off).
            "RUN_RESUME": "1" if pa_app_config["run_resume"] else "0",
            "EVENTS_NOTIFY": "1" if pa_app_config["events_notify"] else "0",
            # The account's daily cap of weighted model tokens, and the share
            # of it above which no new run starts (the alarm fires at the same
            # share). The scheduled function writes the day's figure.
            "TOKEN_DAY_CAP": str(pa_app_config["token_day"]["daily_cap"]),
            "TOKEN_DAY_SHARE": str(pa_app_config["token_day"]["alarm_share"]),
            # Where the app publishes the workers' scaling metric.
            "METRICS_NAMESPACE": SCALING_METRIC_NAMESPACE,
            "METRICS_ENVIRONMENT": metrics_environment,
        }

        api_container = be_task_def.add_container("policy-atlas-backend-container",
            image=backend_image,
            cpu=api_size["cpu"],
            memory_limit_mib=api_size["memory_limit_mib"] - agent_memory,
            logging=ecs.LogDrivers.aws_logs(stream_prefix="PolicyAtlasBackend",
                                            log_group=shared_log_group),
            environment={
                "OIDC_ISSUER": auth.issuer,
                "OIDC_JWKS_URL": auth.jwks_url,
                "OIDC_CLIENT_ID": auth.client_id_value,
                "APP_ORIGIN": f"https://{domain_name}",
                # Uvicorn (the web server) takes the client address from the
                # leftmost X-Forwarded-For entry when the request comes from a
                # trusted proxy. "*" would trust anyone, letting a client write
                # that entry; the VPC (private network) range trusts only the
                # load balancer.
                "FORWARDED_ALLOW_IPS": vpc.vpc_cidr_block,
                "DB_POOL_SIZE": str(be_config["db_pool_size"]),
                "DB_MAX_OVERFLOW": str(be_config["db_max_overflow"]),
                **walk_environment,
                **tracing_environment("api"),
                # In-app feedback: read by the API routes only.
                "POLICY_ATLAS_FEEDBACK": feedback,
                "POLICY_ATLAS_CORRECTION_SCORES": correction_scores,
                "POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS": follow_up_delay_days,
                "POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS": follow_up_window_days,
                "POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE": follow_up_release_date,
                "POLICY_ATLAS_VERSION": pa_version,
            },
            secrets=app_secrets,
            port_mappings=[ecs.PortMapping(
                container_port=be_config["internal_port"],
                protocol=ecs.Protocol.TCP
            )],
            stop_timeout=STOP_TIMEOUT,
        )

        # The worker service: the same image, walking runs from the queue. No
        # load balancer; its health check asks the worker whether its heartbeat
        # in the database is fresh. Each worker turns on ECS task protection
        # while it holds runs, so neither scaling in nor a deploy stops it
        # until its drain time has passed.
        worker_task_def = ecs.FargateTaskDefinition(self, "PolicyAtlasWorkerTaskDef",
            cpu=worker_config["cpu"],
            memory_limit_mib=worker_config["memory_limit_mib"],
            family=prefixed(name_prefix, "policy-atlas-v3-worker"),
        )
        worker_container = worker_task_def.add_container("policy-atlas-worker-container",
            image=backend_image,
            command=["python", "-m", "policy_atlas.worker"],
            cpu=worker_config["cpu"],
            memory_limit_mib=worker_config["memory_limit_mib"] - agent_memory,
            logging=ecs.LogDrivers.aws_logs(stream_prefix="PolicyAtlasWorker",
                                            log_group=shared_log_group),
            environment={
                "DB_POOL_SIZE": str(worker_config["db_pool_size"]),
                "DB_MAX_OVERFLOW": str(worker_config["db_max_overflow"]),
                **walk_environment,
                **tracing_environment("worker"),
            },
            secrets=app_secrets,
            health_check=ecs.HealthCheck(
                command=["CMD", *worker_config["health_command"]],
                interval=Duration.seconds(30),
                timeout=Duration.seconds(10),
                retries=3,
                start_period=Duration.seconds(60),
            ),
            stop_timeout=STOP_TIMEOUT,
        )
        add_tracing_agent(be_task_def, api_container)
        add_tracing_agent(worker_task_def, worker_container)

        # Task protection: the worker asks the ECS agent on its own host to
        # protect itself, which needs these two rights on the cluster's tasks.
        worker_task_def.task_role.add_to_principal_policy(iam.PolicyStatement(
            actions=["ecs:UpdateTaskProtection", "ecs:GetTaskProtection"],
            resources=[self.format_arn(
                service="ecs", resource="task", resource_name=f"{cluster.cluster_name}/*",
            )],
        ))

        # The backend reads, writes and deletes uploads under tasks/ only, through
        # its task role: AWS hands the container short-lived credentials, so no
        # keys are stored anywhere. Both processes that walk runs need it.
        #
        # No task-role secret grants: ECS injects container secrets through the
        # EXECUTION role (CDK grants it via ecs.Secret.from_secrets_manager);
        # the app never calls Secrets Manager at runtime, so a task-role grant
        # would only widen what a compromised process could read.
        #
        # Both send one message per document to the ingest queue
        # (SendMessage, GetQueueAttributes, GetQueueUrl; nothing else).
        for walker_task_def in (be_task_def, worker_task_def):
            uploads_bucket.grant_read_write(walker_task_def.task_role, "tasks/*")
            ingest.queue.grant_send_messages(walker_task_def.task_role)
            # With the key made from the role, both call Bedrock as the role:
            # the same rights as the deployment's Bedrock user, no more.
            if key_from_role:
                for statement in deployment_model_statements(
                    self.region, self.account, route_models(model_route),
                ):
                    walker_task_def.task_role.add_to_principal_policy(statement)

        ops_db_secret = secretsmanager.Secret(
            self,
            "OpsDbSecret",
            secret_name=prefixed(name_prefix, "policy_atlas_v3/ops_db"),
            description="Credentials for the Policy Atlas ops database login",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template='{"username": "pa_ops"}',
                generate_string_key="password",
                exclude_punctuation=True,
                password_length=40,
            ),
        )

        # No desired count: the template leaves the live count alone, and
        # autoscaling sets it inside each environment's smallest and largest.
        # With workers separate a deploy starts the new API processes before
        # it stops the old ones; in worker mode "in_process" the API is the
        # worker, so a deploy stops the old process first, as before.
        be_service = ecs.FargateService(self, "PolicyAtlasBackendService",
            cluster=cluster,
            task_definition=be_task_def,
            min_healthy_percent=100 if workers_separate else 0,
            max_healthy_percent=200 if workers_separate else 100,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=auto_rollback),
            service_name=prefixed(name_prefix, "policy-atlas-v3-api-service"),
            security_groups=[be_sg],
            assign_public_ip=False,
        )

        worker_service = ecs.FargateService(self, "PolicyAtlasWorkerService",
            cluster=cluster,
            task_definition=worker_task_def,
            service_name=prefixed(name_prefix, WORKER_SERVICE_NAME),
            # At zero while the API walks the runs: a new service with no count
            # would start one worker. Otherwise autoscaling owns the count.
            desired_count=None if workers_separate else 0,
            min_healthy_percent=100,
            max_healthy_percent=200,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=auto_rollback),
            # Rebalancing across zones would start extra workers beside
            # protected ones.
            availability_zone_rebalancing=ecs.AvailabilityZoneRebalancing.DISABLED,
            security_groups=[be_sg],
            assign_public_ip=False,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
        )
        # Autoscaling owns both counts. Worker mode "in_process" pins the API
        # at one process (it walks the runs) and the workers at none.
        api_scaling = be_service.auto_scale_task_count(
            min_capacity=be_config["min_count"] if workers_separate else 1,
            max_capacity=be_config["max_count"] if workers_separate else 1,
        )
        # Scaling on requests needs the load balancer's full name, which the
        # imported load balancer does not carry, so the API follows its
        # processor load. A process is removed at most every 10 minutes;
        # with a largest count of 2 that is one at a time.
        api_scaling.scale_on_cpu_utilization("ApiCpuScaling",
            target_utilization_percent=60,
            scale_in_cooldown=Duration.minutes(10),
        )
        worker_scaling = worker_service.auto_scale_task_count(
            min_capacity=worker_config["min_count"] if workers_separate else 0,
            max_capacity=worker_config["max_count"] if workers_separate else 0,
        )
        # A worker that holds runs protects itself, so scaling in stops only
        # idle workers.
        worker_scaling.scale_to_track_custom_metric("WorkerRunsScaling",
            metric=cloudwatch.Metric(
                namespace=SCALING_METRIC_NAMESPACE,
                metric_name=SCALING_METRIC_NAME,
                dimensions_map={SCALING_METRIC_DIMENSION: metrics_environment},
                statistic="Average",
                period=Duration.minutes(1),
            ),
            target_value=be_config["run_executor_max"] * WORKER_TARGET_SHARE,
        )

        # The deploy counts as done once the new workers are healthy; the old
        # ones are stopped later, when their task protection ends (deferred
        # clean-up). aws-cdk-lib 2.261 has no option for it, so the
        # CloudFormation property is set directly.
        worker_service.node.default_child.add_property_override(
            "DeploymentConfiguration.EarlySuccessCriteria",
            {"Enable": True, "HealthyPercent": 100, "SourceServiceRevisionCleanup": "DEFERRED"},
        )

        # Backend listener rule + DNS
        backend_tg = elbv2.ApplicationTargetGroup(self, "BackendTargetGroup",
            vpc=vpc,
            target_group_name=prefixed(name_prefix, "pa-v3-api-tg"),
            port=be_config["internal_port"],
            protocol=elbv2.ApplicationProtocol.HTTP,
            # An old API process gets 60 s to finish its requests once a deploy
            # takes it out; open event streams reconnect to a new process.
            deregistration_delay=Duration.seconds(60),
            health_check=elbv2.HealthCheck(
                # /healthz only proves the process is up. /readyz also opens a
                # database connection, so a bad database secret would make the
                # load balancer kill every task in a loop. deploy.sh checks
                # /readyz once after the rollout instead.
                path="/healthz",
                interval=Duration.seconds(30),
                timeout=Duration.seconds(5),
                healthy_threshold_count=2,
                unhealthy_threshold_count=5,
                healthy_http_codes="200-399",
            ),
            targets=[be_service.load_balancer_target(
                container_name="policy-atlas-backend-container",
                container_port=be_config["internal_port"],
                protocol=ecs.Protocol.TCP
            )]
        )

        shared_listener.add_target_groups("BackendListenerRule",
            priority=10,
            conditions=[elbv2.ListenerCondition.host_headers([be_domain])],
            target_groups=[backend_tg]
        )

        r53.ARecord(self, "BackendARecord",
            zone=hosted_zone,
            record_name=pa_app_config["backend_subdomain"],
            target=r53.RecordTarget.from_alias(r53_targets.LoadBalancerTarget(shared_alb))
        )

        # --- Ops service ---
        # The sign-in addresses the browser talks to; both sites' Content
        # Security Policies list them.
        cognito_hosted_domains = [
            f"https://{pa_app_config['cognito_domain_prefix']}.auth."
            f"{self.region}.amazoncognito.com"
        ]
        if auth_domain:
            # ADR 0049: our own sign-in address, beside the prefix address.
            cognito_hosted_domains.append(f"https://{auth_domain}")
        # This runs the same image as the public API, but with only the credentials
        # and permissions needed by the operator-facing application.
        ops_task_def = ecs.FargateTaskDefinition(
            self,
            "PolicyAtlasOpsTaskDef",
            cpu=ops_config["cpu"],
            memory_limit_mib=ops_config["memory_limit_mib"],
            family=prefixed(name_prefix, "policy-atlas-v3-ops"),
        )
        ops_container = ops_task_def.add_container(
            "policy-atlas-ops-container",
            image=backend_image,
            cpu=ops_config["cpu"],
            memory_limit_mib=ops_config["memory_limit_mib"],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="PolicyAtlasOps", log_group=shared_log_group),
            environment={
                "OIDC_ISSUER": auth.issuer,
                "OIDC_JWKS_URL": auth.jwks_url,
                "OIDC_CLIENT_ID": auth.client_id_value,
                "APP_ORIGIN": f"https://{ops_domain}",
                # The public site: the address of an invite link, and of the
                # links and pictures in announcement email.
                "PUBLIC_SITE_URL": f"https://{domain_name}",
                "POLICY_ATLAS_SERVICE_ROLE": "ops",
                "POLICY_ATLAS_SELF_SIGNUP": "1" if self_signup_config["enabled"] else "0",
                "POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR": str(self_signup_config["max_per_hour"]),
                "OPS_UI_DIR": "/app/ops-ui",
                # The ops pages' Content Security Policy (ADR 0048). The ops
                # service sends it itself, because CloudFront does not serve
                # these pages. csp_mode governs both sites.
                "OPS_CONTENT_SECURITY_POLICY": content_security_policy(
                    api_origin=None,
                    cognito_region=self.region,
                    cognito_hosted_domains=cognito_hosted_domains,
                    waf_captcha=False,
                    frame_ancestors="'none'",
                ),
                "OPS_CSP_MODE": pa_app_config.get("csp_mode") or "",
                # The same limits and starting features as the API, so the
                # ops pages' resolved limits and access agree with /me.
                "RUNS_PER_USER": str(be_config["runs_per_user"]),
                "TASK_QUOTA_PER_YEAR": str(be_config["task_quota_per_year"]),
                "POLICY_ATLAS_FEATURES_ON": features_on,
                "DB_POOL_SIZE": str(ops_config["db_pool_size"]),
                "DB_MAX_OVERFLOW": str(ops_config["db_max_overflow"]),
                "FORWARDED_ALLOW_IPS": vpc.vpc_cidr_block,
                "LOG_LEVEL": "INFO",
                "LOG_FORMAT": "json",
                "PA_BACKEND_MODE": "stub",
            },
            secrets={"DATABASE_URL": ecs.Secret.from_secrets_manager(
                ops_db_secret, field="db_connection_string"
            )},
            port_mappings=[ecs.PortMapping(
                container_port=be_config["internal_port"], protocol=ecs.Protocol.TCP
            )],
            stop_timeout=Duration.seconds(10),
        )
        ops_task_def.task_role.add_to_principal_policy(iam.PolicyStatement(
            actions=[
                "cognito-idp:AdminCreateUser", "cognito-idp:AdminGetUser",
                "cognito-idp:ListUsers", "cognito-idp:AdminDisableUser",
                "cognito-idp:AdminUserGlobalSignOut", "cognito-idp:AdminEnableUser",
            ],
            resources=[auth.user_pool.user_pool_arn],
        ))
        ops_service = ecs.FargateService(
            self,
            "PolicyAtlasOpsService",
            cluster=cluster,
            task_definition=ops_task_def,
            service_name=ops_service_name,
            # Template-pinned at zero like the API's: deploy.sh scales it to
            # ops.desired_count only after the migration, the login sync and
            # the public service are done.
            desired_count=0,
            min_healthy_percent=0,
            max_healthy_percent=100,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
            security_groups=[be_sg],
            assign_public_ip=False,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
        )
        ops_target_group = elbv2.ApplicationTargetGroup(
            self,
            "OpsTargetGroup",
            target_group_name=prefixed(name_prefix, "pa-v3-ops-tg"),
            vpc=vpc,
            port=be_config["internal_port"],
            protocol=elbv2.ApplicationProtocol.HTTP,
            target_type=elbv2.TargetType.IP,
            health_check=elbv2.HealthCheck(
                path="/healthz", interval=Duration.seconds(30), timeout=Duration.seconds(5),
                healthy_threshold_count=2, unhealthy_threshold_count=5,
                healthy_http_codes="200-399",
            ),
            targets=[ops_service.load_balancer_target(
                container_name="policy-atlas-ops-container",
                container_port=be_config["internal_port"], protocol=ecs.Protocol.TCP,
            )],
        )
        ops_allowed_cidrs = ssm.StringListParameter.value_for_typed_list_parameter(
            self, ops_config["allowed_cidrs_parameter_name"]
        )
        for rule_index, first_cidr in enumerate(range(0, ops_allowlist_size, 4)):
            rule_cidrs = [
                Fn.select(cidr_index, ops_allowed_cidrs)
                for cidr_index in range(first_cidr, min(first_cidr + 4, ops_allowlist_size))
            ]
            shared_listener.add_target_groups(
                "OpsListenerRule" if rule_index == 0 else f"OpsListenerRule{rule_index + 1}",
                target_groups=[ops_target_group],
                priority=30 + rule_index,
                conditions=[
                    elbv2.ListenerCondition.host_headers([ops_domain]),
                    elbv2.ListenerCondition.source_ips(rule_cidrs),
                ],
            )
        r53.ARecord(
            self,
            "OpsAliasRecord",
            zone=hosted_zone,
            record_name=ops_config["subdomain"],
            target=r53.RecordTarget.from_alias(r53_targets.LoadBalancerTarget(shared_alb)),
        )

        # Frontend DNS (apex A record) moves to CloudFront in Phase B — no
        # frontend ARecord here.

        # --- Cognito auth and static SPA delivery ---

        frontend_bucket = s3.Bucket(self, "FrontendBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
        )
        fonts_bucket = s3.Bucket(self, "FontsBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            removal_policy=RemovalPolicy.DESTROY,
        )

        index_html_cache_policy = cloudfront.CachePolicy(self, "IndexHtmlCachePolicy",
            default_ttl=Duration.seconds(60),
            min_ttl=Duration.seconds(0),
            max_ttl=Duration.seconds(60),
        )
        frontend_origin = cloudfront_origins.S3BucketOrigin.with_origin_access_control(
            frontend_bucket,
        )
        # Task 064c / ADR 0048: application security headers on every response.
        security_headers = SecurityHeaders(
            self,
            "SecurityHeaders",
            csp_mode=pa_app_config.get("csp_mode"),
            api_origin=f"https://{be_domain}",
            cognito_region=self.region,
            cognito_hosted_domains=cognito_hosted_domains,
            waf_captcha=be_config["waf"]["captcha"],
            posthog_host=posthog_host,
            name_prefix=name_prefix,
        ).policy
        # www is a courtesy alias only: 301 to the apex so Cognito callback
        # URLs and the API's single-origin CORS stay canonical (#53 follow-up).
        www_redirect = cloudfront.Function(self, "WwwRedirectFunction",
            code=cloudfront.FunctionCode.from_inline(
                "function handler(event) {\n"
                "    var request = event.request;\n"
                "    var host = request.headers.host.value;\n"
                "    if (host.indexOf('www.') === 0) {\n"
                "        var qs = '';\n"
                "        var keys = Object.keys(request.querystring);\n"
                "        for (var i = 0; i < keys.length; i++) {\n"
                "            var q = request.querystring[keys[i]];\n"
                "            qs += (qs ? '&' : '?') + keys[i] + (q.value ? '=' + q.value : '');\n"
                "        }\n"
                "        return {\n"
                "            statusCode: 301,\n"
                "            statusDescription: 'Moved Permanently',\n"
                "            headers: {location: {value: 'https://' + host.slice(4) + request.uri + qs}}\n"
                "        };\n"
                "    }\n"
                "    return request;\n"
                "}\n"
            ),
        )
        www_redirect_association = cloudfront.FunctionAssociation(
            function=www_redirect,
            event_type=cloudfront.FunctionEventType.VIEWER_REQUEST,
        )
        distribution = cloudfront.Distribution(self, "FrontendDistribution",
            default_behavior=cloudfront.BehaviorOptions(
                origin=frontend_origin,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                response_headers_policy=security_headers,
                function_associations=[www_redirect_association],
            ),
            additional_behaviors={
                "/index.html": cloudfront.BehaviorOptions(
                    origin=frontend_origin,
                    cache_policy=index_html_cache_policy,
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    response_headers_policy=security_headers,
                    function_associations=[www_redirect_association],
                ),
            },
            certificate=certificate,
            # Explicit pin of today's default (oldest allowed TLS version, the
            # encryption protocol for HTTPS) so it cannot drift.
            minimum_protocol_version=cloudfront.SecurityPolicyProtocol.TLS_V1_2_2021,
            domain_names=[domain_name, f"www.{domain_name}"],
            default_root_object="index.html",
            error_responses=[
                cloudfront.ErrorResponse(
                    http_status=403,
                    response_http_status=200,
                    response_page_path="/index.html",
                ),
                cloudfront.ErrorResponse(
                    http_status=404,
                    response_http_status=200,
                    response_page_path="/index.html",
                ),
            ],
        )

        # Announcement email from the ops server, problem report email from
        # the API, and the DMARC record (components/email.py).
        Email(self, "Email",
            email_config=pa_app_config.get("email"),
            hosted_zone=hosted_zone,
            distribution=distribution,
            response_headers_policy=security_headers,
            ops_task_role=ops_task_def.task_role,
            ops_container=ops_container,
            api_task_role=be_task_def.task_role,
            api_container=api_container,
            public_site_url=f"https://{domain_name}",
            public_api_url=f"https://{be_domain}",
        )

        r53.ARecord(self, "FrontendARecord",
            zone=hosted_zone,
            target=r53.RecordTarget.from_alias(r53_targets.CloudFrontTarget(distribution)),
        )

        r53.ARecord(self, "FrontendARecordWWW",
            zone=hosted_zone,
            record_name='www',
            target=r53.RecordTarget.from_alias(r53_targets.CloudFrontTarget(distribution)),
        )

        r53.AaaaRecord(self, "FrontendAaaaRecord",
            zone=hosted_zone,
            target=r53.RecordTarget.from_alias(r53_targets.CloudFrontTarget(distribution)),
        )

        r53.AaaaRecord(self, "FrontendAaaaRecordWWW",
            zone=hosted_zone,
            record_name='www',
            target=r53.RecordTarget.from_alias(r53_targets.CloudFrontTarget(distribution)),
        )

        # The day's token figure (every 5 minutes) and the daily pruning of
        # unlinked stored texts (components/scheduled_jobs.py).
        scheduled = ScheduledJobs(self, "Scheduled",
            vpc=vpc,
            image_asset=backend_image_asset,
            db_secret=db_secret,
            db_security_group=db_security_group,
            metrics_namespace=SCALING_METRIC_NAMESPACE,
            metrics_environment=metrics_environment,
            name_prefix=name_prefix,
        )

        # The alarms of components/monitoring.py: production emails them all,
        # staging only a failed deploy (and the dead-letter queue, above).
        Monitoring(self, "Monitoring",
            watched=Watched(
                cluster_name=prefixed(name_prefix, "policy-atlas-v3-cluster"),
                api_service_name=prefixed(name_prefix, "policy-atlas-v3-api-service"),
                worker_service_name=(
                    prefixed(name_prefix, WORKER_SERVICE_NAME) if workers_separate else None
                ),
                walker_service_name=prefixed(
                    name_prefix,
                    WORKER_SERVICE_NAME if workers_separate else "policy-atlas-v3-api-service",
                ),
                walker_max_count=worker_config["max_count"] if workers_separate else 1,
                target_group_full_name=backend_tg.target_group_full_name,
                # The ARN ends in "loadbalancer/app/<name>/<id>"; metrics want "app/<name>/<id>".
                load_balancer_full_name=Fn.select(1, Fn.split(
                    "loadbalancer/", shared_alb.load_balancer_arn)),
                ingest_queue=ingest.queue,
                ingest_function=ingest.function,
                scheduled_function=scheduled.function,
                dashboard_service_names=tuple(
                    prefixed(name_prefix, name) for name in (
                        "policy-atlas-v3-api-service", WORKER_SERVICE_NAME, "policy-atlas-v3-ops-service")
                ),
            ),
            topic=alarm_topic,
            alarms_config=pa_app_config["alarms"],
            token_day_config=pa_app_config["token_day"],
            metrics_namespace=SCALING_METRIC_NAMESPACE,
            metrics_environment=metrics_environment,
            notify_all_alarms=notify_all_alarms,
            writer_max_connections=writer_max_connections,
            name_prefix=name_prefix,
        )

        # --- Deploy SSM exports (consumed by scripts/deploy.sh, D.1) ---
        ssm.StringParameter(self, "PrivateSubnetIdsParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/private_subnet_ids"),
            string_value=",".join(vpc.select_subnets(
                subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS).subnet_ids)
        )

        ssm.StringParameter(self, "ClusterArnParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/cluster_arn"),
            string_value=cluster.cluster_arn
        )

        ssm.StringParameter(self, "OpsServiceNameParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/ops_service_name"),
            string_value=ops_service_name,
        )
        ssm.StringParameter(self, "OpsTargetGroupArnParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/ops_target_group_arn"),
            string_value=ops_target_group.target_group_arn,
        )
        ssm.StringParameter(self, "OpsDbSecretArnParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/ops_db_secret_arn"),
            string_value=ops_db_secret.secret_arn,
        )
        ssm.StringParameter(self, "OpsDomainParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/ops_domain"),
            string_value=ops_domain,
        )

        ssm.StringParameter(self, "FrontendBucketNameParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/frontend_bucket_name"),
            string_value=frontend_bucket.bucket_name,
        )

        ssm.StringParameter(self, "FontsBucketNameParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/fonts_bucket_name"),
            string_value=fonts_bucket.bucket_name,
        )

        ssm.StringParameter(self, "DistributionIdParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/deploy/distribution_id"),
            string_value=distribution.distribution_id,
        )
