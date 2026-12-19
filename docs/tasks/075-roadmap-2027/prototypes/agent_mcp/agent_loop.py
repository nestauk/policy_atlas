"""The in-app front door: a provider-neutral tool loop over the same operation registry.

Every message (user text, assistant text, each tool call, each tool result, each run-finished
event) is stored as one row in the chat. Long work follows the deferred-tool pattern: a
start_* call returns a handle, the agent ends its turn, and the run's completion event
(posted into the chat by operations.py) wakes the agent for its next turn.
"""

from __future__ import annotations

import json
from typing import Callable

import operations as ops


def tool_specs() -> list[dict]:
    """The registry as provider-neutral tool definitions (name, description, JSON schema)."""
    return [{"name": o.name, "description": o.description, "input_schema": o.input_schema}
            for o in ops.REGISTRY.values()]


class ScriptedModel:
    """Stands in for a real model: returns a fixed sequence of actions.

    Each action is a callable taking the chat messages and returning either
    {"tool": name, "args": {...}} or {"text": "..."}. A text action ends the turn.
    """

    # ponytail: a real model plugs in here: send (messages, tool_specs()) to Bedrock or OpenAI
    # through the product's committed route file and map its tool-use blocks to this shape.
    def __init__(self, actions: list[Callable[[list[dict]], dict]]):
        self.actions = list(actions)

    def respond(self, messages: list[dict], tools: list[dict]) -> dict:
        return self.actions.pop(0)(messages)


def last_result(messages: list[dict], tool: str) -> dict:
    """The newest stored result of a tool in this chat (what a real model would read in context)."""
    return next(json.loads(m["content"]) for m in reversed(messages) if m["role"] == "tool" and m["name"] == tool)


class Agent:
    """Runs model turns against one chat, acting for one user."""

    def __init__(self, model, user: str):
        self.model = model
        self.actor = {"type": "agent", "id": "policy-agent", "client": "policy-atlas", "user": user}
        self.human = {"type": "human", "id": user, "client": "web", "user": user}

    def new_chat(self, title: str) -> str:
        with ops.LOCK:
            return ops._ensure_chat(None, title, self.human)["id"]

    def user_says(self, chat_id: str, text: str) -> None:
        with ops.LOCK:
            ops._post(chat_id, "user", text, self.human)
        self.turn(chat_id)

    def turn(self, chat_id: str, max_steps: int = 8) -> None:
        """One agent turn: call tools until the model answers in text."""
        tools = tool_specs()
        for _ in range(max_steps):
            with ops.LOCK:
                messages = list(ops.CHATS[chat_id]["messages"])
            action = self.model.respond(messages, tools)
            if "text" in action:
                with ops.LOCK:
                    ops._post(chat_id, "assistant", action["text"], self.actor)
                return
            name, args = action["tool"], {**action["args"]}
            if name.startswith("start_") and "chat_id" in ops.REGISTRY[name].input_schema["properties"]:
                args.setdefault("chat_id", chat_id)  # in-app runs file under the current chat
            with ops.LOCK:
                ops._post(chat_id, "tool_call", json.dumps(args), self.actor, name=name)
            try:
                result = ops.call(name, args, self.actor)
            except ops.OpError as exc:
                result = {"error": str(exc)}  # shown to the model so it can correct itself
            with ops.LOCK:
                ops._post(chat_id, "tool", json.dumps(result), self.actor, name=name)
        with ops.LOCK:
            ops._post(chat_id, "assistant", "(stopped: too many steps in one turn)", self.actor)
