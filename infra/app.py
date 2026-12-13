#!/usr/bin/env python3
import os
import json
import aws_cdk as cdk
from aws_cdk import Environment

from infra.app_tags import tag_app
from infra.cognito_auth import sign_in_block
from infra.naming import check_name_prefix, prefixed
from infra.database_stack import DatabaseStack
from infra.cert_stack import PaV3CertStack
from infra.analytics_stack import PaV3AnalyticsStack
from infra.bedrock_identities_stack import BedrockIdentitiesStack
from infra.migrate_stack import PaV3MigrateStack
from infra.policy_atlas_stack import PolicyAtlasStack
from infra.network_stack import NetworkStack

# Create CDK application instance,
# and pull env_name from provided context. No default; if missing, abort.
app = cdk.App()

env_name = app.node.try_get_context("env_name")
if not env_name:
    raise ValueError("Context variable 'env_name' is required. Please provide it using '-c env_name=your_env'.")

# Stage guard: 'network' deploys only the network stack (first deploy, before a
# VPC exists for Vpc.from_lookup to find); 'all' (default) deploys every stack.
stage = app.node.try_get_context("stage") or "all"
if stage not in ("network", "all"):
    raise ValueError(f"Context variable 'stage' must be 'network' or 'all', got '{stage}'. Please provide it using '-c stage=network|all'.")

# Account is never committed to config; it comes from the environment so the
# same config JSONs work across accounts without an aws_account_id key.
account = os.environ.get("CDK_DEFAULT_ACCOUNT")
if not account:
    raise ValueError("Environment variable 'CDK_DEFAULT_ACCOUNT' is required. Please set it before running cdk synth/deploy.")

with open('network_config.json') as f:
    config = json.load(f)
    network_config = config.get(env_name)
    if not network_config:
        raise ValueError(f"No network configuration found for environment '{env_name}' in network_config.json.")

with open('pa_config.json') as f:
    config = json.load(f)
    pa_config = config.get(env_name)
    if not pa_config:
        raise ValueError(f"No configuration found for environment '{env_name}' in pa_config.json.")

with open('db_config.json') as f:
    config = json.load(f)
    db_config = config.get(env_name)
    if not db_config:
        raise ValueError(f"No database configuration found for environment '{env_name}' in db_config.json.")

# Empty for staging and production; a short word for a second copy of the
# stacks in the same account (infra/naming.py, infra/DEPLOYMENT.md).
name_prefix = check_name_prefix(pa_config.get("name_prefix", ""))

deploy_analytics = pa_config.get("deploy_analytics", False)
if not isinstance(deploy_analytics, bool):
    raise ValueError(
        f"'deploy_analytics' for environment '{env_name}' must be a JSON boolean."
    )

if deploy_analytics:
    with open('metabase_config.json') as f:
        config = json.load(f)
        metabase_config = config.get(env_name)
        if not metabase_config:
            raise ValueError(f"No Metabase configuration found for environment '{env_name}' in metabase_config.json.")

    # The allowlist is resolved by CloudFormation at deploy time, so synth cannot
    # see its length; scripts/deploy.sh reads the parameter and passes the count.
    metabase_allowlist_size = app.node.try_get_context("metabase_allowlist_size")
    if stage == "all":
        if metabase_allowlist_size is None or not str(metabase_allowlist_size).isdigit():
            raise ValueError("Context variable 'metabase_allowlist_size' is required when analytics is deployed. scripts/deploy.sh passes it; for a manual synth use '-c metabase_allowlist_size=<number of allowlisted CIDRs>'.")
        metabase_allowlist_size = int(metabase_allowlist_size)

ops_allowlist_size = app.node.try_get_context("ops_allowlist_size")
if stage == "all":
    if ops_allowlist_size is None or not str(ops_allowlist_size).isdigit():
        raise ValueError("Context variable 'ops_allowlist_size' is required when the ops service is deployed. scripts/deploy.sh passes it; for a manual synth use '-c ops_allowlist_size=<number of allowlisted CIDRs>'.")
    ops_allowlist_size = int(ops_allowlist_size)

# The release number the image carries (RELEASE): the deploy workflow's run
# number, which only grows. scripts/deploy.sh requires it; a synth without it
# builds release 0.
release = os.environ.get("RELEASE", "0")
if not release.isdigit():
    raise ValueError(f"Environment variable 'RELEASE' must be a whole number, got {release!r}.")

