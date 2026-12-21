"""The worker: it keeps a heartbeat, takes waiting runs from the queue and runs them.

The queue is the ``capability_run`` table itself: a run waits as ``queued``
until a worker claims it. A worker's lease on the runs it holds is its own
heartbeat row in ``worker``: while that row's ``heartbeat_at`` is younger than
the lease, nobody else touches its runs. Nothing writes a run's row between
its claim and its end.

Heartbeat, scan and claim are plain methods with an injected clock, so tests
call them by hand; in a real process :meth:`Worker.start` runs two thin
threads that call them on a timer: one only heartbeats, so a slow scan or
drain check never makes the heartbeat late.
"""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, wait
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import delete, insert, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from policy_atlas.core import advisory_locks, claims, db, metrics, token_day, tracing
from policy_atlas.core.schema import worker as worker_table
from policy_atlas.runtime import fencing, step_io, stops
from policy_atlas.runtime.task_protection import TaskProtection

log = structlog.get_logger()

#: The newest ``queue_payload`` layout this code reads (key ``v``).
QUEUE_PAYLOAD_VERSION = 1

#: Picks the next run and claims it, in one statement. A run that continues
#: after a check-in goes before new starts, then the oldest. A ``running`` run
#: is taken only when its worker's heartbeat is older than the lease (a
#: ``NOT EXISTS``, not a join: a join locked with the run would lock worker
#: rows and stall their heartbeats). Taking a ``running`` run counts one crash
#: resume, unless the run carries the deploy stop flag: a worker stopped by a
#: deploy gave it up. While the day's token guard is shut (``new_starts_ok``
#: false) only the first claim of a new start is held back; a run that goes on
#: (after a check-in, a deploy or a lost worker) is still taken.
#: ``FOR NO KEY UPDATE``: a child row being
#: written holds a key lock on the run that ``FOR UPDATE`` would wait for.
_CLAIM = text(
    f"""
    WITH picked AS (
        SELECT r.capability_run_id, r.status AS was, r.first_claimed_at IS NULL AS first_claim
        FROM capability_run r
        WHERE r.parent_capability_run_id IS NULL
          AND (
            r.status = 'queued'
            OR (
              CAST(:expired_ok AS boolean)
              AND r.status = 'running'
              AND NOT EXISTS (
                SELECT 1 FROM worker w
                WHERE w.worker_id = r.claimed_by AND {claims.LIVE_WORKER}
              )
            )
          )
          AND (
            CAST(:new_starts_ok AS boolean)
            OR r.status <> 'queued'
            OR r.first_claimed_at IS NOT NULL
            OR (r.queue_payload -> 'continuation') IS NOT NULL
          )
          AND coalesce((r.queue_payload ->> 'v')::int, 0) <= :queue_version
          AND coalesce((r.run_state ->> 'v')::int, 0) <= :state_version
        ORDER BY (r.queue_payload -> 'continuation') IS NULL, r.started_at, r.capability_run_id
        LIMIT 1
        FOR NO KEY UPDATE OF r SKIP LOCKED
    )
    UPDATE capability_run c
    SET claimed_by = :me,
        fence = c.fence + 1,
        first_claimed_at = coalesce(c.first_claimed_at, now()),
        status = 'running',
        crash_resumes = c.crash_resumes + CASE
            WHEN picked.was = 'running' AND c.stop_reason IS DISTINCT FROM 'deploy' THEN 1
            ELSE 0 END,
        stop_reason = CASE WHEN c.stop_reason = 'deploy' THEN NULL ELSE c.stop_reason END
    FROM picked
    WHERE c.capability_run_id = picked.capability_run_id
    RETURNING c.capability_run_id, c.task_id, c.capability, c.fence, picked.was,
              c.queue_payload, c.started_by, c.start_surface, c.stop_reason,
              CASE WHEN picked.first_claim
                   THEN extract(epoch FROM c.first_claimed_at - c.started_at) END AS queue_wait_s
    """
)

