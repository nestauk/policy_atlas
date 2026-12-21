"""One Policy Agent turn: read the chat, let the model call Labs operations, store the answer.

The turn runs in the background (a Labs ``run``). It reuses the bounded tool-loop
kernel (:func:`run_tool_loop`) and sends every model request through
``core/openai_client.py`` on the ``labs_agent`` route step.

Every tool is a Labs operation, called through :func:`run_operation` as the person
who sent the message with ``agent="policy_agent"``, so the agent's writes become
proposals. Each tool call and the final answer are stored as ``message`` rows under
the chat, in the order they happened.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from concurrent.futures import Executor
from typing import Any

from fastapi import HTTPException
from sqlalchemy.engine import Engine

from policy_atlas.api.settings import Settings
from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import (
    ModelTurn,
    openai_kwargs,
    resolve_openai_client,
    send_turn,
)
from policy_atlas.core.prompt_fields import scrub_nul, scrub_nul_deep
from policy_atlas.core.usage import UsageResult
from policy_atlas.evidence_search.synthesis.cache_modes import cache_mode_for
from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    LoopTurn,
    ToolExchange,
    run_tool_loop,
)
from policy_atlas.labs import store
from policy_atlas.labs.labs_prompt import (
    AGENT_SYSTEM_PROMPT,
    HOME_AGENT_SYSTEM_PROMPT,
    SuggestTask,
)
from policy_atlas.labs.operations import (
    REGISTRY,
    Operation,
    list_my_tasks,
    run_operation,
    task_scoped_schema,
)
from policy_atlas.labs.store import LabsError

AGENT = "policy_agent"
STEP = "labs_agent"
#: Tool rounds per turn; one more model call then forces the written answer.
TOOL_ROUNDS = 8
#: Stored messages sent with each turn; older ones are dropped first.
HISTORY_MESSAGES = 40
#: A tool result is cut to this many characters before the model reads it.
RESULT_CHARS = 12_000
#: A tool result is cut to this many characters when stored in the chat.
STORED_RESULT_CHARS = 2_000


def make_client() -> Any:
    """The provider client (tests replace this function with a fake)."""
    return resolve_openai_client(None, backend_name="Policy Agent")


def tool_name(operation_name: str) -> str:
    """An operation name as a model tool name (the provider allows no dots)."""
    return operation_name.replace(".", "__")


def offered_operations() -> list[Operation]:
    """The operations the agent may call: all but person-only ones and its own."""
    return [
        op for op in REGISTRY.values() if not op.person_only and not op.name.startswith("agent.")
    ]


def _function(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    # Not strict: the operation schemas are not written for strict mode (the
    # chat endpoint this was built on read a missing ``strict`` as false).
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": parameters,
        "strict": False,
    }


def _tool_schema(op: Operation, *, home: bool = False) -> dict[str, Any]:
    parameters = task_scoped_schema(op) if home else op.input_model.model_json_schema()
    return _function(tool_name(op.name), op.summary, parameters)


#: The New-page agent's two tools of its own, beside the task operations.
HOME_TOOLS = [
    _function(
        "list_tasks",
        "List the person's own tasks (id, name, kind), newest first.",
        {"type": "object", "properties": {}},
    ),
    _function(
        "suggest_task",
        "Offer the person a button that starts a new task of one kind with this question.",
        SuggestTask.model_json_schema(),
    ),
]


def _clip(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + " …(cut)"


def _arguments(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return scrub_nul_deep(parsed) if isinstance(parsed, dict) else {}


def _touched(result: dict[str, Any]) -> dict[str, Any] | None:
    """The Labs object a tool result is about (a proposal, an object, a run), if any."""
    for key in ("proposal", "object", "run", *result):
        value = result.get(key)
        if isinstance(value, dict) and "id" in value and "kind" in value:
            return {"id": value["id"], "kind": value["kind"]}
    return None


def _call_pair(call_id: str, name: str, arguments: Any, result: str) -> list[dict[str, Any]]:
    return [
        {
            "type": "function_call",
            "call_id": call_id,
            "name": name,
            "arguments": json.dumps(arguments),
        },
        {"type": "function_call_output", "call_id": call_id, "output": result},
    ]


def history_messages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stored chat messages (oldest first) as model messages, newest ``HISTORY_MESSAGES`` only.

    Args:
        rows: The chat's ``message`` rows, oldest first.

    Returns:
        Input items: the person's and the agent's text, and each earlier
        tool call paired with its stored result.
    """
    out: list[dict[str, Any]] = []
    for row in rows[-HISTORY_MESSAGES:]:
        payload = row["payload"]
        if payload.get("role") == "tool":
            out += _call_pair(
                f"call_{row['id']}",
                tool_name(payload["operation"]),
                payload.get("arguments", {}),
                payload.get("result", ""),
            )
        elif payload.get("role") in ("user", "assistant"):
            out.append({"role": payload["role"], "content": payload.get("text", "")})
    return out


