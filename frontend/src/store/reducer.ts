import type { SseFrame } from "../api/sseFrame";
import { isEnded, runInProgress } from "../ui/brand/taskStatus";
import {
  GLOBAL_LIVENESS_KEY,
  type LiveSearchQuery,
  type LiveSection,
  type LiveSource,
  type LiveSourceNote,
  type ResolvedDecision,
  type RunStreamState,
  type StageEntry,
  type StageLiveness,
} from "./types";

/**
 * Pure reducer over the SSE frame stream — no framework, no side effects.
 *
 * Replay-idempotent: every frame except `tick` carries a `sequence`. A
 * frame with `sequence < state.lastSequence` is a stale re-delivery and is
 * dropped unchanged. One durable event can emit more than one frame
 * *type* at the same sequence (e.g. `checkin.resolved` + `plan.updated`
 * from one steering decision) — those must each apply once, so a frame
 * with `sequence === state.lastSequence` is dropped only if its `type` is
 * already recorded in `appliedTypesAtLastSequence` for that sequence.
 * That set resets whenever the sequence actually advances. Together this
 * makes folding the same frame stream twice, or resuming the fold from
 * any mid-stream cursor (however the redelivery is sliced), produce the
 * same final state. The ten ephemeral frame types are the deliberate
 * exception: they carry no `sequence` at all and never advance
 * `lastSequence`. `tick` updates only the transient `liveness` slice;
 * `artefact.section_delta` and `artefact.section_revising` update only a
 * section's `draft` and `revising`;
 * `artefact.section_sources` and `artefact.section_claim` update only its
 * `sources` and `claims` (evidence shown live);
 * `artefact.section_card` appends to its `cards`;
 * `artefact.source_note` adds to the run's `liveSourceNotes`, one per source;
 * `search.query` adds or updates a row of `liveSearchQueries` and
 * `characterise.themes` sets `liveThemes`, `liveOptions` or
 * `liveOptionThemes` by its `stage`; `toc.sketch` sets or
 * removes `liveSketch`. A replay carries none of them, so folding a replay rebuilds
 * `prose` and `citations` alone.
 */
/** A stage frame names its walk; one from a different walk
 *  than the tracked run (a longlist walk's option search) is not this
 *  timeline's. A frame without a run id (older events) still applies. Ticks
 *  name their walk too. */
export function isOtherRunsStage(state: RunStreamState, runId: string | null): boolean {
  return runId !== null && state.run !== null && runId !== state.run.id;
}

