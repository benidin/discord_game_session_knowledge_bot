from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from session_bot.admission import Admission, AdmissionResult, QueueExpired
from tests.fakes import FakeClock, make_profile


def test_queue_is_bounded_and_one_request_per_user(tmp_path: Path) -> None:
    limits = make_profile(tmp_path / "s.db", max_active_requests=1, max_waiting_requests=2).limits
    admission = Admission(limits, FakeClock().monotonic)

    assert admission.try_admit(1)[0] is AdmissionResult.ADMITTED
    assert admission.try_admit(1)[0] is AdmissionResult.USER_OUTSTANDING
    assert admission.try_admit(2)[0] is AdmissionResult.ADMITTED
    assert admission.try_admit(3)[0] is AdmissionResult.ADMITTED
    assert admission.try_admit(4)[0] is AdmissionResult.BUSY


def test_user_cooldown_applies_after_their_request_finishes(tmp_path: Path) -> None:
    clock = FakeClock()
    limits = make_profile(tmp_path / "s.db", user_cooldown_seconds=15).limits

    async def scenario() -> None:
        admission = Admission(limits, clock.monotonic)
        _, ticket = admission.try_admit(1)
        assert ticket is not None

        async def work() -> None:
            return None

        await admission.run(ticket, work)
        clock.advance(14)
        assert admission.try_admit(1)[0] is AdmissionResult.COOLDOWN
        clock.advance(1)
        assert admission.try_admit(1)[0] is AdmissionResult.ADMITTED

    asyncio.run(scenario())


def test_work_queued_too_long_is_dropped_without_running(tmp_path: Path) -> None:
    clock = FakeClock()
    limits = make_profile(
        tmp_path / "s.db", max_active_requests=1, queued_expiry_seconds=120
    ).limits
    ran: list[int] = []

    async def scenario() -> None:
        admission = Admission(limits, clock.monotonic)
        release = asyncio.Event()

        async def slow() -> None:
            ran.append(1)
            await release.wait()

        async def queued() -> None:
            ran.append(2)

        _, first = admission.try_admit(1)
        _, second = admission.try_admit(2)
        assert first is not None
        assert second is not None
        running = asyncio.create_task(admission.run(first, slow))
        waiting = asyncio.create_task(admission.run(second, queued))
        await asyncio.sleep(0)
        clock.advance(121)
        release.set()
        await running
        with pytest.raises(QueueExpired):
            await waiting

    asyncio.run(scenario())
    assert ran == [1]