def _exchange_messages(transcript: list[ToolExchange]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, exchange in enumerate(transcript):
        result = _clip(exchange["result"], RESULT_CHARS)
        out += _call_pair(f"call_t{index}", exchange["tool"], exchange["arguments"], result)
    return out


def tool_schemas(*, home: bool = False) -> list[dict[str, Any]]:
    """The tools the model is offered: one per operation the agent may call.

    Args:
        home: True for a chat outside any task: each operation then takes a
            ``task_id``, and ``list_tasks`` and ``suggest_task`` are added.
    """
    ops = [_tool_schema(op, home=home) for op in offered_operations()]
    return [*HOME_TOOLS, *ops] if home else ops


def ask_model(
    client: Any,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    force_emit: bool,
) -> ModelTurn:
    """Send one agent turn (traced, with retries) on the ``labs_agent`` route step.

    Args:
        client: The provider client.
        messages: Input items: the system prompt, the history, this turn's calls.
        tools: Tool definitions (:func:`tool_schemas`).
        force_emit: True on the last turn: the model must answer in text.

    Returns:
        The model's text, tool calls and token usage.
    """
    model = route().model_for(STEP)

    def once() -> ModelTurn:
        return send_turn(
            client,
            label="labs agent turn",
            **openai_kwargs(
                model,
                effort=route().effort_for(STEP),
                prompt_cache=cache_mode_for(STEP),
                timeout_s=route().timeout_for(STEP),
            ),
            input=messages,
            tools=tools,
            tool_choice="none" if force_emit else "auto",
        )

    return tracing.traced_attempts(
        tracing.get_langfuse(),
        name="labs:agent",
        step=STEP,
        call=once,
        update=lambda span, reply: span.update(
            input=messages,
            output={"text": reply.text, "tool_calls": [c.name for c in reply.tool_calls]},
            model=model,
        ),
    )


def answer(
    engine: Engine,
    *,
    executor: Executor,
    settings: Settings,
    task_id: uuid.UUID | None,
    user_id: str,
    chat_id: str,
) -> dict[str, Any]:
    """Run one agent turn on a chat whose newest message is the person's.

    Args:
        engine: Database engine.
        executor: Background pool, for ``start`` operations the agent calls.
        settings: Application settings.
        task_id: The task, or ``None`` for a chat on the New page: each tool
            call then names its task.
        user_id: The person who sent the message; tools run as them.
        chat_id: The chat.

    Returns:
        The stored answer's id and how many model turns it took.
    """
    with engine.connect() as conn:
        rows = store.list_objects(conn, task_id, "message", parent_id=chat_id)
    home = task_id is None
    base = [
        {"role": "system", "content": HOME_AGENT_SYSTEM_PROMPT if home else AGENT_SYSTEM_PROMPT},
        *history_messages(list(reversed(rows))),
    ]
    ops = offered_operations()
    schemas = tool_schemas(home=home)
    client = make_client()

    def save(role: str, text: str, **extra: Any) -> dict[str, Any]:
        with engine.begin() as conn:
            return store.create(
                conn,
                task_id=task_id,
                kind="message",
                user_id=user_id,
                agent=AGENT,
                parent_id=chat_id,
                title=text[:80],
                payload={"role": role, "text": text, **extra},
            )

    def tool(op: Operation) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def call(arguments: dict[str, Any]) -> dict[str, Any]:
            arguments = dict(arguments)
            try:
                on_task = task_id or uuid.UUID(str(arguments.pop("task_id", "")))
            except ValueError:
                return {"error": "task_id is required: a task id from list_tasks."}
            try:
                result = run_operation(
                    engine=engine,
                    executor=executor,
                    settings=settings,
                    task_id=on_task,
                    user_id=user_id,
                    agent=AGENT,
                    name=op.name,
                    args=arguments,
                )
            except LabsError as exc:
                result = {"error": exc.message}
            except HTTPException as exc:
                result = {"error": str(exc.detail)}
            save(
                "tool",
                op.name,
                operation=op.name,
                arguments=arguments,
                result=_clip(result, STORED_RESULT_CHARS),
                touched=_touched(result),
            )
            return result

        return call

    def turn(transcript: list[ToolExchange], *, force_emit: bool) -> UsageResult[LoopTurn]:
        messages = [*base, *_exchange_messages(transcript)]
        reply = ask_model(client, messages, schemas, force_emit=force_emit)
        if reply.tool_calls and not force_emit:
            calls = [
                {"tool": c.name, "arguments": _arguments(c.arguments)} for c in reply.tool_calls
            ]
            return {"emission": None, "tool_calls": calls, "malformed": 0}, reply.usage
        return {"emission": scrub_nul(reply.text), "tool_calls": [], "malformed": 0}, reply.usage

    def own(name: str, work: Callable[[dict[str, Any]], dict[str, Any]]) -> Any:
        def call(arguments: dict[str, Any]) -> dict[str, Any]:
            result = work(arguments)
            extra = {"suggestion": result["suggestion"]} if "suggestion" in result else {}
            stored = _clip(result, STORED_RESULT_CHARS)
            save("tool", name, operation=name, arguments=arguments, result=stored, **extra)
            return result

        return call

    def suggest(arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"suggestion": SuggestTask.model_validate(arguments).model_dump()}
        except ValueError as exc:
            return {"error": str(exc)}

    tools = {tool_name(op.name): tool(op) for op in ops}
    if home:
        tools["list_tasks"] = own("list_tasks", lambda _: list_my_tasks(engine, user_id))
        tools["suggest_task"] = own("suggest_task", suggest)
    result = run_tool_loop(
        turn,
        tools=tools,
        turn_cap=TOOL_ROUNDS + 1,
        emit_label="answer",
        langfuse_client=tracing.get_langfuse(),
    )
    saved = save("assistant", str(result["emission"]))
    return {"message_id": saved["id"], "turns": result["turns_used"]}
