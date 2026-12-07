"""The slot of one admitted command: its RAM ceiling watch and giving its RAM back.

The job owner and the control are plain stand-ins handed to the slot (the slot's own methods run for real).
"""
import threading

from testkit import wait

MIB = 1024 * 1024


class Job:
    """A job owner: ``hits`` answers ``memory_limit_hit`` in turn (the memory-limit message of the completion port)."""

    memory_limit_applied = True

    def __init__(self, hits, peak=0):
        self._hits = list(hits)
        self.peak = peak
        self.asked = []

    def memory_limit_hit(self, timeout_ms=0):
        self.asked.append(timeout_ms)
        if timeout_ms:
            threading.Event().wait(0.02)
        return self._hits.pop(0) if self._hits else False

    def memory_peak(self):
        return self.peak


class Control:
    def __init__(self, owner):
        self.owner = owner
        self.cancelled = 0

    def cancel(self):
        self.cancelled += 1
        return True


def make_slot(**hooks):
    from flowgate.infra.process import command_limits

    return command_limits.Slot(command_limits.LineLimits("card", 1, 2048, 2), 2048, True, **hooks)


def test_a_breach_message_of_the_job_ends_the_job_and_marks_the_command():
    job = Job([False, True])
    control, slot = Control(job), make_slot()
    try:
        slot.start_monitor(control)
        wait.until(lambda: control.cancelled, timeout=5)
    finally:
        judged = slot.collect(control)

    assert control.cancelled == 1 and judged is True
    assert job.asked[0] > 0


def test_a_breach_posted_before_the_first_look_is_still_judged():
    job = Job([True])

    assert make_slot().collect(Control(job)) is True
    assert job.asked == [0]


def test_a_peak_at_the_ceiling_without_a_breach_message_is_not_over():
    job = Job([], peak=2048 * MIB)
    control, slot = Control(job), make_slot()
    try:
        slot.start_monitor(control)
        wait.never(lambda: control.cancelled, duration=0.3)
    finally:
        judged = slot.collect(control)

    assert judged is False and control.cancelled == 0


def test_a_ram_ceiling_that_fails_at_the_spawn_gives_the_ram_back_once():
    from flowgate.infra.process import memory_limit

    given, released = [], []
    slot = make_slot(on_drop=lambda: given.append(1), on_release=lambda: released.append(1))
    try:
        slot.drop_ram("job_memory_limit_failed")
        slot.release()
        slot.release()
    finally:
        memory_limit.reset()

    assert slot.memory_limit_bytes() is None and slot.ram_mb == 0
    assert given == [1] and released == [1]
