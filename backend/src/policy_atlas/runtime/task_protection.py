"""Task protection: a worker asks AWS's container service (ECS) not to stop it.

In plain words: while a worker holds runs, a deploy or a scale-in would stop
its container and cut those runs off. ECS lets a container protect itself for
a set number of minutes by calling the ECS agent on its own host:
``PUT $ECS_AGENT_URI/task-protection/v1/state`` with
``{"ProtectionEnabled": true, "ExpiresInMinutes": n}``. ECS then does not stop
the container until the protection ends or is turned off. The address is on
the container's own host (link-local), not an outside service.

``ECS_AGENT_URI`` is set by ECS only; on a laptop and in tests there is no
protection. A failed call is logged and never stops the worker: the next look
tries again.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

import structlog

log = structlog.get_logger()

#: Seconds one call to the agent may take.
CALL_TIMEOUT_S = 5.0


class TaskProtection:
    """Turns this container's ECS task protection on and off.

    Args:
        agent_uri: The ECS agent's address (``ECS_AGENT_URI``).
    """

    def __init__(self, agent_uri: str) -> None:
        self.url = agent_uri.rstrip("/") + "/task-protection/v1/state"

    @classmethod
    def from_environment(cls) -> TaskProtection | None:
        """The container's protection, or ``None`` when not run by ECS."""
        uri = os.environ.get("ECS_AGENT_URI")
        return cls(uri) if uri else None

    def protect(self, minutes: int) -> bool:
        """Ask ECS not to stop this task for ``minutes`` minutes from now.

        Args:
            minutes: How long, 1 or more (ECS allows up to 2,880).

        Returns:
            Whether ECS confirmed the protection.
        """
        return self._put({"ProtectionEnabled": True, "ExpiresInMinutes": minutes})

    def release(self) -> bool:
        """Turn the protection off, so ECS may stop this task again.

        Returns:
            Whether ECS confirmed it.
        """
        return self._put({"ProtectionEnabled": False})

    def _put(self, body: dict[str, Any]) -> bool:
        request = urllib.request.Request(  # noqa: S310 - the address is ECS's own agent
            self.url,
            data=json.dumps(body).encode(),
            method="PUT",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=CALL_TIMEOUT_S) as response:  # noqa: S310
                answer = json.loads(response.read() or b"{}")
        except Exception as exc:  # noqa: BLE001 - a refused call is logged, never fatal
            log.warning(
                "worker.protection_failed",
                enabled=body["ProtectionEnabled"],
                error=type(exc).__name__,
            )
            return False
        # The agent answers 200 with a "failure" or "error" member when ECS refused.
        refused = answer.get("failure") or answer.get("error")
        if refused or "protection" not in answer:
            log.warning(
                "worker.protection_refused",
                enabled=body["ProtectionEnabled"],
                reason=str(refused)[:200] if refused else "no protection in the answer",
            )
            return False
        log.info(
            "worker.protection_set",
            enabled=body["ProtectionEnabled"],
            minutes=body.get("ExpiresInMinutes"),
        )
        return True