export function reduceRunStreamFrame(state: RunStreamState, frame: SseFrame): RunStreamState {
  if (frame.type === "tick") {
    // A tick names its walk: a longlist walk's option searches run
    // `acquire` too, and their lines are not the tracked walk's.
    if (isOtherRunsStage(state, frame.capability_run_id ?? null)) return state;
    const key = frame.stage ?? GLOBAL_LIVENESS_KEY;
    const entry: StageLiveness = {
      activity: frame.activity,
      heartbeat: frame.heartbeat,
      occurredAt: frame.occurred_at,
    };
    // Null on the wire means "no such value for this tick"; leave it out.
    if (frame.done !== null) entry.done = frame.done;
    if (frame.total !== null) entry.total = frame.total;
    if (frame.unit !== null) entry.unit = frame.unit;
    if (frame.section !== null) entry.section = frame.section;
    return { ...state, liveness: { ...state.liveness, [key]: entry } };
  }

  if (frame.type === "artefact.section_delta") {
    const { attempt, start } = frame;
    if (attempt !== null && start !== null) return foldPositionedDelta(state, frame.index, attempt, start, frame.text);
    const section = state.liveSections[frame.index];
    if (section === undefined) {
      // No skeleton yet: hold the text until the skeleton arrives.
      const held = state.pendingDrafts[frame.index] ?? "";
      return {
        ...state,
        pendingDrafts: {
          ...state.pendingDrafts,
          [frame.index]: frame.mode === "append" ? held + frame.text : frame.text,
        },
      };
    }
    // A completed section's prose is the record; a late delta never
    // reopens it.
    if (section.state === "filled") return state;
    const draft = frame.mode === "append" ? (section.draft ?? "") + frame.text : frame.text;
    const next: LiveSection = { ...section, draft };
    // A replaced draft is new text: citations bound to the old one, and
    // cards from the old reply, go.
    if (frame.mode === "replace") {
      delete next.claims;
      delete next.cards;
    }
    return {
      ...state,
      liveSections: { ...state.liveSections, [frame.index]: next },
    };
  }

  if (frame.type === "artefact.section_sources") {
    const section = state.liveSections[frame.index];
    if (section === undefined || section.state === "filled") return state;
    return {
      ...state,
      liveSections: {
        ...state.liveSections,
        [frame.index]: { ...section, sources: liveSources(frame.sources) },
      },
    };
  }

  if (frame.type === "artefact.section_claim") {
    const section = state.liveSections[frame.index];
    if (section === undefined || section.state === "filled") return state;
    const claim = { start: frame.start, end: frame.end, sources: liveSources(frame.sources) };
    return {
      ...state,
      liveSections: {
        ...state.liveSections,
        [frame.index]: { ...section, claims: [...(section.claims ?? []), claim] },
      },
    };
  }

  if (frame.type === "artefact.section_card") {
    const section = state.liveSections[frame.index];
    if (section === undefined || section.state === "filled") return state;
    const card = { title: frame.title, prose: frame.prose };
    return {
      ...state,
      liveSections: {
        ...state.liveSections,
        [frame.index]: { ...section, cards: [...(section.cards ?? []), card] },
      },
    };
  }

  if (frame.type === "artefact.source_note") {
    // One note per source, in the order written: a reconnect's snapshot
    // sends the notes again, and a repeat replaces rather than doubles.
    const note: LiveSourceNote = { sourceId: frame.source_id, title: frame.title, note: frame.note };
    const notes = state.liveSourceNotes ?? [];
    const at = notes.findIndex((existing) => existing.sourceId === note.sourceId);
    const next = at === -1 ? [...notes, note] : notes.map((existing, i) => (i === at ? note : existing));
    return { ...state, liveSourceNotes: next };
  }

  if (frame.type === "search.query") {
    // One row per (backend, query, kind), in the order first sent: the frame
    // sent when the query comes back updates its row, and a reconnect's
    // snapshot repeats rows rather than doubling them.
    const row: LiveSearchQuery = { backend: frame.backend, query: frame.query, kind: frame.kind, results: frame.results };
    const rows = state.liveSearchQueries ?? [];
    const at = rows.findIndex(
      (existing) => existing.backend === row.backend && existing.query === row.query && existing.kind === row.kind,
    );
    const next = at === -1 ? [...rows, row] : rows.map((existing, i) => (i === at ? row : existing));
    return { ...state, liveSearchQueries: next };
  }

  if (frame.type === "characterise.themes") {
    // One frame, three stages: the Evidence search's themes, the
    // longlist's options and the longlist's themes, each in its own slot.
    const names = frame.themes.map((theme) => ({ label: theme.label, description: theme.description }));
    const slot = frame.stage === "longlist" ? "liveOptions" : frame.stage === "theme" ? "liveOptionThemes" : "liveThemes";
    return { ...state, [slot]: names };
  }

  if (frame.type === "toc.sketch") {
    // Sent whole each time: it replaces the sketch; an empty
    // one means the draft is being written again, so the sketch goes.
    if (frame.boxes.length === 0 && frame.links.length === 0) {
      const next = { ...state };
      delete next.liveSketch;
      return next;
    }
    return {
      ...state,
      liveSketch: {
        boxes: frame.boxes.map(({ key, layer, text }) => ({ key, layer, text })),
        links: frame.links.map(({ key, source, target }) => ({ key, source, target })),
      },
    };
  }

  // A Task Agent reply's text so far: the request that sent the turn
  // follows it (`useTaskAgentTurn`), so the run's state holds none of it.
  if (frame.type === "agent_turn.delta") return state;

  if (frame.type === "artefact.section_revising") {
    const section = state.liveSections[frame.index];
    if (section === undefined || section.state === "filled") return state;
    const revising = frame.spans.map(({ start, end }) => ({ start, end }));
    return {
      ...state,
      liveSections: { ...state.liveSections, [frame.index]: { ...section, revising } },
    };
  }

  if (frame.sequence < state.lastSequence) {
    return state; // a stale re-delivery — idempotent drop
  }
  if (frame.sequence === state.lastSequence && state.appliedTypesAtLastSequence.includes(frame.type)) {
    return state; // this exact frame type already applied at this sequence
  }

  const sequenceAdvanced = frame.sequence > state.lastSequence;
  const base: RunStreamState = {
    ...state,
    lastSequence: frame.sequence,
    appliedTypesAtLastSequence: sequenceAdvanced
      ? [frame.type]
      : [...state.appliedTypesAtLastSequence, frame.type],
  };

  switch (frame.type) {
    case "run.status": {
      // A `run.status(running)` for a different run than the one the store
      // currently tracks is a fresh walk — its timeline must not inherit
      // the previous (possibly interrupted) run's stage entries or liveness.
      const current = base.run;
      // A longlist walk's option searches are child walks on
      // the same task stream. A different run's frame while the tracked walk
      // is in progress (waiting to start again after a hand-back, running or
      // paused) can only be such a child (the admission
      // fences never open a second parentless walk beside a live one), so it
      // is recorded but never becomes the live run.
      // A child seen that way stays a child — its late
      // terminal frame, arriving after the walk itself has finished, must not
      // replace the walk as the tracked run.
      if (
        (current !== null &&
          current.id !== frame.capability_run_id &&
          runInProgress(current.status)) ||
        base.childRunIds.includes(frame.capability_run_id)
      ) {
        return {
          ...base,
          runs: { ...base.runs, [frame.capability_run_id]: frame.status },
          childRunIds: base.childRunIds.includes(frame.capability_run_id)
            ? base.childRunIds
            : [...base.childRunIds, frame.capability_run_id],
        };
      }
      // A new parentless run (children returned above), whether it starts
      // queued or running: its timeline starts empty.
      const isNewRun = frame.capability_run_id !== current?.id;
      const sameRun = current !== null && current.id === frame.capability_run_id;
      const isTerminal = isEnded(frame.status);
      // The timer counts working time: it stops at a pause, and the wait is
      // left out when the run carries on (or ends) after it.
      const pauseStart = sameRun ? current.pausedAt : undefined;
      const pausedAt = frame.status === "paused" ? (pauseStart ?? frame.occurred_at) : undefined;
      const waited =
        pauseStart !== undefined && pausedAt === undefined
          ? Math.max(0, Date.parse(frame.occurred_at) - Date.parse(pauseStart)) || 0
          : 0;
      const pausedMs = (sameRun ? (current.pausedMs ?? 0) : 0) + waited;
      const next: RunStreamState = {
        ...base,
        run: {
          id: frame.capability_run_id,
          status: frame.status,
          startedAt: sameRun ? current.startedAt : frame.occurred_at,
          ...(isTerminal
            ? { endedAt: frame.occurred_at }
            : sameRun && current.endedAt !== undefined
              ? { endedAt: current.endedAt }
              : {}),
          ...(pausedAt !== undefined ? { pausedAt } : {}),
          ...(pausedMs > 0 ? { pausedMs } : {}),
          ...(frame.status === "queued"
            ? { queuedAt: sameRun && current.status === "queued" && current.queuedAt !== undefined ? current.queuedAt : frame.occurred_at }
            : {}),
          // Where the run continued from stays in its trace through a pause and its end.
          ...(sameRun && current.resumes !== undefined ? { resumes: current.resumes } : {}),
        },
        runs: { ...base.runs, [frame.capability_run_id]: frame.status },
        stages: isNewRun ? [] : base.stages,
        liveness: isNewRun ? {} : base.liveness,
        liveSections: isNewRun ? {} : base.liveSections,
        pendingDrafts: isNewRun ? {} : base.pendingDrafts,
        pendingDraftAttempts: isNewRun ? {} : base.pendingDraftAttempts,
      };
      // A new run's notes, queries and themes start empty.
      if (isNewRun) {
        delete next.liveSourceNotes;
        delete next.liveSearchQueries;
        delete next.liveThemes;
        delete next.liveOptions;
        delete next.liveOptionThemes;
        delete next.liveSketch;
      }
      return next;
    }

    case "run.resumed": {
      // A run whose worker was lost goes on: it is running again.
      const runs = { ...base.runs, [frame.capability_run_id]: "running" as const };
      if (base.run?.id !== frame.capability_run_id) return { ...base, runs };
      const run = { ...base.run, status: "running" as const, resumes: [...(base.run.resumes ?? []), { stage: frame.stage ?? null, label: frame.label ?? null }] };
      delete run.endedAt;
      return { ...base, run, runs };
    }

    case "stage.restarted": {
      // The stage's cut attempt goes with everything it showed live; the
      // stage's next `stage.started` brings its fresh entry.
      if (isOtherRunsStage(base, frame.capability_run_id)) return base;
      const cut = base.stages.findLastIndex((entry) => entry.stage === frame.stage && entry.status === "started");
      const liveness = { ...base.liveness };
      delete liveness[frame.stage];
      const liveSections = Object.fromEntries(
        Object.entries(base.liveSections).map(([index, section]) => {
          if (section.state === "filled") return [index, section];
          const fresh: LiveSection = { ...section };
          delete fresh.draft;
          delete fresh.draftAttempt;
          delete fresh.revising;
          delete fresh.sources;
          delete fresh.claims;
          delete fresh.cards;
          return [index, fresh];
        }),
      );
      return {
        ...base,
        stages: cut === -1 ? base.stages : base.stages.filter((_, index) => index !== cut),
        liveness,
        liveSections,
        pendingDrafts: {},
        pendingDraftAttempts: {},
      };
    }

    case "stage.started":
      if (isOtherRunsStage(base, frame.capability_run_id)) return base;
      return {
        ...base,
        stages: [
          ...base.stages,
          {
            stage: frame.stage,
            label: frame.label,
            status: "started",
            blurb: frame.blurb,
            startedAt: frame.occurred_at,
          },
        ],
      };

    case "stage.completed":
      if (isOtherRunsStage(base, frame.capability_run_id)) return base;
      return {
        ...base,
        stages: replaceStartedStage(
          base.stages,
          frame.stage,
          {
            stage: frame.stage,
            label: frame.label,
            status: "completed",
            summary: frame.summary,
            seconds: frame.seconds,
            counts: frame.counts,
          },
          frame.occurred_at,
        ),
      };

    case "stage.failed":
      // The pinned stage-entry shape has no `reason` field —
      // the failure reason travels in `summary` instead, the one bucket
      // already typed to hold an arbitrary string value.
      if (isOtherRunsStage(base, frame.capability_run_id)) return base;
      return {
        ...base,
        stages: replaceStartedStage(
          base.stages,
          frame.stage,
          {
            stage: frame.stage,
            label: frame.label,
            status: frame.skipped ? "skipped" : "failed",
            summary: { reason: frame.reason },
          },
          frame.occurred_at,
        ),
      };

    case "artefact.skeleton":
      // Drafts that streamed in before the skeleton (held in
      // `pendingDrafts`) are folded into their sections here.
      return {
        ...base,
        liveSections: Object.fromEntries(
          frame.sections.map((section) => {
            const held = base.pendingDrafts[section.index];
            const heldAttempt = base.pendingDraftAttempts?.[section.index];
            const live: LiveSection = {
              index: section.index,
              title: section.title,
              focus: section.focus,
              role: section.role,
              state: "planned",
            };
            if (held !== undefined) live.draft = held;
            if (heldAttempt !== undefined) live.draftAttempt = heldAttempt;
            return [section.index, live];
          }),
        ),
        pendingDrafts: {},
        pendingDraftAttempts: {},
      };

    case "artefact.section_started": {
      const section = base.liveSections[frame.index];
      // Frames name skeleton display indices. Do not manufacture a section
      // if a malformed/out-of-order stream lacks its skeleton.
      if (section === undefined) return base;
      return {
        ...base,
        liveSections: {
          ...base.liveSections,
          [frame.index]: { ...section, state: "writing" },
        },
      };
    }

    case "artefact.section_completed": {
      const section = base.liveSections[frame.index];
      if (section === undefined) return base;
      // An empty prose completion closes an optional section (notably key
      // findings). Removing it is honest: the view must hide, never fake.
      if (frame.prose.length === 0) {
        const remainingSections = { ...base.liveSections };
        delete remainingSections[frame.index];
        return { ...base, liveSections: remainingSections };
      }
      const settled: LiveSection = { ...section };
      delete settled.draft;
      delete settled.revising;
      delete settled.sources;
      delete settled.claims;
      delete settled.cards;
      // The checked citations stay until the committed report replaces the
      // live view. A section with none carries none.
      delete settled.citations;
      delete settled.checkedClaims;
      if (frame.claims !== undefined && frame.claims.length > 0) {
        // The checker's verdict, per claim.
        settled.checkedClaims = frame.claims.map((claim) => ({
          claimId: claim.claim_id ?? null,
          start: claim.start,
          end: claim.end,
          tier: claim.tier ?? null,
          rationale: claim.rationale ?? null,
        }));
      }
      if (frame.citations !== undefined && frame.citations.length > 0) {
        settled.citations = frame.citations.map((citation) => ({
          start: citation.start,
          end: citation.end,
          n: citation.n,
          sourceId: citation.source_id,
          title: citation.title,
          // Absent on a frame recorded before the fields existed.
          citationId: citation.citation_id ?? null,
          claimId: citation.claim_id ?? null,
          chunkId: citation.chunk_id ?? null,
          quote: citation.quote ?? "",
        }));
      }
      return {
        ...base,
        liveSections: {
          ...base.liveSections,
          [frame.index]: {
            ...settled,
            title: frame.title,
            prose: frame.prose,
            state: "filled",
          },
        },
      };
    }

    case "checkin.pending":
      return { ...base, pendingCheckIn: frame.check_in };

    case "checkin.resolved": {
      const decision: ResolvedDecision = {
        checkInId: frame.check_in_id,
        response: frame.response,
        decidedBy: frame.decided_by,
        occurredAt: frame.occurred_at,
        sequence: frame.sequence,
      };
      const clearsPending = base.pendingCheckIn?.check_in_id === frame.check_in_id;
      return {
        ...base,
        pendingCheckIn: clearsPending ? null : base.pendingCheckIn,
        decisions: [...base.decisions, decision],
      };
    }

    case "plan.updated":
      return { ...base, plan: { version: frame.version, plan: frame.plan } };

    case "task.updated":
      // `null` on the wire means "not touched by this event" — preserve
      // whatever the store already had for a field this event didn't set.
      return {
        ...base,
        task: {
          name: frame.name ?? base.task.name,
          question: frame.question ?? base.task.question,
          status: frame.status ?? base.task.status,
        },
      };

    // The end of a request's job: the request that waits on it reads the
    // frame itself (`watchFrames`), and the read models it changes refresh.
    case "agent_turn.completed":
    case "agent_turn.failed":
    case "checkin.compiled":
    case "checkin.compile_failed":
    case "plan.patch_failed":
    case "toc.review_changed":
    case "option.designed":
    case "option.design_failed":
    case "toc.upload_read":
    case "toc.upload_failed":
    case "feedback.paper_resolved":
    case "feedback.paper_failed":
    case "shortlist.note_written":
    case "shortlist.note_failed":
      return base;

    default:
      return assertNever(frame);
  }
}

