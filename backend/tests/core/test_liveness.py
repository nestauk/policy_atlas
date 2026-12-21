"""The liveness hub: heartbeats, remembered state, forgetting and the context helpers.

Every test drives a ``TickHub`` with a fake clock and no scheduler, calling
``sweep()`` by hand. What a stream shows is read the way the
product reads it: the hub's changed state copied to the tick store, then read
by a stream (``tests.liveness_support``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import get_args

import pytest

from policy_atlas.api.contract import StageKey
from policy_atlas.core import liveness
from policy_atlas.core.liveness import (
    DRAFT_MAX_CHARS,
    HEARTBEAT_SECONDS,
    MEMORY_TTL_SECONDS,
    HubMessage,
    SearchQuery,
    SectionCard,
    SectionClaim,
    SectionDelta,
    SectionRevising,
    SectionSources,
    SourceNote,
    ThemesFound,
    Tick,
    TickHub,
)
from tests.liveness_support import Store


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _ticks(messages: list[HubMessage]) -> list[Tick]:
    assert all(isinstance(m, Tick) for m in messages)
    return [m for m in messages if isinstance(m, Tick)]


TASK = uuid.UUID(int=1)
RUN = uuid.UUID(int=2)


def _hub(*, run: bool = True) -> tuple[TickHub, FakeClock, Store]:
    """A hub and its store; with ``run``, the task's run has begun (only runs are stored)."""
    clock = FakeClock()
    hub = TickHub(clock=clock, schedule=None)
    if run:
        hub.begin_run(TASK, RUN)
    return hub, clock, Store(hub)


def test_heartbeats_repeat_the_last_tick_every_ten_seconds_while_a_call_is_open() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    hub.call_opened(TASK, "classify")
    hub.publish_tick(TASK, stage="classify", activity="Classifying", done=3, total=9)
    original = _ticks(stream.read())[0]

    beats: list[float] = []
    for at in (10.0, 20.0, 30.0, 35.0):
        clock.now = at
        hub.sweep()
        for tick in _ticks(stream.read()):
            beats.append(at)
            assert tick.heartbeat is True
            assert (tick.stage, tick.activity, tick.done, tick.total, tick.unit) == (
                original.stage,
                original.activity,
                original.done,
                original.total,
                original.unit,
            )
    assert beats == [10.0, 20.0, 30.0]

    hub.call_closed(TASK, "classify")
    clock.now = 60.0
    hub.sweep()
    assert stream.read() == []


def test_a_hook_tick_never_overwrites_a_loop_tick_but_a_loop_tick_overwrites_a_hook() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    hub.publish_tick(TASK, stage="classify", activity="3 of 9 documents")
    assert [t.activity for t in _ticks(stream.read())] == ["3 of 9 documents"]
    clock.now = 0.1
    hub.publish_tick(TASK, stage="classify", activity="Classifying", source="hook")
    assert stream.read() == []
    clock.now = 0.2  # the hook loses to the loop tick just before it
    hub.publish_tick(TASK, stage="classify", activity="4 of 9 documents")
    hub.publish_tick(TASK, stage="classify", activity="Classifying", source="hook")
    assert [t.activity for t in _ticks(stream.read())] == ["4 of 9 documents"]

    hub.publish_tick(TASK, stage="screen", activity="Screening", source="hook")
    assert [t.activity for t in _ticks(stream.read())] == ["Screening"]
    clock.now = 3.0
    hub.publish_tick(TASK, stage="screen", activity="5 of 9 documents")
    assert [t.activity for t in _ticks(stream.read())] == ["5 of 9 documents"]
    assert [m.activity for m in store.snapshot() if isinstance(m, Tick)] == [
        "4 of 9 documents",
        "5 of 9 documents",
    ]


def test_snapshot_gives_a_mid_stage_mid_section_client_the_last_ticks_then_the_draft() -> None:
    hub, clock, store = _hub()
    hub.publish_tick(TASK, stage="classify", activity="done classifying")
    hub.publish_tick(TASK, stage="synthesise", activity="first", section="Costs")
    clock.now = 1.0
    hub.publish_tick(TASK, stage="synthesise", activity="Writing", section="Costs")
    hub.publish_delta(TASK, index=2, text="The first ")
    hub.publish_delta(TASK, index=2, text="sentence.")

    stream = store.stream()
    snapshot = stream.read()
    assert len(snapshot) == 3
    classify, synthesise, draft = snapshot
    assert isinstance(classify, Tick) and classify.activity == "done classifying"
    assert isinstance(synthesise, Tick) and synthesise.activity == "Writing"
    assert synthesise.heartbeat is False
    assert isinstance(draft, SectionDelta)
    assert (draft.index, draft.text, draft.mode) == (2, "The first sentence.", "replace")

    # Later text reaches the new client as appends after its replace.
    hub.publish_delta(TASK, index=2, text=" More.")
    later = stream.read()
    assert len(later) == 1 and isinstance(later[0], SectionDelta)
    assert (later[0].text, later[0].mode) == (" More.", "append")


