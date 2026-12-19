"""Labs: the in-app space where new features are tried before they get their own tables.

Every Labs object is a row of ``labs_object`` (``store.py``); every action is an
operation (``operations.py``) that the web page, the in-app agent and outside
assistants call alike.

To add a capability, add its module's dotted name to ``CAPABILITY_MODULES``.
Importing the module registers its operations.
"""

from importlib import import_module

CAPABILITY_MODULES = (
    "policy_atlas.labs.vfm.ops",
    "policy_atlas.labs.agent.ops",
    "policy_atlas.labs.editing.ops",
    "policy_atlas.labs.collab.ops",
    "policy_atlas.labs.review.ops",
    "policy_atlas.labs.experts.ops",
)

for _module in CAPABILITY_MODULES:
    import_module(_module)
