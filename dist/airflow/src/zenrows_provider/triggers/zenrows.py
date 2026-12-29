"""One trigger for both job products.

It only reads. Airflow documents that a trigger instance may run more than once
for one deferral, after a network partition or an HA re-launch, so anything with
a side effect stays in ``execute()``. Submitting a Zenrows job twice is billed
twice, which makes that a cost question rather than a style one.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import suppress
from typing import Any

from airflow.triggers.base import BaseTrigger, TriggerEvent

from zenrows_provider.exceptions import ZenrowsError, ZenrowsWaitTimeout, is_fatal
from zenrows_provider.hooks.zenrows import ZenrowsHook
from zenrows_provider.jobs import kind_for

__all__ = ["ZenrowsJobTrigger"]

# Airflow calls a trigger's on_kill() from 3.4 on. Before that, a kill only
# cancels run(), and so does a triggerer that shuts down or loses the trigger.
_AIRFLOW_CALLS_ON_KILL = hasattr(BaseTrigger, "on_kill")
# A triggerer that is shutting down may never answer.
_STATE_TIMEOUT = 10.0

CLASSPATH = "zenrows_provider.triggers.zenrows.ZenrowsJobTrigger"


class ZenrowsJobTrigger(BaseTrigger):
    """Poll one Zenrows Batch job or Crawl until it ends.

    :param job_kind: ``batch`` or ``crawl``. A string, so the product crosses the
        trigger row without any class going with it.
    :param job_id: the job's or crawl's id, assigned by Zenrows at submit.
    :param zenrows_conn_id: the connection to resolve inside ``run()``.
    :param poll_interval: the ceiling on the wait between polls, in seconds.
    :param deadline: epoch seconds past which the job is given up on. Valid
        across processes, unlike a monotonic clock, which is why it is absolute.
    :param cancel_on_kill: cancel the job server-side when a user kills the task.
    """

    def __init__(
        self,
        *,
        job_kind: str,
        job_id: str,
        zenrows_conn_id: str,
        poll_interval: float,
        deadline: float,
        cancel_on_kill: bool = True,
    ) -> None:
        super().__init__()
        self.job_kind = job_kind
        self.job_id = job_id
        self.zenrows_conn_id = zenrows_conn_id
        self.poll_interval = poll_interval
        self.deadline = deadline
        self.cancel_on_kill = cancel_on_kill

    def serialize(self) -> tuple[str, dict[str, Any]]:
        """Six primitives, and no API key among them.

        A connection the operator could resolve is a connection the trigger can
        resolve, so putting the key here would only copy it into the metadata
        database once per deferred task for nothing.
        """
        return (
            CLASSPATH,
            {
                "job_kind": self.job_kind,
                "job_id": self.job_id,
                "zenrows_conn_id": self.zenrows_conn_id,
                "poll_interval": self.poll_interval,
                "deadline": self.deadline,
                "cancel_on_kill": self.cancel_on_kill,
            },
        )

    async def run(self) -> AsyncIterator[TriggerEvent]:
        hook = ZenrowsHook(self.zenrows_conn_id)
        try:
            snapshot = await hook.await_job(
                self.job_kind,
                self.job_id,
                poll_interval=self.poll_interval,
                deadline=self.deadline,
            )
        except asyncio.CancelledError:
            if not _AIRFLOW_CALLS_ON_KILL:
                await self._finish_despite_cancels(self._cancel_if_killed())
            raise
        except ZenrowsWaitTimeout as err:
            yield self._event("timeout", message=str(err))
        except ZenrowsError as err:
            # Yield rather than raise. Raising out of run() fails the task
            # instead of resuming it, which loses the chance to cancel the job
            # and to keep the retry classification.
            yield self._event("error", message=str(err), permanent=is_fatal(err))
        except Exception as err:  # noqa: BLE001 - a broken poll must not wedge the task
            # Permanent, as in ZenrowsHook.paid_job: a retry would buy another job.
            yield self._event("error", message=f"{type(err).__name__}: {err}", permanent=True)
        else:
            yield self._event("terminal", job_status=snapshot.status)

    async def on_kill(self) -> None:
        """Cancel the job when a user kills the task.

        Not in ``cleanup()``: that runs on every triggerer exit, a rolling deploy
        included, which would kill every in-flight job in the deployment.
        """
        if not self.cancel_on_kill:
            return
        await ZenrowsHook(self.zenrows_conn_id).acancel_job(self.job_kind, self.job_id)

    async def _cancel_if_killed(self) -> None:
        if await self._task_was_killed():
            await self.on_kill()

    @staticmethod
    async def _finish_despite_cancels(work: Coroutine[Any, Any, None]) -> None:
        """The triggerer cancels run() again on every loop until it has returned,
        and each of those would abort the request that stops the job."""
        task = asyncio.create_task(work)
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(task)

    async def _task_was_killed(self) -> bool:
        """Whether run() was cancelled because the task stopped waiting for this
        job: a user killed, cleared or marked it. After a triggerer restart the
        task still waits, and another triggerer picks the same job up. When that
        cannot be read this answers no, because stopping a live job is worse."""
        # They exist wherever a trigger runs, and nothing else here needs them.
        from asgiref.sync import sync_to_async

        try:
            return not await asyncio.wait_for(sync_to_async(self._task_still_waits)(), _STATE_TIMEOUT)
        except Exception as err:  # noqa: BLE001 - any failure means "unknown"
            self.log.warning(
                "Could not tell why the wait for Zenrows %s %s was cancelled, so it was left running: %r",
                self.job_kind,
                self.job_id,
                err,
            )
            return False

    def _task_still_waits(self) -> bool:
        from airflow.sdk.execution_time.task_runner import RuntimeTaskInstance
        from airflow.sdk.execution_time.xcom import XCom

        ti = self.task_instance
        states = RuntimeTaskInstance.get_task_states(
            dag_id=ti.dag_id, task_ids=[ti.task_id], run_ids=[ti.run_id], map_index=ti.map_index
        )
        # One task was asked for; a mapped one comes back under another key.
        (state,) = states[ti.run_id].values()
        if state != "deferred":
            return False
        # A cleared task can be deferred again already, waiting for a new job.
        return self.job_id == XCom.get_one(
            key=f"zenrows_{kind_for(self.job_kind).id_field}",
            dag_id=ti.dag_id,
            task_id=ti.task_id,
            run_id=ti.run_id,
            map_index=ti.map_index,
        )

    def _event(
        self,
        outcome: str,
        *,
        job_status: str | None = None,
        message: str | None = None,
        permanent: bool = False,
    ) -> TriggerEvent:
        # Every event carries the id, the error ones included, so the resume
        # method can record which job it was before it branches on the outcome.
        return TriggerEvent(
            {
                "outcome": outcome,
                "job_kind": self.job_kind,
                "job_id": self.job_id,
                "job_status": job_status,
                "message": message,
                "permanent": permanent,
            }
        )
