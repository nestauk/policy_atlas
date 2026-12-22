"""Every model request carries its step's timeout and none retries silently (task 057, D12).

A source scan over ``backend/src/policy_atlas`` (Python's own parser, not text
search), so a new call site cannot skip the rule:

- ``resolve_openai_client(...)`` is never given ``timeout=`` or ``max_retries=``
  (the client never retries on its own and has no timeout of its own);
- every ``openai_kwargs(...)``, ``parse_structured(...)`` and ``traced_parse(...)``
  call passes ``timeout_s=`` (and ``traced_parse`` passes ``step=``);
- no ``OpenAI(...)`` client is built outside ``core/openai_client.py``;
- a generation observation is opened only by ``tracing.traced_attempts`` (up to
  ``MODEL_CALL_ATTEMPTS`` attempts, each its own generation), except at the sites
  listed in :data:`NOT_WRAPPED` with the reason.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "policy_atlas"

#: Generation observations deliberately NOT opened through ``traced_attempts``,
#: keyed ``(module path under src/policy_atlas, enclosing class/function path)``.
#:
#: The chat tool turn and final parse are wrapped in ``traced_attempts``.
NOT_WRAPPED: dict[tuple[str, str], str] = {
    # traced_attempts itself opens one generation per attempt.
    ("core/tracing.py", "traced_attempts"): "the wrapper's own per-attempt observation",
    (
        "evidence_search/synthesis/synthesis_backend.py",
        "OpenAISynthesisBackend.section_emit_stream",
    ): (
        "exempt-stream: the streamed section emit sends prose to the user as it arrives; "
        "its timeout bounds the gap between chunks; one non-streamed re-run on failure, "
        "in section_emit_stream"
    ),
    (
        "evidence_search/synthesis/synthesis_backend.py",
        "OpenAISynthesisBackend.write_case_studies_stream",
    ): (
        "exempt-stream: the case-study cards reach the user as each closes (task 058, "
        "round 7); its timeout bounds the gap between chunks; one non-streamed run of "
        "write_case_studies (with its own retries) on failure"
    ),
    (
        "evidence_search/synthesis/synthesis_backend.py",
        "OpenAISynthesisBackend.write_key_findings_stream",
    ): (
        "exempt-stream: the key findings reach the user as they are written (task 058, "
        "round 8); its timeout bounds the gap between chunks; one non-streamed run of "
        "write_key_findings (with its own retries) on failure"
    ),
    (
        "evidence_search/synthesis/synthesis_backend.py",
        "OpenAISynthesisBackend.write_full_report_intro_stream",
    ): (
        "exempt-stream: the introduction reaches the user as it is written (task 058, "
        "round 8); its timeout bounds the gap between chunks; one non-streamed run of "
        "write_full_report_intro (with its own retries) on failure"
    ),
    ("theory_of_change/backend.py", "OpenAITocBackend._stream_parse"): (
        "exempt-stream: the theory of change report reaches the user field by field as it "
        "is written (task 054's 058 alignment, S4), and the first draft box by box and "
        "connection by connection (task 054, S12); its timeout bounds the gap between "
        "chunks and first_content_s the wait for the first words; one non-streamed run of "
        "report or draft (with its own retries) on failure, in report_stream.write_streamed "
        "and draft_stream.draft_streamed"
    ),
    ("runtime/chat_backend_openai.py", "OpenAIChatBackend._reply_attempt"): (
        "exempt-stream: the chat reply prose reaches the user as it arrives; one traced "
        "retry before the first text piece, in _stream_reply; the timeout bounds the gap "
        "between chunks"
    ),
    ("runtime/task_agent.py", "OpenAITaskAgentBackend._stream_attempt"): (
        "exempt-stream: the planner reply reaches the user as it arrives; one traced "
        "pre-token retry; the timeout bounds the gap between chunks"
    ),
    (
        "evidence_search/sourcing/search_generation.py",
        "ClaudeSearchGenerationBackend.generate_queries",
    ): (
        "exempt-boto: ClaudeSearchGenerationBackend's Bedrock converse call; not an OpenAI "
        "request, no route step, only the unused bedrock-claude route selects it. botocore "
        "makes one attempt with a 60 s read timeout (BEDROCK_CLIENT_CONFIG)."
    ),
}


@dataclass(frozen=True)
class _Call:
    module: str
    function: str
    line: int
    callee: str
    keywords: frozenset[str]
    as_type: str | None


def _callee(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _calls() -> list[_Call]:
    found: list[_Call] = []
    for path in sorted(SRC.rglob("*.py")):
        module = path.relative_to(SRC).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def visit(node: ast.AST, function: str, module: str = module) -> None:
            for child in ast.iter_child_nodes(node):
                name = function
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    name = child.name if function == "<module>" else f"{function}.{child.name}"
                if isinstance(child, ast.Call):
                    as_type = next(
                        (
                            kw.value.value
                            for kw in child.keywords
                            if kw.arg == "as_type"
                            and isinstance(kw.value, ast.Constant)
                            and isinstance(kw.value.value, str)
                        ),
                        None,
                    )
                    found.append(
                        _Call(
                            module=module,
                            function=function,
                            line=child.lineno,
                            callee=_callee(child),
                            keywords=frozenset(kw.arg for kw in child.keywords if kw.arg),
                            as_type=as_type,
                        )
                    )
                visit(child, name)

        visit(tree, "<module>")
    return found


CALLS = _calls()


def _where(call: _Call) -> str:
    return f"{call.module}:{call.line} ({call.function})"


def test_the_scan_sees_the_sites() -> None:
    """Guard against a scan that silently finds nothing."""
    builders = [c for c in CALLS if c.callee == "resolve_openai_client"]
    # + OpenAITocBackend (054), the streamed intro (058, round 8) and the reads backend,
    # then the five Labs sites (value-model draft and sketch, Policy Agent, critical review,
    # expert map)
    assert len(builders) == 30
    assert any(c.callee == "parse_structured" for c in CALLS)
    assert any(c.callee == "traced_parse" for c in CALLS)


def test_no_client_is_given_a_timeout_or_a_retry_count() -> None:
    offenders = [
        _where(c)
        for c in CALLS
        if c.callee == "resolve_openai_client" and c.keywords & {"timeout", "max_retries"}
    ]
    assert offenders == []


@pytest.mark.parametrize("callee", ["openai_kwargs", "parse_structured", "traced_parse"])
def test_every_request_helper_call_passes_its_step_timeout(callee: str) -> None:
    offenders = [
        _where(c)
        for c in CALLS
        if c.callee == callee
        and c.module != "core/openai_client.py"
        and "timeout_s" not in c.keywords
    ]
    assert offenders == []


def test_every_traced_parse_call_names_its_step() -> None:
    offenders = [
        _where(c) for c in CALLS if c.callee == "traced_parse" and "step" not in c.keywords
    ]
    assert offenders == []


def test_no_openai_client_is_built_outside_the_client_module() -> None:
    offenders = [
        _where(c) for c in CALLS if c.callee == "OpenAI" and c.module != "core/openai_client.py"
    ]
    assert offenders == []


def test_only_traced_attempts_opens_generations_outside_the_exempt_sites() -> None:
    offenders = [
        _where(c)
        for c in CALLS
        if c.as_type == "generation" and (c.module, c.function) not in NOT_WRAPPED
    ]
    assert offenders == []


def test_every_exempt_site_still_exists() -> None:
    """A stale exemption would hide a new site behind an old name."""
    present = {(c.module, c.function) for c in CALLS if c.as_type == "generation"}
    assert set(NOT_WRAPPED) <= present