#: Whether a worker of a newer release runs walks, is not draining and is
#: alive (a heartbeat younger than :data:`NEWER_FRESH_S`): then this one drains.
_NEWER_RELEASE = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM worker
        WHERE runs_walks AND NOT draining AND release > :mine
          AND heartbeat_at > now() - make_interval(secs => :fresh)
    )
    """
)
#: How fresh a newer worker's heartbeat must be to start a drain (seconds).
NEWER_FRESH_S = 30.0
#: A draining worker that has seen no newer live release for this long (a
#: rollback) takes runs again (seconds).
UNDRAIN_AFTER_S = 60.0
#: On the stop signal, how long held runs get to reach their step end before
#: the process gives them up (seconds). The container is killed 120 s after
#: the signal; the rest is for the flush and the exit.
STOP_SIGNAL_STEP_END_S = 90.0
#: Task protection asked for while a worker holds runs (minutes), and how close
#: to its end it is asked for again (seconds): every 5 minutes.
PROTECT_MINUTES = 15
PROTECT_RENEW_BEFORE_S = 600.0


#: ``queue_payload`` key: the run was handed back by a deploy and goes on from
#: its last finished step when it is claimed again.
RESUME_KEY = "resume"


@dataclass(frozen=True)
class Claim:
    """A run a worker has just taken.

    Attributes:
        capability_run_id: The run.
        task_id: Its task.
        capability: Its capability.
        fence: The fencing number this claim wrote.
        lease_ran_out: Whether the run was ``running`` under a worker whose
            lease had run out (not ``queued``).
        queue_payload: What the start stored for the worker (may be empty).
        started_by: Who started it.
        start_surface: Where it was started.
        worker_id: The worker that took it.
        stop_reason: The run's stop flag as the claim left it: ``cancel``
            (the run was cancelled while its worker was gone) or ``None`` (a
            deploy stop is cleared by the claim).
        queue_wait_s: Seconds the run waited from its start to this claim, when
            this is its first claim; ``None`` for a later one.
    """

    capability_run_id: uuid.UUID
    task_id: uuid.UUID
    capability: str
    fence: int
    lease_ran_out: bool
    queue_payload: dict[str, Any]
    started_by: str | None
    start_surface: str | None
    worker_id: uuid.UUID
    stop_reason: str | None = None
    queue_wait_s: float | None = None

    @property
    def entry_point(self) -> str | None:
        """How this claim's work began: ``resume``, ``check_in``, else where the run was started.

        A run taken again after a lost worker or a deploy is a resume; a run
        queued again by a check-in answer is a check-in.
        """
        if self.lease_ran_out or self.queue_payload.get(RESUME_KEY):
            return "resume"
        if "continuation" in self.queue_payload:
            return "check_in"
        return self.start_surface

    @property
    def held(self) -> fencing.Fence:
        """The fence a write for this run checks."""
        return fencing.Fence(self.capability_run_id, self.worker_id, self.fence)


@dataclass(frozen=True)
class WorkerConfig:
    """The numbers a worker runs by (all from :class:`~policy_atlas.api.settings.Settings`).

    Attributes:
        cap: Runs this worker holds at once.
        ceiling: Runs the whole deployment holds at once.
        lease_s: How long runs stay a worker's after its last heartbeat.
        heartbeat_s: Time between heartbeats.
        scan_s: Time between looks for runs.
        streak_s: Unbroken heartbeats needed before taking a run whose
            worker's lease ran out.
        release: The image's release number.
        drain_s: How long a worker that sees a newer release keeps its runs
            before it stops them at their step end.
    """

    cap: int
    ceiling: int
    lease_s: float = 60.0
    heartbeat_s: float = 10.0
    scan_s: float = 15.0
    streak_s: float = 90.0
    release: int = 0
    drain_s: float = 300.0

    @classmethod
    def from_settings(cls, settings: Any) -> WorkerConfig:
        """Build from the process settings."""
        return cls(
            cap=settings.run_executor_max,
            ceiling=settings.run_ceiling,
            lease_s=settings.lease_seconds,
            heartbeat_s=settings.heartbeat_seconds,
            scan_s=settings.claim_scan_seconds,
            streak_s=settings.claim_streak_seconds,
            release=settings.release,
            drain_s=settings.drain_seconds,
        )


#: The workers this process runs, woken when a run is stored queued here.
_local_workers: set[Worker] = set()
_local_lock = threading.Lock()


def wake_local_workers() -> None:
    """Ask every worker of this process to look for runs now (call after the commit)."""
    with _local_lock:
        workers = list(_local_workers)
    for each in workers:
        each.wake()


class Worker:
    """One process's worker: heartbeat, claim, and the runs it executes.

    Args:
        engine: The database engine the walks use.
        config: The worker's numbers.
        execute: Runs one claimed run to its end, on a worker thread, with the
            run's fence set for that thread.
        kind: ``api`` (the worker loop inside the API process) or ``worker``.
        runs_walks: Whether this process runs the worker loop in the current
            mode (an API process in ``service`` mode registers with ``False``).
        clock: A monotonic clock, in seconds (tests pass their own).
        heartbeat_engine: Where the heartbeat connects; by default its own
            engine with no pool, so a heartbeat never waits for a pooled
            connection.
        worker_id: The worker's id; a new one by default.
        protection: The container's ECS task protection, or ``None`` (not on
            ECS, or a process that must not protect itself).
    """

    def __init__(
        self,
        engine: Engine,
        config: WorkerConfig,
        *,
        execute: Callable[[Worker, Claim], None],
        kind: str = "worker",
        runs_walks: bool = True,
        clock: Callable[[], float] = time.monotonic,
        heartbeat_engine: Engine | None = None,
        worker_id: uuid.UUID | None = None,
        protection: TaskProtection | None = None,
    ) -> None:
        self.engine = engine
        self.protection = protection
        self._protected_until: float | None = None
        self.config = config
        self.execute = execute
        self.kind = kind
        self.runs_walks = runs_walks
        self.clock = clock
        self.worker_id = worker_id or uuid.uuid4()
        self._heartbeat_engine = heartbeat_engine or db.create(engine.url, poolclass=NullPool)
        self._heartbeat_conn: Connection | None = None
        self._last_ok: float | None = None
        self._streak_since: float | None = None
        self._lock = threading.Lock()
        self._held = 0
        self._futures: set[Future[None]] = set()
        self._wake = threading.Event()
        # Claims end for good at the stop signal; a drain closes them until
        # a rollback leaves no newer release.
        self._closing = threading.Event()
        self._draining_since: float | None = None
        self._newer_seen: float | None = None
        self._flagged = False
        self._stopping = threading.Event()
        # The last heartbeat's result: while it failed, the scan thread sends nothing.
        self._beating = True
        self._thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None

    # --- heartbeat ---------------------------------------------------------

    @property
    def _max_gap(self) -> float:
        # A heartbeat may come half an interval late and still keep the streak.
        return self.config.heartbeat_s * 1.5

    def register(self) -> None:
        """Write this worker's row; its heartbeat starts now."""
        with self.engine.begin() as conn:
            # A process that restarts with the same id takes its row back.
            conn.execute(
                pg_insert(worker_table)
                .values(
                    worker_id=self.worker_id,
                    kind=self.kind,
                    runs_walks=self.runs_walks,
                    release=self.config.release,
                )
                .on_conflict_do_update(
                    index_elements=["worker_id"],
                    set_={
                        "kind": self.kind,
                        "runs_walks": self.runs_walks,
                        "release": self.config.release,
                        "heartbeat_at": text("now()"),
                    },
                )
            )
        self._note_heartbeat(self.clock())
        tracing.set_model_call_gate(self, self.model_calls_allowed)
        if self.runs_walks:
            with _local_lock:
                _local_workers.add(self)
        log.info(
            "worker.registered",
            worker_id=str(self.worker_id),
            kind=self.kind,
            runs_walks=self.runs_walks,
            release=self.config.release,
        )

    def heartbeat(self) -> bool:
        """Write ``heartbeat_at = now()`` (the database's clock) on the worker's own connection.

        After a failure the next heartbeat opens a fresh connection.

        Returns:
            Whether the heartbeat was written.
        """
        try:
            if self._heartbeat_conn is None:
                self._heartbeat_conn = self._heartbeat_engine.connect().execution_options(
                    isolation_level="AUTOCOMMIT"
                )
            written = self._heartbeat_conn.execute(
                update(worker_table)
                .where(worker_table.c.worker_id == self.worker_id)
                .values(heartbeat_at=text("now()"))
            ).rowcount
            if not written:
                # The row was removed (a stop by mistake, an operator): write it again.
                self._heartbeat_conn.execute(
                    insert(worker_table).values(
                        worker_id=self.worker_id,
                        kind=self.kind,
                        runs_walks=self.runs_walks,
                        release=self.config.release,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - a failed heartbeat is counted, not raised
            log.warning(
                "worker.heartbeat_failed",
                worker_id=str(self.worker_id),
                error=type(exc).__name__,
            )
            self._drop_heartbeat_connection()
            return False
        self._note_heartbeat(self.clock())
        return True

    def _note_heartbeat(self, at: float) -> None:
        if self._last_ok is None or at - self._last_ok > self._max_gap:
            self._streak_since = at
        self._last_ok = at

    def _drop_heartbeat_connection(self) -> None:
        conn, self._heartbeat_conn = self._heartbeat_conn, None
        if conn is not None:
            try:
                conn.invalidate()
                conn.close()
            except Exception:  # noqa: BLE001 - the connection is gone either way
                pass

    def may_claim_expired(self) -> bool:
        """Whether this worker may take a run whose worker's lease ran out.

        Only when its own heartbeats have completed without a gap for the
        last ``streak_s`` seconds, by its own clock: after a database outage
        every worker renews before any may take another's run.
        """
        if self._last_ok is None or self._streak_since is None:
            return False
        at = self.clock()
        unbroken = at - self._last_ok <= self._max_gap
        return unbroken and at - self._streak_since >= self.config.streak_s

    def _refuse_own_walks(self) -> bool:
        """The model-call gate left after a stop that gave runs up: refuse this worker's walks.

        Raises:
            FenceLost: The calling thread works for a run this worker held.
        """
        held = fencing.current()
        if held is not None and held.worker_id == self.worker_id:
            raise fencing.FenceLost(str(held.root_id))
        return True

    def model_calls_allowed(self) -> bool:
        """Whether new model calls may start: no heartbeat missing for longer than the lease."""
        return self._last_ok is None or self.clock() - self._last_ok <= self.config.lease_s

    # --- claim and scan ----------------------------------------------------

    @property
    def held(self) -> int:
        """Runs this worker holds now."""
        with self._lock:
            return self._held

    def claim(self) -> Claim | None:
        """Take the next run, if this worker, the ceiling and the deploy state allow one.

        One transaction: the fixed claim lock, the deploy switch, the
        deployment ceiling, then the one claim statement (which leaves new
        starts waiting while the day's token guard is shut).
        A claim of a run whose lease ran out is judged again just before its
        commit, and rolled back if this worker's own heartbeat streak broke
        while the statement ran.

        Returns:
            The claim, or ``None`` when nothing may be taken.
        """
        if self.held >= self.config.cap:
            return None
        with self.engine.connect() as conn:
            transaction = conn.begin()
            try:
                advisory_locks.take(conn, advisory_locks.CLAIM)
                if claims.claims_held(conn):
                    transaction.rollback()
                    return None
                live = claims.live_runs(conn, lease_s=self.config.lease_s)
                if live >= self.config.ceiling:
                    transaction.rollback()
                    log.info("worker.ceiling_reached", live=int(live), ceiling=self.config.ceiling)
                    return None
                row = conn.execute(
                    _CLAIM,
                    {
                        "me": self.worker_id,
                        "expired_ok": self.may_claim_expired(),
                        "new_starts_ok": token_day.guard_open(conn),
                        "lease": self.config.lease_s,
                        "queue_version": QUEUE_PAYLOAD_VERSION,
                        "state_version": step_io.RUN_STATE_VERSION,
                    },
                ).mappings().one_or_none()
                if row is None:
                    transaction.rollback()
                    return None
                lease_ran_out = row["was"] == "running"
                if lease_ran_out and not self.may_claim_expired():
                    transaction.rollback()
                    log.info(
                        "worker.claim_withdrawn", capability_run_id=str(row["capability_run_id"])
                    )
                    return None
                transaction.commit()
            except BaseException:
                if transaction.is_active:
                    transaction.rollback()
                raise
        claim = Claim(
            capability_run_id=row["capability_run_id"],
            task_id=row["task_id"],
            capability=row["capability"],
            fence=int(row["fence"]),
            lease_ran_out=lease_ran_out,
            queue_payload=dict(row["queue_payload"] or {}),
            started_by=row["started_by"],
            start_surface=row["start_surface"],
            worker_id=self.worker_id,
            stop_reason=row["stop_reason"],
            queue_wait_s=None if row["queue_wait_s"] is None else float(row["queue_wait_s"]),
        )
        if claim.queue_wait_s is not None:
            metrics.timing("QueueWaitSeconds", claim.queue_wait_s)
        log.info(
            "run.claimed",
            capability_run_id=str(claim.capability_run_id),
            task_id=str(claim.task_id),
            capability=claim.capability,
            start_surface=claim.start_surface,
            entry_point=claim.entry_point,
            user_id=claim.started_by,
            worker_id=str(self.worker_id),
            fence=claim.fence,
            lease_ran_out=lease_ran_out,
        )
        return claim

    def scan(self) -> list[Claim]:
        """Claim runs until none is left or this worker is full, and start each one.

        A worker that does not run walks (an API process in ``service`` mode)
        claims nothing.

        Returns:
            The runs claimed by this scan.
        """
        claimed: list[Claim] = []
        while self.runs_walks and not self._stopping.is_set() and self.claims_open:
            claim = self.claim()
            if claim is None:
                break
            claimed.append(claim)
            with self._lock:
                self._held += 1
                future = self._start(claim)
                self._futures.add(future)
            future.add_done_callback(self._forget)
        return claimed

    @property
    def claims_open(self) -> bool:
        """Whether this worker takes new runs: not draining and not stopping."""
        return self._draining_since is None and not self._closing.is_set()

    # --- drain and stop ----------------------------------------------------

    def check_drain(self) -> None:
        """Start or end a drain by what the other workers' rows say.

        A worker that sees a live worker of a newer release takes no new run
        and marks its row ``draining``. Its runs go on; once it has drained
        for ``drain_s`` seconds it sets the ``deploy`` stop flag on the runs
        it still holds, and each stops at its step end and goes back to the
        queue. If no newer release has been seen for
        :data:`UNDRAIN_AFTER_S` seconds (a rollback), it takes runs again.
        """
        if not self.runs_walks or self._closing.is_set():
            return
        with self.engine.connect() as conn:
            newer = bool(
                conn.execute(
                    _NEWER_RELEASE, {"mine": self.config.release, "fresh": NEWER_FRESH_S}
                ).scalar_one()
            )
        now = self.clock()
        if newer:
            self._newer_seen = now
            if self._draining_since is None:
                self._draining_since = now
                self._mark_draining(True)
                log.info("worker.draining", worker_id=str(self.worker_id), held=self.held)
        elif (
            self._draining_since is not None
            and self._newer_seen is not None
            and now - self._newer_seen >= UNDRAIN_AFTER_S
        ):
            self._draining_since = None
            self._flagged = False
            self._mark_draining(False)
            log.info("worker.drain_ended", worker_id=str(self.worker_id))
            self.wake()
        if (
            self._draining_since is not None
            and not self._flagged
            and now - self._draining_since >= self.config.drain_s
            and self.held
        ):
            self.flag_held_runs()
            self._flagged = True

    @property
    def drain_ends_at(self) -> float | None:
        """When this worker's drain time runs out (its own clock), or ``None``."""
        if self._draining_since is None:
            return None
        return self._draining_since + self.config.drain_s

    def keep_protection(self) -> None:
        """Keep ECS task protection on while this worker holds runs, and off when it holds none.

        Protection is asked for :data:`PROTECT_MINUTES` minutes and asked for
        again when less than :data:`PROTECT_RENEW_BEFORE_S` seconds are left.
        A draining worker is never protected past the end of its drain, so ECS
        may stop it then. A failed call is logged by the protection and tried
        again at the next look.
        """
        if self.protection is None:
            return
        now = self.clock()
        until = now + PROTECT_MINUTES * 60
        if self.drain_ends_at is not None:
            until = min(until, self.drain_ends_at)
        minutes = math.ceil((until - now) / 60)
        if self.held and minutes >= 1:
            wanted = now + minutes * 60
            protected = self._protected_until
            due = protected is None or (
                protected - now <= PROTECT_RENEW_BEFORE_S and wanted > protected + 60
            )
            if due and self.protection.protect(minutes):
                self._protected_until = wanted
            return
        if self._protected_until is not None and self.protection.release():
            self._protected_until = None

    def _mark_draining(self, draining: bool) -> None:
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    update(worker_table)
                    .where(worker_table.c.worker_id == self.worker_id)
                    .values(draining=draining)
                )
        except Exception:  # noqa: BLE001 - the row is written again at the next look
            log.warning("worker.draining_not_written", worker_id=str(self.worker_id))

    def flag_held_runs(self) -> int:
        """Set the ``deploy`` stop flag on the runs this worker holds.

        Each run stops at the end of the step it is in (a join at once) and
        goes back to the queue (``release_for_deploy`` in the run queue).

        Returns:
            How many runs got the flag.
        """
        with self.engine.begin() as conn:
            flagged = stops.flag_held_runs(conn, worker_id=self.worker_id)
        log.info("worker.runs_flagged", worker_id=str(self.worker_id), runs=flagged)
        return flagged

    def close_claims(self) -> None:
        """Take no new run, and set the ``deploy`` stop flag on the runs held now.

        The first thing the stop signal does, before the process waits for
        anything else. Each held run stops at the end of its step and goes back
        to the queue. Calling it again changes nothing more.
        """
        self._closing.set()
        if not self.runs_walks:
            return
        try:
            self.flag_held_runs()
        except Exception:  # noqa: BLE001 - the runs are then taken over after the stop
            log.exception("worker.flag_failed", worker_id=str(self.worker_id))

    def shutdown(self, *, step_end_s: float = STOP_SIGNAL_STEP_END_S) -> int:
        """Stop on the stop signal: no new run, held runs stopped at a step end, then stop.

        The heartbeat goes on while the runs reach their step end, so no other
        worker takes them early. A run that has not reached its step end in
        ``step_end_s`` seconds is given up with the process: the worker's row
        is deleted, so another worker takes the run at once and goes on from
        its last finished step (or marks it interrupted, with resume off).

        Args:
            step_end_s: The longest wait for the step ends.

        Returns:
            How many runs were still held when the wait ended.
        """
        self.close_claims()
        if self.runs_walks and self.held:
            with self._lock:
                pending = set(self._futures)
            wait(pending, timeout=step_end_s)
        left = self.held
        if left:
            log.warning("worker.stopped_with_runs", worker_id=str(self.worker_id), runs=left)
        self.stop(remove=True, wait_for_runs=False)
        return left

    def _start(self, claim: Claim) -> Future[None]:
        """Run a claimed run on a thread of its own; the future ends when it returns.

        A thread for each run, not a thread pool: a ``ThreadPoolExecutor`` can
        count an idle thread twice and leave a submitted run with no thread
        until another run ends. The cap is kept by :meth:`claim`, not here.
        """
        future: Future[None] = Future()
        future.set_running_or_notify_cancel()

        def body() -> None:
            try:
                self._run(claim)
            except BaseException as exc:  # the future carries it, as a thread pool does
                future.set_exception(exc)
            else:
                future.set_result(None)

        threading.Thread(target=body, name="policy-atlas-walk").start()
        return future

    def _forget(self, future: Future[None]) -> None:
        with self._lock:
            self._futures.discard(future)

    def _run(self, claim: Claim) -> None:
        try:
            with fencing.holding(claim.held):
                self.execute(self, claim)
        except fencing.FenceLost:
            # Another worker holds the run: stop here and write nothing more.
            log.warning(
                "run.stopped_fence_lost",
                capability_run_id=str(claim.capability_run_id),
                task_id=str(claim.task_id),
            )
        except Exception:
            log.exception("run.execute_failed", capability_run_id=str(claim.capability_run_id))
        finally:
            with self._lock:
                self._held -= 1
            # A place came free: look again for waiting runs.
            self.wake()

    def wait_idle(self, timeout: float | None = None) -> None:
        """Wait until every run this worker started has returned."""
        while True:
            with self._lock:
                pending = set(self._futures)
            if not pending:
                return
            wait(pending, timeout=timeout)

    # --- the thread that drives it ---------------------------------------

    def wake(self) -> None:
        """Look for runs now instead of at the next scan."""
        self._wake.set()

    def start(self) -> None:
        """Start the heartbeat thread and the thread that checks the drain and scans on a timer."""
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, name="policy-atlas-heartbeat", daemon=True
        )
        self._heartbeat_thread.start()
        self._thread = threading.Thread(
            target=self._loop, name="policy-atlas-worker", daemon=True
        )
        self._thread.start()

    def _heartbeat_loop(self) -> None:
        while not self._stopping.is_set():
            self._beating = self.heartbeat()
            self._stopping.wait(self.config.heartbeat_s)

    def _loop(self) -> None:
        next_look = next_scan = self.clock()
        while not self._stopping.is_set():
            now = self.clock()
            # A wake that comes while the heartbeat fails is dropped: the next scan looks.
            woken = self._wake.is_set()
            if woken:
                self._wake.clear()
            # After an outage the heartbeat is the first statement sent: nothing
            # here runs until the heartbeat thread has written one again.
            beating = self._beating
            if now >= next_look:
                next_look = now + self.config.heartbeat_s
                if beating:
                    try:
                        self.check_drain()
                    except Exception:  # noqa: BLE001 - the next look tries again
                        log.warning("worker.drain_check_failed", worker_id=str(self.worker_id))
                self.keep_protection()
            if beating and self.runs_walks and (woken or now >= next_scan):
                try:
                    self.scan()
                except Exception:  # noqa: BLE001 - the next scan tries again
                    log.exception("worker.scan_failed", worker_id=str(self.worker_id))
                self.keep_protection()
            if woken or now >= next_scan:
                next_scan = now + self.config.scan_s
            self._wake.wait(timeout=max(0.0, min(next_look, next_scan) - self.clock()))

    def stop(self, *, remove: bool = True, wait_for_runs: bool = True) -> None:
        """Stop the threads; with ``remove``, wait for the runs and delete the worker's row.

        Args:
            remove: Delete the worker row (a clean stop). ``False`` leaves it
                to age out, as a dead process's row would.
            wait_for_runs: Wait for the runs this worker holds to return.
                Without the wait, a walk of this worker that is still going is
                refused any new model call.
        """
        self._stopping.set()
        self._wake.set()
        for thread in (self._thread, self._heartbeat_thread):
            if thread is not None:
                thread.join()
        if wait_for_runs:
            with self._lock:
                pending = set(self._futures)
            wait(pending)
        with _local_lock:
            _local_workers.discard(self)
        # A run given up here may be another worker's now: a walk of this
        # worker still going starts no new model call (the new holder repeats its step).
        # shortcut: this gate stays for the life of the process (which is about to
        # exit); remove it when the given-up walks return if a process ever outlives a stop.
        tracing.set_model_call_gate(self, None if wait_for_runs else self._refuse_own_walks)
        if self.protection is not None and self._protected_until is not None:
            self.protection.release()
            self._protected_until = None
        self._drop_heartbeat_connection()
        if remove:
            try:
                with self.engine.begin() as conn:
                    conn.execute(
                        delete(worker_table).where(worker_table.c.worker_id == self.worker_id)
                    )
            except Exception:  # noqa: BLE001 - the row ages out on its own
                log.warning("worker.row_not_removed", worker_id=str(self.worker_id))
        self._heartbeat_engine.dispose()
        log.info("worker.stopped", worker_id=str(self.worker_id), removed=remove)
