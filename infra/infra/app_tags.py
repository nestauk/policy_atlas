"""Tags set once at the app root, so every taggable resource carries them."""
import aws_cdk as cdk
from constructs import IConstruct

REQUIRED_TAGS = ("Team", "Project")


def tag_app(scope: IConstruct, tags: dict) -> None:
    """Add the ``Team`` and ``Project`` tags (and any others given) to everything under ``scope``.

    Args:
        scope: The CDK app (or any construct) to tag recursively.
        tags: Tag names to values, from the ``tags`` block of pa_config.json.

    Raises:
        ValueError: If ``Team`` or ``Project`` is missing or empty.
    """
    missing = [name for name in REQUIRED_TAGS if not tags.get(name)]
    if missing:
        raise ValueError(f"pa_config.json 'tags' must set {', '.join(missing)}.")
    for name, value in tags.items():
        cdk.Tags.of(scope).add(name, value, apply_to_launched_instances=True)