/**
 * Fold a section delta that says where its text sits: its draft's restart
 * counter and the offset its text starts at. A higher attempt starting at
 * 0 replaces the draft (a step cut and run again); a lower attempt is a cut
 * attempt's late text and is dropped; text that starts past the end of the
 * held draft leaves a gap and is dropped (the next snapshot fills it); text
 * already held is not added twice.
 */
function foldPositionedDelta(state: RunStreamState, index: number, attempt: number, start: number, text: string): RunStreamState {
  const section = state.liveSections[index];
  if (section?.state === "filled") return state;
  const draft = section === undefined ? state.pendingDrafts[index] : section.draft;
  const heldAttempt = section === undefined ? state.pendingDraftAttempts?.[index] : section.draftAttempt;
  const held = draft === undefined ? undefined : { attempt: heldAttempt ?? 0, draft };

  let next: string;
  let replaced = false;
  if (held === undefined || attempt > held.attempt) {
    if (start !== 0) return state;
    next = text;
    replaced = held !== undefined;
  } else if (attempt < held.attempt || start > held.draft.length || start + text.length <= held.draft.length) {
    return state;
  } else {
    next = held.draft + text.slice(held.draft.length - start);
  }

  if (section === undefined) {
    return {
      ...state,
      pendingDrafts: { ...state.pendingDrafts, [index]: next },
      pendingDraftAttempts: { ...state.pendingDraftAttempts, [index]: attempt },
    };
  }
  const live: LiveSection = { ...section, draft: next, draftAttempt: attempt };
  // A new attempt is new text: citations bound to the old one, and cards
  // from the old reply, go.
  if (replaced) {
    delete live.claims;
    delete live.cards;
  }
  return { ...state, liveSections: { ...state.liveSections, [index]: live } };
}