def test_the_draft_concatenates_resets_and_is_capped_and_a_stream_sees_it_to_the_cap() -> None:
    hub, clock, store = _hub()

    def draft() -> SectionDelta:
        last = store.snapshot()[-1]
        assert isinstance(last, SectionDelta)
        return last

    hub.publish_delta(TASK, index=0, text="Alpha ")
    hub.publish_delta(TASK, index=0, text="beta")
    assert draft().text == "Alpha beta"

    hub.publish_delta(TASK, index=0, text="Fresh", mode="replace")
    assert draft().text == "Fresh"

    hub.publish_delta(TASK, index=1, text="Next section")
    current = draft()
    assert (current.index, current.text) == (1, "Next section")

    # A stream reading along gets the text whole up to the cap, and nothing past it.
    stream = store.stream()
    stream.read()
    long_text = "".join(f"{n:07d}" for n in range(DRAFT_MAX_CHARS // 7 + 100))
    hub.publish_delta(TASK, index=3, text=long_text, mode="replace")
    [sent] = stream.read()
    assert isinstance(sent, SectionDelta) and sent.text == long_text[:DRAFT_MAX_CHARS]
    assert len(draft().text) == DRAFT_MAX_CHARS

    clock.now = 10.0
    hub.publish_delta(TASK, index=4, text="y" * (DRAFT_MAX_CHARS + 10))
    [sent] = stream.read()
    assert isinstance(sent, SectionDelta) and sent.text == "y" * DRAFT_MAX_CHARS
    hub.publish_delta(TASK, index=4, text="z")
    assert stream.read() == []
    assert len(draft().text) == DRAFT_MAX_CHARS


def test_appends_between_two_reads_arrive_as_one_and_revising_comes_after_its_text() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    for i, piece in enumerate(("One ", "two ", "three.")):
        clock.now = i * 0.03
        hub.publish_delta(TASK, index=0, text=piece)
    merged = stream.read()
    assert len(merged) == 1 and isinstance(merged[0], SectionDelta)
    assert (merged[0].text, merged[0].mode) == ("One two three.", "replace")

    hub.publish_delta(TASK, index=0, text=" Four.")
    assert [(m.text, m.mode) for m in stream.read() if isinstance(m, SectionDelta)] == [
        (" Four.", "append")
    ]
    hub.publish_delta(TASK, index=0, text="Rewritten.", mode="replace")
    assert [(m.text, m.mode) for m in stream.read() if isinstance(m, SectionDelta)] == [
        ("Rewritten.", "replace")
    ]

    hub.publish_delta(TASK, index=0, text=" Five.")
    hub.publish_revising(TASK, index=0, spans=[(0, 10)])
    revising = stream.read()
    assert isinstance(revising[0], SectionDelta) and revising[0].text == " Five."
    assert isinstance(revising[1], SectionRevising)
    assert revising[1].spans == ((0, 10),)


def test_runs_and_stages_clear_only_their_own_memory() -> None:
    hub, clock, store = _hub(run=False)
    parent, child = uuid.uuid4(), uuid.uuid4()

    def fill() -> None:
        hub.publish_tick(TASK, stage="option_searches", activity="2 of 5 searches")
        hub.publish_tick(TASK, stage="synthesise", activity="Writing")
        hub.publish_delta(TASK, index=0, text="Draft", mode="replace")
        hub.call_opened(TASK, "synthesise")

    hub.begin_run(TASK, parent)
    fill()
    assert len(store.snapshot()) == 3

    hub.begin_run(TASK, child, parent_run_id=parent)
    assert len(store.snapshot()) == 3
    hub.end_run(TASK, child)
    assert len(store.snapshot()) == 3

    hub.end_stage(TASK, "option_searches")
    remaining = store.snapshot()
    assert [m.stage for m in remaining if isinstance(m, Tick)] == ["synthesise"]
    assert any(isinstance(m, SectionDelta) for m in remaining)

    hub.end_stage(TASK, "synthesise")
    assert store.snapshot() == []

    fill()
    hub.end_run(TASK, parent)
    assert store.snapshot() == []

    hub.begin_run(TASK, parent)
    fill()
    hub.begin_run(TASK, uuid.uuid4())  # a re-run shows no stale activity
    assert store.snapshot() == []
    # Open-call counters went too: no heartbeat follows.
    stream = store.stream()
    hub.publish_tick(TASK, stage="synthesise", activity="Writing again")
    stream.read()
    clock.now = HEARTBEAT_SECONDS * 2
    hub.sweep()
    assert stream.read() == []


def test_memory_untouched_for_ten_minutes_expires() -> None:
    hub, clock, store = _hub()
    hub.publish_tick(TASK, stage="classify", activity="old")
    hub.publish_delta(TASK, index=0, text="old draft", mode="replace")
    clock.now = MEMORY_TTL_SECONDS - 1
    hub.publish_tick(TASK, stage="screen", activity="fresh")

    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    snapshot = store.snapshot()
    assert [m.activity for m in snapshot if isinstance(m, Tick)] == ["fresh"]
    assert not any(isinstance(m, SectionDelta) for m in snapshot)
    memory = hub._tasks[TASK]
    assert list(memory.stages) == [("screen", None)]
    assert memory.draft is None

    clock.now = MEMORY_TTL_SECONDS * 3
    hub.sweep()
    assert TASK not in hub._tasks
    assert store.snapshot() == []


def test_memory_holds_one_tick_per_stage_and_one_draft() -> None:
    hub, clock, store = _hub()
    stages = get_args(StageKey)
    assert len(stages) == 51
    for round_ in range(20):
        clock.now = round_ * 1.0
        for stage in stages:
            hub.publish_tick(TASK, stage=stage, activity=f"{stage} {round_}")
        hub.publish_delta(TASK, index=round_ % 3, text="more text ")
    snapshot = store.snapshot()
    ticks = [m for m in snapshot if isinstance(m, Tick)]
    drafts = [m for m in snapshot if isinstance(m, SectionDelta)]
    assert [t.stage for t in ticks] == list(stages)
    assert {t.activity for t in ticks} == {f"{stage} 19" for stage in stages}
    assert len(drafts) == 1
    memory = hub._tasks[TASK]
    assert len(memory.stages) == 51


def test_context_helpers_publish_for_the_bound_task_and_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub(run=False)
    monkeypatch.setattr(liveness, "tick_hub", hub)
    stream = store.stream()

    liveness.publish_progress(activity="nobody bound")
    liveness.publish_verb("Classifying")
    liveness.model_call_opened()
    assert stream.read() == []
    assert hub._tasks == {}

    hub.begin_run(TASK, RUN)
    with liveness.task_liveness(TASK, stage="classify"):
        assert liveness.current_task_id() == TASK
        assert liveness.current_stage() == "classify"
        liveness.publish_progress(activity="3 of 9 documents", done=3, total=9, unit="documents")
        liveness.model_call_opened()
        liveness.model_call_opened()
        assert hub._tasks[TASK].stages[("classify", None)].open_calls == 2
        liveness.model_call_closed()
        assert hub._tasks[TASK].stages[("classify", None)].open_calls == 1
        liveness.model_call_closed()
        assert hub._tasks[TASK].stages[("classify", None)].open_calls == 0
    ticks = _ticks(stream.read())
    assert [(t.stage, t.activity, t.done, t.total, t.unit) for t in ticks] == [
        ("classify", "3 of 9 documents", 3, 9, "documents")
    ]
    assert liveness.current_task_id() is None
    assert liveness.current_stage() is None

    with liveness.task_liveness(TASK):
        liveness.publish_verb("Classifying")
        liveness.model_call_opened()
    assert stream.read() == []
    assert (None, None) not in hub._tasks[TASK].stages


def test_memory_arms_one_sweep_and_it_re_arms_while_a_task_is_remembered() -> None:
    scheduled: list[tuple[float, Callable[[], None]]] = []
    clock = FakeClock()
    hub = TickHub(clock=clock, schedule=lambda delay, fn: scheduled.append((delay, fn)))

    hub.publish_tick(TASK, stage="classify", activity="first")
    hub.publish_tick(TASK, stage="screen", activity="first")
    # The first message arms one sweep, open call or not: memory is forgotten
    # even when a run dies without ending.
    assert [delay for delay, _fn in scheduled] == [HEARTBEAT_SECONDS]
    clock.now = 0.1
    for i in range(5):
        hub.publish_tick(TASK, stage="classify", activity=f"next {i}")
        hub.publish_delta(TASK, index=0, text=f"text {i} ")
    hub.call_opened(TASK, "classify")
    hub.call_opened(TASK, "screen")
    assert len(scheduled) == 1  # the sweep is armed already

    # The timer's sweep re-arms while a task is remembered.
    clock.now = 1.0
    scheduled[0][1]()
    assert len(scheduled) == 2 and scheduled[1][0] == HEARTBEAT_SECONDS
    hub.call_closed(TASK, "classify")
    hub.call_closed(TASK, "screen")
    hub.clear_draft(TASK)
    clock.now = 1.0 + MEMORY_TTL_SECONDS
    scheduled[1][1]()
    # Everything went stale and was forgotten: no further sweep.
    assert TASK not in hub._tasks
    assert len(scheduled) == 2


# --- Evidence shown live ---------------------------------------------------------------


def test_sources_grow_as_a_set_in_first_seen_order_and_each_message_carries_all() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()

    def sources() -> list[list[str]]:
        sent = [m for m in stream.read() if isinstance(m, SectionSources)]
        assert all(m.index == 1 for m in sent)
        return [[sid for sid, _t in m.sources] for m in sent]

    hub.publish_sources(TASK, index=1, sources=[("a", "Smith 2023"), ("b", "DfE 2022")])
    assert sources() == [["a", "b"]]
    hub.publish_sources(TASK, index=1, sources=[("b", "DfE 2022"), ("c", "Nesta 2021")])
    assert sources() == [["a", "b", "c"]]
    # A read that adds nothing new sends nothing.
    hub.publish_sources(TASK, index=1, sources=[("a", "Smith 2023")])
    assert stream.read() == []

    # The next section starts its own set.
    hub.publish_sources(TASK, index=2, sources=[("c", "Nesta 2021")])
    [fresh] = [m for m in stream.read() if isinstance(m, SectionSources)]
    assert fresh.index == 2 and fresh.sources == (("c", "Nesta 2021"),)


def test_a_claim_sends_the_held_append_first_and_is_remembered() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_delta(TASK, index=0, text="Cost is the barrier.")
    hub.publish_claim(TASK, index=0, start=0, end=20, sources=[("a", "Smith 2023")])
    sent = stream.read()
    assert isinstance(sent[0], SectionDelta) and sent[0].text == "Cost is the barrier."
    assert isinstance(sent[1], SectionClaim)
    assert (sent[1].index, sent[1].start, sent[1].end) == (0, 0, 20)
    assert sent[1].sources == (("a", "Smith 2023"),)
    draft = hub._tasks[TASK].draft
    assert draft is not None and [c.start for c in draft.claims] == [0]


def test_snapshot_sends_the_draft_then_the_sources_then_each_claim() -> None:
    hub, _clock, store = _hub()
    hub.publish_sources(TASK, index=2, sources=[("a", "Smith 2023")])

    # Sources before any text: an empty replace, then the set.
    early = store.snapshot()
    assert [type(m) for m in early] == [SectionDelta, SectionSources]
    assert isinstance(early[0], SectionDelta) and early[0].text == ""

    hub.publish_delta(TASK, index=2, text="First. Second.")
    hub.publish_sources(TASK, index=2, sources=[("b", "DfE 2022")])
    hub.publish_claim(TASK, index=2, start=0, end=6, sources=[("a", "Smith 2023")])
    hub.publish_claim(TASK, index=2, start=7, end=14, sources=[("b", "DfE 2022")])

    draft, sources, first, second = store.snapshot()
    assert isinstance(draft, SectionDelta) and draft.mode == "replace"
    assert draft.text == "First. Second."
    assert isinstance(sources, SectionSources)
    assert [sid for sid, _t in sources.sources] == ["a", "b"]
    assert isinstance(first, SectionClaim) and (first.start, first.end) == (0, 6)
    assert isinstance(second, SectionClaim) and (second.start, second.end) == (7, 14)


def test_a_replace_keeps_the_sources_and_drops_the_claims() -> None:
    hub, _clock, _store = _hub()
    hub.publish_sources(TASK, index=0, sources=[("a", "Smith 2023")])
    hub.publish_delta(TASK, index=0, text="Old text.")
    hub.publish_claim(TASK, index=0, start=0, end=3, sources=[("a", "Smith 2023")])
    # The streamed turn fell back: its draft is reset.
    hub.publish_delta(TASK, index=0, text="", mode="replace")
    draft = hub._tasks[TASK].draft
    assert draft is not None
    assert draft.sources == (("a", "Smith 2023"),)
    assert draft.claims == []


def test_clear_draft_end_stage_end_run_and_the_sweep_forget_sources_and_claims() -> None:
    hub, clock, store = _hub()

    def fill() -> None:
        hub.publish_sources(TASK, index=0, sources=[("a", "Smith 2023")])
        hub.publish_delta(TASK, index=0, text="Text.")
        hub.publish_claim(TASK, index=0, start=0, end=4, sources=[("a", "Smith 2023")])

    fill()
    assert len(store.snapshot()) == 3
    hub.clear_draft(TASK)
    assert store.snapshot() == []

    fill()
    hub.end_stage(TASK, "synthesise")
    assert store.snapshot() == []

    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    fill()
    hub.end_run(TASK, run)
    assert store.snapshot() == []

    hub.begin_run(TASK, uuid.uuid4())
    fill()
    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    assert store.snapshot() == []
    assert TASK not in hub._tasks


def test_context_helpers_publish_sources_and_claims_for_the_bound_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub()
    monkeypatch.setattr(liveness, "tick_hub", hub)
    stream = store.stream()
    liveness.publish_section_sources(0, [("a", "A 2020")])
    liveness.publish_section_claim(0, 0, 1, [("a", "A 2020")])
    assert stream.read() == []
    with liveness.task_liveness(TASK, stage="synthesise"):
        liveness.publish_section_sources(0, [("a", "A 2020")])
        liveness.publish_section_claim(0, 0, 1, [("a", "A 2020")])
    assert [type(m) for m in stream.read()] == [SectionDelta, SectionSources, SectionClaim]


# --- Case studies streamed card by card ------------------------------------------------


def test_cards_are_sent_and_remembered_in_order_and_a_snapshot_sends_them_after_the_draft() -> (
    None
):
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_card(TASK, index=1, title="Leeds", prose="Breakfast in every primary.")
    hub.publish_card(TASK, index=1, title="Bristol", prose="Walking buses.")
    sent = [m for m in stream.read() if isinstance(m, SectionCard)]
    assert [(m.index, m.title) for m in sent] == [(1, "Leeds"), (1, "Bristol")]

    # No text was streamed for the slot: an empty replace comes first, so
    # a reconnecting client drops the cards it held, then the cards in order.
    snapshot = store.snapshot()
    assert [type(m) for m in snapshot] == [SectionDelta, SectionCard, SectionCard]
    assert isinstance(snapshot[0], SectionDelta) and snapshot[0].text == ""
    assert [m.title for m in snapshot if isinstance(m, SectionCard)] == ["Leeds", "Bristol"]

    # A draft for the same slot comes first, then the cards.
    hub.publish_delta(TASK, index=1, text="Some text.")
    snapshot = store.snapshot()
    assert isinstance(snapshot[0], SectionDelta) and snapshot[0].mode == "replace"
    assert [type(m) for m in snapshot[1:]] == [SectionCard, SectionCard]


def test_a_card_for_another_section_starts_a_fresh_draft() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_delta(TASK, index=2, text="Section two's text.")
    [text] = stream.read()
    assert isinstance(text, SectionDelta) and (text.index, text.text) == (2, "Section two's text.")
    hub.publish_card(TASK, index=1, title="Leeds", prose="Breakfast.")
    delta, card = stream.read()
    assert isinstance(delta, SectionDelta) and (delta.index, delta.text) == (1, "")
    assert isinstance(card, SectionCard) and card.title == "Leeds"
    draft = hub._tasks[TASK].draft
    assert draft is not None and draft.index == 1 and draft.text == ""
    assert [card.title for card in draft.cards] == ["Leeds"]


def test_a_replace_and_the_forgetting_rules_drop_the_cards() -> None:
    hub, clock, store = _hub()

    def fill() -> None:
        hub.publish_card(TASK, index=1, title="Leeds", prose="Breakfast.")

    fill()
    # The streamed reply fell back: the slot is reset and the cards go.
    hub.publish_delta(TASK, index=1, text="", mode="replace")
    draft = hub._tasks[TASK].draft
    assert draft is not None and draft.cards == []

    fill()
    hub.clear_draft(TASK)
    assert store.snapshot() == []

    fill()
    hub.end_stage(TASK, "synthesise")
    assert store.snapshot() == []

    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    fill()
    hub.end_run(TASK, run)
    assert store.snapshot() == []

    hub.begin_run(TASK, uuid.uuid4())
    fill()
    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    assert store.snapshot() == []


def test_context_helper_publishes_a_card_for_the_bound_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub()
    monkeypatch.setattr(liveness, "tick_hub", hub)
    stream = store.stream()
    liveness.publish_section_card(1, "Leeds", "Breakfast.")
    assert stream.read() == []
    with liveness.task_liveness(TASK, stage="synthesise"):
        liveness.publish_section_card(1, "Leeds", "Breakfast.")
    [card] = [m for m in stream.read() if isinstance(m, SectionCard)]
    assert (card.index, card.title) == (1, "Leeds")


# --- Source notes as they are written ---------------------------------------------------


def test_source_notes_are_sent_in_order_and_a_snapshot_sends_them_after_the_draft() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_source_note(TASK, source_id="s1", title="Breakfast clubs", note="A trial.")
    hub.publish_source_note(TASK, source_id="s2", title="Walking buses", note="A survey.")
    sent = stream.read()
    assert [type(m) for m in sent] == [SourceNote, SourceNote]
    assert [(m.source_id, m.title, m.note) for m in sent if isinstance(m, SourceNote)] == [
        ("s1", "Breakfast clubs", "A trial."),
        ("s2", "Walking buses", "A survey."),
    ]

    # The notes do not belong to a section: a draft comes first, then the notes.
    hub.publish_delta(TASK, index=4, text="The report turns to")
    snapshot = store.snapshot()
    assert isinstance(snapshot[0], SectionDelta) and snapshot[0].mode == "replace"
    assert [m.source_id for m in snapshot[1:] if isinstance(m, SourceNote)] == ["s1", "s2"]

    # Finishing a section, or the writing stage, keeps them: they go with the run.
    hub.clear_draft(TASK)
    hub.end_stage(TASK, "synthesise")
    assert [type(m) for m in store.snapshot()] == [SourceNote, SourceNote]


def test_source_notes_are_forgotten_with_the_run_and_when_stale() -> None:
    hub, clock, store = _hub(run=False)

    def note() -> None:
        hub.publish_source_note(TASK, source_id="s1", title="T", note="N.")

    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    note()
    assert len(store.snapshot()) == 1
    hub.end_run(TASK, run)
    assert store.snapshot() == []

    hub.begin_run(TASK, uuid.uuid4())
    note()
    hub.begin_run(TASK, uuid.uuid4())
    assert store.snapshot() == []

    note()
    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    assert store.snapshot() == []
    memory = hub._tasks.get(TASK)
    assert memory is None or memory.source_notes == []


def test_context_helper_publishes_a_source_note_for_the_bound_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub()
    monkeypatch.setattr(liveness, "tick_hub", hub)
    stream = store.stream()
    liveness.publish_source_note("s1", "T", "N.")
    assert stream.read() == []
    with liveness.task_liveness(TASK, stage="synthesise"):
        liveness.publish_source_note("s1", "T", "N.")
    [message] = stream.read()
    assert isinstance(message, SourceNote) and message.source_id == "s1"


# --- Search queries and themes as they happen -------------------------------------------


def test_a_query_comes_back_in_place_and_a_snapshot_sends_each_in_its_latest_state() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()

    def queries() -> list[tuple[str, int | None]]:
        return [(m.backend, m.results) for m in stream.read() if isinstance(m, SearchQuery)]

    hub.publish_search_query(TASK, backend="openalex", query="q1", kind="topic", results=None)
    assert queries() == [("openalex", None)]
    hub.publish_search_query(TASK, backend="overton", query="q1", kind="topic", results=None)
    assert queries() == [("overton", None)]
    hub.publish_search_query(TASK, backend="openalex", query="q1", kind="topic", results=40)
    assert queries() == [("openalex", 40)]

    # One entry per (backend, query, kind), in the order first sent, then
    # the ticks; the queries go with the run, not the stage.
    hub.publish_tick(TASK, stage="acquire", activity="searching · 40 found")
    hub.end_stage(TASK, "acquire")
    hub.publish_tick(TASK, stage="screen", activity="screening")
    snapshot = store.snapshot()
    found = [m for m in snapshot if isinstance(m, SearchQuery)]
    assert [(m.backend, m.query, m.kind, m.results) for m in found] == [
        ("openalex", "q1", "topic", 40),
        ("overton", "q1", "topic", None),
    ]
    assert snapshot.index(found[-1]) < next(
        i for i, m in enumerate(snapshot) if isinstance(m, Tick)
    )


def test_themes_are_sent_once_found_and_a_snapshot_sends_the_latest() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_themes(TASK, themes=[("Attendance", "Who comes."), ("Costs", None)])
    [message] = stream.read()
    assert isinstance(message, ThemesFound)
    assert message.themes == (("Attendance", "Who comes."), ("Costs", None))
    hub.publish_themes(TASK, themes=[("Attendance", None)])
    hub.end_stage(TASK, "characterise")
    [themes] = [m for m in store.snapshot() if isinstance(m, ThemesFound)]
    assert themes.themes == (("Attendance", None),)


def test_each_clustering_stage_keeps_its_own_names() -> None:
    """The longlist's options and themes sit beside characterise's themes."""
    hub, _clock, store = _hub()
    stream = store.stream()
    hub.publish_themes(TASK, themes=[("Attendance", None)])
    hub.publish_themes(TASK, themes=[("Free breakfasts", "In school.")], stage="longlist")
    assert [(m.stage, m.themes) for m in stream.read() if isinstance(m, ThemesFound)] == [
        ("characterise", (("Attendance", None),)),
        ("longlist", (("Free breakfasts", "In school."),)),
    ]
    # The residual pass sends the whole list again: it replaces the first.
    hub.publish_themes(
        TASK, themes=[("Free breakfasts", None), ("Tutoring", None)], stage="longlist"
    )
    hub.publish_themes(TASK, themes=[("Food", None)], stage="theme")
    assert [(m.stage, m.themes) for m in store.snapshot() if isinstance(m, ThemesFound)] == [
        ("characterise", (("Attendance", None),)),
        ("longlist", (("Free breakfasts", None), ("Tutoring", None))),
        ("theme", (("Food", None),)),
    ]


def test_queries_and_themes_are_forgotten_with_the_run_and_when_stale() -> None:
    hub, clock, store = _hub(run=False)

    def publish() -> None:
        hub.publish_search_query(TASK, backend="openalex", query="q", kind="topic", results=1)
        hub.publish_themes(TASK, themes=[("A", None)])

    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    publish()
    assert len(store.snapshot()) == 2
    hub.end_run(TASK, run)
    assert store.snapshot() == []

    hub.begin_run(TASK, uuid.uuid4())
    publish()
    hub.begin_run(TASK, uuid.uuid4())
    assert store.snapshot() == []

    publish()
    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    assert store.snapshot() == []
    assert TASK not in hub._tasks


def test_a_walk_and_its_option_search_keep_their_own_lines_for_one_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tick names its walk, and two walks' ``acquire`` lines never coalesce."""
    hub, _clock, store = _hub()
    monkeypatch.setattr(liveness, "tick_hub", hub)
    walk, child = uuid.uuid4(), uuid.uuid4()
    stream = store.stream()
    with liveness.task_liveness(TASK, stage="acquire", run_id=walk):
        liveness.publish_progress(activity="the walk's search")
    with liveness.task_liveness(TASK, stage="acquire", run_id=child):
        liveness.publish_progress(activity="the option's search")
    sent = [m for m in stream.read() if isinstance(m, Tick)]
    assert [(m.activity, m.run_id) for m in sent] == [
        ("the walk's search", walk),
        ("the option's search", child),
    ]
    hub.end_stage(TASK, "acquire", child)
    assert list(hub._tasks[TASK].stages) == [("acquire", walk)]


def test_context_helpers_publish_queries_and_themes_for_the_bound_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub()
    monkeypatch.setattr(liveness, "tick_hub", hub)
    stream = store.stream()
    liveness.publish_search_query("openalex", "q", "topic", None)
    liveness.publish_themes([("A", None)])
    assert stream.read() == []
    with liveness.task_liveness(TASK, stage="acquire"):
        liveness.publish_search_query("openalex", "q", "topic", None)
        liveness.publish_themes([("A", None)])
        liveness.publish_themes([("B", None)], stage="theme")
    sent = stream.read()
    assert [type(m) for m in sent] == [SearchQuery, ThemesFound, ThemesFound]
    assert [m.stage for m in sent if isinstance(m, ThemesFound)] == ["characterise", "theme"]


# --- Text that cannot be sent as it is --------------------------------------------------


def test_a_lone_surrogate_reaches_a_stream_as_a_replaced_character() -> None:
    hub, _clock, store = _hub()
    hub.publish_delta(TASK, index=0, text="a\ud800b", mode="replace")
    hub.publish_tick(TASK, stage="synthesise", activity="Writing \udfff", section="C\ud800")
    sent = store.snapshot()
    [delta] = [m for m in sent if isinstance(m, SectionDelta)]
    [tick] = [m for m in sent if isinstance(m, Tick)]
    assert delta.text == "a?b"
    assert (tick.activity, tick.section) == ("Writing ?", "C?")
    draft = hub._tasks[TASK].draft
    assert draft is not None and draft.text == "a?b"


def test_a_search_query_is_normalised_bounded_and_keyed_on_the_clean_text() -> None:
    hub, _clock, store = _hub()
    stream = store.stream()
    sent: list[SearchQuery] = []
    hub.publish_search_query(
        TASK, backend="openalex", query="school‍ meals‮", kind="topic", results=None
    )
    sent += [m for m in stream.read() if isinstance(m, SearchQuery)]
    hub.publish_search_query(
        TASK, backend="openalex", query="school meals", kind="topic", results=4
    )
    sent += [m for m in stream.read() if isinstance(m, SearchQuery)]
    hub.publish_search_query(
        TASK, backend="openalex", query="x" * 400, kind="semantic", results=None
    )
    sent += [m for m in stream.read() if isinstance(m, SearchQuery)]
    assert [m.query for m in sent[:2]] == ["school meals", "school meals"]
    assert len(sent[2].query) == liveness.SEARCH_QUERY_MAX == 300
    # The query that came back replaced the one that went out.
    assert list(hub._tasks[TASK].search_queries) == [
        ("openalex", "school meals", "topic"),
        ("openalex", "x" * 300, "semantic"),
    ]


def test_normalise_query_keeps_its_activity_default() -> None:
    assert liveness.normalise_query("a‍b  c‮" + "y" * 200) == ("ab c" + "y" * 200)[:120]
    assert liveness.normalise_query(None) == ""


def test_a_run_that_died_without_ending_is_forgotten_after_the_ttl() -> None:
    hub, clock, _store = _hub(run=False)
    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    hub.publish_tick(TASK, stage="classify", activity="Classifying", run_id=run)
    hub.publish_delta(TASK, index=0, text="Draft", mode="replace")
    clock.now = MEMORY_TTL_SECONDS - 1
    hub.sweep()
    assert TASK in hub._tasks  # still fresh: kept
    clock.now = MEMORY_TTL_SECONDS + 1
    hub.sweep()
    assert TASK not in hub._tasks


def test_a_sweep_while_a_run_has_no_stage_keeps_the_run_until_the_ttl() -> None:
    hub, clock, _store = _hub(run=False)
    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    clock.now = 10.0
    hub.sweep()  # before the run's first tick
    hub.publish_tick(TASK, stage="acquire", activity="Searching")
    hub.end_stage(TASK, "acquire")
    clock.now = 20.0
    hub.sweep()  # between one stage's end and the next stage's first tick
    hub.publish_tick(TASK, stage="screen", activity="Screening")
    states, ended = hub.take_changes()
    assert [state.run_id for state in states] == [run]
    assert ("tick", "screen|") in states[0].rows
    assert run not in ended
    hub.end_stage(TASK, "screen")
    clock.now = 20.0 + MEMORY_TTL_SECONDS
    hub.sweep()
    assert TASK not in hub._tasks


def test_an_open_call_keeps_its_stage_fresh_and_heartbeating_past_the_ttl() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    hub.call_opened(TASK, "synthesise")
    hub.publish_tick(TASK, stage="synthesise", activity="Writing")
    stream.read()
    beats = []
    for at in (700.0, 710.0):
        clock.now = at
        hub.sweep()
        beats += [t for t in _ticks(stream.read()) if t.heartbeat]
    assert [t.activity for t in beats] == ["Writing", "Writing"]
    assert hub._tasks[TASK].stages[("synthesise", None)].last is not None


def test_an_empty_draft_after_the_fallback_still_sends_a_replace_before_the_cards() -> None:
    hub, _clock, store = _hub()
    hub.publish_delta(TASK, index=1, text="The old reply.")
    hub.publish_delta(TASK, index=1, text="", mode="replace")  # the fallback
    hub.publish_card(TASK, index=1, title="Leeds", prose="Breakfast.")
    snapshot = store.snapshot()
    assert [type(m) for m in snapshot] == [SectionDelta, SectionCard]
    first = snapshot[0]
    assert isinstance(first, SectionDelta) and (first.mode, first.text) == ("replace", "")


def test_a_count_never_goes_backwards_for_the_same_total() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    shown: list[tuple[str, int | None]] = []

    def publish(activity: str, done: int, total: int) -> None:
        hub.publish_tick(TASK, stage="characterise", activity=activity, done=done, total=total)
        shown.extend((t.activity, t.done) for t in _ticks(stream.read()))

    publish("5 of 10", 5, 10)
    clock.now = 0.1
    publish("7 of 10", 7, 10)
    clock.now = 0.2
    # A worker that read 6 publishes after the one that read 7.
    publish("6 of 10", 6, 10)
    clock.now = 2.0
    publish("4 of 10", 4, 10)
    clock.now = 3.0
    publish("2 of 20", 2, 20)
    assert shown == [
        ("5 of 10", 5),
        ("7 of 10", 7),
        ("6 of 10", 7),  # the text updates; the count keeps the larger
        ("4 of 10", 7),
        ("2 of 20", 2),  # a new total starts its own count
    ]


def test_a_late_tick_after_its_stage_ended_is_ignored_until_the_stage_starts_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, _clock, store = _hub(run=False)
    monkeypatch.setattr(liveness, "tick_hub", hub)
    run = uuid.uuid4()
    hub.begin_run(TASK, run)
    stream = store.stream()
    hub.publish_tick(TASK, stage="characterise", activity="9 of 10", run_id=run)
    assert [t.activity for t in _ticks(stream.read())] == ["9 of 10"]
    hub.end_stage(TASK, "characterise", run)
    hub.publish_tick(TASK, stage="characterise", activity="10 of 10", run_id=run)
    assert stream.read() == []
    assert ("characterise", run) not in hub._tasks[TASK].stages

    # The stage starting again (a rerun, the summaries pass) publishes again.
    with liveness.task_liveness(TASK, stage="characterise", run_id=run):
        liveness.publish_progress(activity="Again")
    assert [t.activity for t in _ticks(stream.read())] == ["Again"]

    # A new run starts with no ended stages.
    hub.end_stage(TASK, "characterise", run)
    hub.begin_run(TASK, uuid.uuid4())
    hub.publish_tick(TASK, stage="characterise", activity="Fresh", run_id=run)
    assert [t.activity for t in _ticks(stream.read())] == ["Fresh"]


def test_a_quick_second_tick_and_appended_text_are_in_the_stores_next_write() -> None:
    hub, clock, store = _hub()
    stream = store.stream()
    hub.publish_tick(TASK, stage="classify", activity="1 of 9 documents")
    hub.publish_delta(TASK, index=0, text="One ")
    assert stream.read()
    clock.now = 0.01
    hub.publish_tick(TASK, stage="classify", activity="2 of 9 documents")
    hub.publish_delta(TASK, index=0, text="two.")
    # No time passing: the next write already has both.
    sent = stream.read()
    assert [t.activity for t in sent if isinstance(t, Tick)] == ["2 of 9 documents"]
    assert [(m.text, m.mode) for m in sent if isinstance(m, SectionDelta)] == [("two.", "append")]
