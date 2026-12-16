"""One trigger for both job products.

It only reads. Airflow documents that a trigger instance may run more than once
for one deferral, after a network partition or an HA re-launch, so anything with
a side effect stays in ``execute()``. Submitting a Zenrows job twice is billed
twice, which makes that a cost question rather than a style one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from airflow.triggers.base import BaseTrigger, TriggerEvent

from zenrows_provider.exceptions import ZenrowsError, ZenrowsWaitTimeout, is_fatal
from zenrows_provider.hooks.zenrows import ZenrowsHook

__all__ = ["ZenrowsJobTrigger"]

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
        except ZenrowsWaitTimeout as err:
            yield self._event("timeout", message=str(err))
        except ZenrowsError as err:
            # Yield rather than raise. Raising out of run() fails the task
            # instead of resuming it, which loses the chance to cancel the job
            # and to keep the retry classification.
            yield self._event("error", message=str(err), permanent=is_fatal(err))
        except Exception as err:  # noqa: BLE001 - a broken poll must not wedge the task
            yield self._event("error", message=f"{type(err).__name__}: {err}")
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
