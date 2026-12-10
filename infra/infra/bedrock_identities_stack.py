"""IAM users that call Amazon Bedrock, so each caller's calls and spend can be told apart.

Deployed only in an environment whose pa_config.json has a
``bedrock_identities`` block (staging). Each user is named by an opaque id from
that block, never by a person. The stack makes users and their permissions
only: a person makes each user's Bedrock API key by hand, with an end date
(infra/DEPLOYMENT.md), so no key is ever in a template or the repository.
"""
from aws_cdk import Stack, Tags, aws_iam as iam
from constructs import Construct

from infra.naming import prefixed

# Every Bedrock API key call needs this beside the model action.
BEARER_TOKEN_ACTION = "bedrock:CallWithBearerToken"
INVOKE_ACTIONS = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
# Cost allocation: tag key that names the caller on each user.
CALLER_TAG = "bedrock-caller"


def _foundation_model_id(inference_profile_id: str) -> str:
    """``global.openai.gpt-6-luna`` -> ``openai.gpt-6-luna``; a plain model id is returned as is."""
    prefix, _, rest = inference_profile_id.partition(".")
    return rest if prefix in ("global", "eu", "us", "apac") else inference_profile_id


class BedrockIdentitiesStack(Stack):
    """One deployment user, one user for each developer and one for evaluations."""

    def __init__(self, scope: Construct, id: str, *, identities_config: dict,
                 name_prefix: str = "", **kwargs) -> None:
        """Make the users and their inline policies.

        Args:
            scope: The CDK app.
            id: Stack id.
            identities_config: The ``bedrock_identities`` block: ``deployment``
                (user id), ``developers`` (user ids), ``evaluation`` (user id) and
                ``deployment_models`` (the inference profile ids of the
                deployment's model route).
            name_prefix: The environment's name prefix (infra/naming.py).
            **kwargs: Passed to ``Stack`` (``env`` and so on).
        """
        super().__init__(scope, id, **kwargs)

        # The deployment calls only its route's models, through their
        # inference profiles in this Region; the profiles may route the
        # call to the model in other Regions.
        profiles = [
            f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/{model}"
            for model in identities_config["deployment_models"]
        ]
        models = sorted({_foundation_model_id(model) for model in identities_config["deployment_models"]})
        deployment_statements = [
            iam.PolicyStatement(actions=INVOKE_ACTIONS, resources=profiles),
            iam.PolicyStatement(
                actions=INVOKE_ACTIONS,
                resources=[
                    arn
                    for model in models
                    for arn in (f"arn:aws:bedrock:*::foundation-model/{model}",
                                f"arn:aws:bedrock:::foundation-model/{model}")
                ],
                conditions={"StringEquals": {"bedrock:InferenceProfileArn": profiles}},
            ),
            iam.PolicyStatement(actions=[BEARER_TOKEN_ACTION], resources=["*"]),
        ]
        # Developers and evaluations may call any Bedrock model, and nothing else.
        any_model_statements = [
            iam.PolicyStatement(actions=INVOKE_ACTIONS, resources=["arn:aws:bedrock:*"]),
            iam.PolicyStatement(actions=[BEARER_TOKEN_ACTION], resources=["*"]),
        ]

        callers = [(identities_config["deployment"], deployment_statements)]
        callers += [(developer, any_model_statements) for developer in identities_config["developers"]]
        callers.append((identities_config["evaluation"], any_model_statements))
        for user_name, statements in callers:
            user = iam.User(self, f"User-{user_name}", user_name=prefixed(name_prefix, user_name))
            user.attach_inline_policy(iam.Policy(self, f"Policy-{user_name}", statements=statements))
            Tags.of(user).add(CALLER_TAG, user_name)