# Add 'VPCManaged': true tag to all resources recursively.
# Just in case we're looking manually and need to spot what this has built.
cdk.Tags.of(app).add("VPCManaged", "true", apply_to_launched_instances=True)
# Team and Project on every resource (Nesta rule), from pa_config.json.
tag_app(app, pa_config.get("tags", {}))

# Why separate stacks?
# CDK will pick up on changes needed independently - so if
# we need to push Policy Atlas or Database updates independently, we can.
# The network stack will likely never need to change, but it's separate anyway for dependency.
net_env = Environment(
    account=account,
    region=network_config['aws_region']
)

network_stack = NetworkStack(
    app,
    prefixed(name_prefix, "PaV3NetworkStack"),
    network_config=network_config,
    env=net_env,
    aws_region=network_config['aws_region'],
    env_name=env_name,
    name_prefix=name_prefix,
)

if stage == "all":
    cert_env = Environment(
        account=account,
        region="us-east-1",
    )

    cert_stack = PaV3CertStack(
        app,
        prefixed(name_prefix, "PaV3CertStack"),
        network_config=network_config,
        auth_domain=sign_in_block(pa_config["policy_atlas_config"].get("sign_in")).get("domain"),
        env=cert_env,
        cross_region_references=True,
    )

    db_env = Environment(
        account=account,
        region=db_config['aws_region']
    )

    database_stack = DatabaseStack(
        app,
        prefixed(name_prefix, "PaV3DatabaseStack"),
        db_config=db_config,
        env=db_env,
        env_name=env_name,
        ssm_connectivity=network_stack.ssm_connectivity,
        notify_all_alarms=network_config["alerts"]["notify_all_alarms"],
        name_prefix=name_prefix,
    )

    # The network stack makes the alarm topic and stores its address in Parameter
    # Store; the database and app stacks read that value when they deploy. Nothing
    # in the templates links them (no cross-stack reference), so say the order.
    database_stack.add_dependency(network_stack)

    pa_env = Environment(
        account=account,
        region=pa_config['aws_region']
    )

    app_stack = PolicyAtlasStack(
        app,
        prefixed(name_prefix, "PaV3AppStack"),
        pa_config=pa_config,
        certificate=cert_stack.certificate,
        auth_certificate=cert_stack.auth_certificate,
        env=pa_env,
        env_name=env_name,
        ops_allowlist_size=ops_allowlist_size,
        # So the firewall's rules also cover Metabase, which shares the load balancer.
        metabase_host=(
            f"{metabase_config['metabase_subdomain']}.{metabase_config['domain_name']}"
            if deploy_analytics else None
        ),
        name_prefix=name_prefix,
        release=release,
        # Production emails every alarm; staging only a failed deploy and the
        # dead-letter queue.
        notify_all_alarms=network_config["alerts"]["notify_all_alarms"],
        writer_max_connections=db_config["writer_max_connections"],
        cross_region_references=True,
    )

    # Deployed on its own before the app stack on an update (scripts/deploy.sh),
    # so the migration runs before the services change. On a first deploy it
    # follows the app stack, which makes the ops login secret it reads.
    migrate_stack = PaV3MigrateStack(
        app,
        prefixed(name_prefix, "PaV3MigrateStack"),
        release=release,
        name_prefix=name_prefix,
        lease_seconds=pa_config["policy_atlas_config"]["backend"].get("limits", {}).get("lease_seconds"),
        env=pa_env,
    )
    app_stack.add_dependency(network_stack)
    migrate_stack.add_dependency(app_stack)

    # Only where the config names the callers (staging): see the stack's docstring.
    bedrock_identities = pa_config.get("bedrock_identities")
    if bedrock_identities:
        BedrockIdentitiesStack(
            app,
            prefixed(name_prefix, "PaV3BedrockIdentitiesStack"),
            identities_config=bedrock_identities,
            name_prefix=name_prefix,
            env=pa_env,
        )

    if deploy_analytics:
        analytics_env = Environment(
            account=account,
            region=metabase_config['aws_region']
        )

        analytics_stack = PaV3AnalyticsStack(
            app,
            prefixed(name_prefix, "PaV3AnalyticsStack"),
            metabase_config=metabase_config,
            env=analytics_env,
            env_name=env_name,
            allowlist_size=metabase_allowlist_size,
            name_prefix=name_prefix,
        )
        analytics_stack.add_dependency(network_stack)
        analytics_stack.add_dependency(database_stack)


app.synth()
