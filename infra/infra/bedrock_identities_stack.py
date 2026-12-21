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


def deployment_model_statements(region: str, account: str, models: list[str]) -> list[iam.PolicyStatement]:
    """The rights to call the deployment's route models through a Bedrock API key.

    The deployment calls only its route's models, through their inference
    profiles in this Region; the profiles may route the call to the model in
    other Regions. Shared by the deployment user here and, where the app makes
    its own short-term key, by the app's task roles (policy_atlas_stack.py).

    Args:
        region: The stack's Region.
        account: The stack's account.
        models: The inference profile ids of the deployment's model route.

    Returns:
        The policy statements: invoke through the profiles, invoke the foundation
        models only through those profiles, invoke in the account's default Bedrock
        project, and use a Bedrock API key.
    """
    profiles = [f"arn:aws:bedrock:{region}:{account}:inference-profile/{model}" for model in models]
    foundation_models = sorted({_foundation_model_id(model) for model in models})
    return [
        iam.PolicyStatement(actions=INVOKE_ACTIONS, resources=profiles),
        # Bedrock's OpenAI-format address files a call with no project under the
        # account's "default" project and checks the invoke right on that project
        # too. Without it a key made from a role is refused (HTTP 401).
        iam.PolicyStatement(
            actions=INVOKE_ACTIONS,
            resources=[f"arn:aws:bedrock:{region}:{account}:project/default"],
        ),
        iam.PolicyStatement(
            actions=INVOKE_ACTIONS,
            resources=[
                arn
                for model in foundation_models
                for arn in (f"arn:aws:bedrock:*::foundation-model/{model}",
                            f"arn:aws:bedrock:::foundation-model/{model}")
            ],
            conditions={"StringEquals": {"bedrock:InferenceProfileArn": profiles}},
        ),
        iam.PolicyStatement(actions=[BEARER_TOKEN_ACTION], resources=["*"]),
    ]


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

        deployment_statements = deployment_model_statements(
            self.region, self.account, identities_config["deployment_models"]
        )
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