/** The wire's `{source_id, title}` pairs as the store keeps them. */
function liveSources(sources: readonly { source_id: string; title: string }[]): LiveSource[] {
  return sources.map(({ source_id, title }) => ({ sourceId: source_id, title }));
}

/**
 * Report whether live presentation sections must be labelled as an
 * incomplete draft after a terminal run outcome.
 *
 * Args:
 *   state: Current stream state.
 *
 * Returns:
 *   True only for failed, aborted, or interrupted runs retaining at least
 *   one streamed section. Sections deliberately remain available for view
 *   rendering beneath the terminal-honesty banner.
 */
export function hasTerminalPartialLiveArtefact(state: RunStreamState): boolean {
  return (
    state.run !== null &&
    ["failed", "aborted", "interrupted"].includes(state.run.status) &&
    Object.keys(state.liveSections).length > 0
  );
}

/** Find the most recent `started` entry for `stage` and replace it in
 *  place, keeping its `startedAt`; append instead if none is found
 *  (defensive — shouldn't happen given the server's start-before-terminal
 *  ordering), dating the start back by `seconds` when the frame has them. */
function replaceStartedStage(
  stages: StageEntry[],
  stage: StageEntry["stage"],
  replacement: Omit<StageEntry, "startedAt">,
  occurredAt: string,
): StageEntry[] {
  for (let index = stages.length - 1; index >= 0; index--) {
    if (stages[index].stage === stage && stages[index].status === "started") {
      const next = stages.slice();
      next[index] = { ...replacement, startedAt: stages[index].startedAt };
      return next;
    }
  }
  return [...stages, { ...replacement, startedAt: fallbackStartedAt(occurredAt, replacement.seconds) }];
}

function fallbackStartedAt(occurredAt: string, seconds: number | null | undefined): string {
  const ended = Date.parse(occurredAt);
  if (typeof seconds !== "number" || Number.isNaN(ended)) return occurredAt;
  return new Date(ended - seconds * 1000).toISOString();
}

function assertNever(value: never): never {
  throw new Error(`Unhandled SSE frame type: ${JSON.stringify(value)}`);
}
