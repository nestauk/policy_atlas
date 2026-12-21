"""Bedrock caller identities: users and rights only, never a key."""
import json
import re
import tomllib

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.bedrock_identities_stack import BedrockIdentitiesStack
from tests.unit.test_synth import ENV, INFRA_ROOT, _load_environments, _resources

ENVIRONMENTS = _load_environments("pa_config.json")
STAGING = ENVIRONMENTS["staging"]["bedrock_identities"]
MODEL_ROUTES = INFRA_ROOT.parent / "backend" / "src" / "policy_atlas" / "model_routes.toml"


def _template() -> dict:
    app = cdk.App()
    stack = BedrockIdentitiesStack(app, "Identities", identities_config=STAGING, env=ENV)
    return Template.from_stack(stack).to_json()


TEMPLATE = _template()


def _policy_for(user_name: str) -> list[dict]:
    (user_id,) = [
        logical_id
        for logical_id, user in _resources(TEMPLATE, "AWS::IAM::User")
        if user["Properties"]["UserName"] == user_name
    ]
    (policy,) = [
        policy["Properties"]["PolicyDocument"]["Statement"]
        for _, policy in _resources(TEMPLATE, "AWS::IAM::Policy")
        if {"Ref": user_id} in policy["Properties"]["Users"]
    ]
    return policy


def test_only_staging_has_bedrock_identities():
    assert [name for name, env in ENVIRONMENTS.items() if env.get("bedrock_identities")] == ["staging"]


def test_one_user_for_the_deployment_each_developer_and_evaluations_with_opaque_names():
    names = sorted(user["Properties"]["UserName"] for _, user in _resources(TEMPLATE, "AWS::IAM::User"))
    expected = [STAGING["deployment"], *STAGING["developers"], STAGING["evaluation"]]
    assert names == sorted(expected)
    assert all(re.fullmatch(r"pa-bedrock-[a-z0-9-]+", name) for name in names)
    for _, user in _resources(TEMPLATE, "AWS::IAM::User"):
        tags = {tag["Key"]: tag["Value"] for tag in user["Properties"]["Tags"]}
        assert tags["bedrock-caller"] == user["Properties"]["UserName"]


def test_no_key_password_or_managed_policy_is_made():
    types = {resource["Type"] for resource in TEMPLATE["Resources"].values()}
    assert types == {"AWS::IAM::User", "AWS::IAM::Policy"}
    for _, user in _resources(TEMPLATE, "AWS::IAM::User"):
        assert "LoginProfile" not in user["Properties"]
        assert "ManagedPolicyArns" not in user["Properties"]


def test_the_deployment_calls_only_its_route_models():
    statements = _policy_for(STAGING["deployment"])
    rendered = json.dumps(statements)
    for model in STAGING["deployment_models"]:
        assert f"inference-profile/{model}" in rendered
    model_statements = [s for s in statements if s["Action"] != "bedrock:CallWithBearerToken"]
    for statement in model_statements:
        assert statement["Action"] == ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        assert "*" not in json.dumps(statement["Resource"]).replace("arn:aws:bedrock:*::", "")
    # The foundation models are reachable only through those profiles.
    (through_profiles,) = [s for s in model_statements if "Condition" in s]
    assert "bedrock:InferenceProfileArn" in through_profiles["Condition"]["StringEquals"]
    # The OpenAI-format address also checks the invoke right on the default project.
    assert ":project/default" in rendered


def test_deployment_models_match_the_bedrock_route():
    route = tomllib.loads(MODEL_ROUTES.read_text())["routes"]["bedrock"]
    route_models = {*route["text"].values(), route["embeddings"]["model"]}
    assert set(STAGING["deployment_models"]) == route_models


def test_developers_and_evaluations_may_call_any_bedrock_model_and_nothing_else():
    for user_name in (*STAGING["developers"], STAGING["evaluation"]):
        statements = _policy_for(user_name)
        actions = {
            action
            for statement in statements
            for action in (statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]])
        }
        assert actions == {
            "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:CallWithBearerToken",
        }
