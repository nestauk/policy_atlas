"""Make the eval's shared module importable when a script in this folder runs directly.

Python puts only the running script's own folder on the import path. The shared code
(``options_eval.py``) lives one level up, so every script below the root imports this
module first. An identical copy sits in ``checks/`` and ``tests/``.
"""

import sys
from pathlib import Path

_root = next(
    p for p in Path(__file__).resolve().parents if (p / "options_eval.py").is_file()
)
if str(_root) not in sys.path:
    sys.path.insert(1, str(_root))
