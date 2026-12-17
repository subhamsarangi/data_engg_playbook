"""Unit-test Durable orchestration logic WITHOUT Azure by driving the generator by hand.

This is the trick for testing replay-style code: the generator yields "tasks"; the test
plays the role of the Durable runtime and sends back results."""
from datetime import UTC, datetime

from freight_audit.carrier_api.orchestration import carrier_pages_flow, fan_out_flow


class FakeCtx:
    current_utc_datetime = datetime(2026, 12, 1, tzinfo=UTC)

    def __init__(self, inp):
        self._inp, self.calls = inp, []

    def get_input(self):
        return self._inp

    def call_activity(self, name, payload):
        self.calls.append(("activity", name, payload))
        return ("activity", name)

    def call_activity_with_retry(self, name, retry, payload):
        self.calls.append(("activity_retry", name, payload))
        return ("activity", name)

    def create_timer(self, fire_at):
        self.calls.append(("timer", fire_at))
        return ("timer",)

    def call_sub_orchestrator(self, name, payload):
        self.calls.append(("sub", name, payload))
        return ("sub", payload["carrier"])

    def task_all(self, tasks):
        return ("all", tasks)


def drive(gen, replies):
    """Run a generator, feeding `replies` to each yield; return (yielded tasks, return value)."""
    yielded, out = [], None
    try:
        task = next(gen)
        for r in replies:
            yielded.append(task)
            task = gen.send(r)
        raise AssertionError("generator wanted more replies than provided")
    except StopIteration as stop:
        out = stop.value
    return yielded, out


CFG = {"carrier": "acme", "run_id": "r1", "since": "s", "until": "u"}


def page(n, nxt):
    return {"status": "ok", "event_count": n, "next_cursor": nxt}


def test_walks_pages_sequentially_passing_cursor_forward():
    ctx = FakeCtx(CFG)
    _, out = drive(carrier_pages_flow(ctx), [page(100, "c1"), page(100, "c2"), page(30, None)])
    assert out == {"carrier": "acme", "pages": 3, "events": 230, "complete": True}
    payloads = [c[2] for c in ctx.calls]
    assert [(p["page_index"], p["cursor"]) for p in payloads] == [(0, None), (1, "c1"), (2, "c2")]


def test_rate_limit_uses_durable_timer_and_retries_same_page():
    ctx = FakeCtx(CFG)
    _, out = drive(carrier_pages_flow(ctx),
                   [{"status": "rate_limited", "retry_after": 7}, ("timer-done",), page(5, None)])
    kinds = [c[0] for c in ctx.calls]
    assert kinds == ["activity", "timer", "activity"]
    assert (ctx.calls[1][1] - ctx.current_utc_datetime).total_seconds() == 7
    assert ctx.calls[0][2]["page_index"] == ctx.calls[2][2]["page_index"] == 0  # same page retried
    assert out["pages"] == 1 and out["events"] == 5


def test_retry_options_are_used_when_provided():
    ctx = FakeCtx(CFG)
    drive(carrier_pages_flow(ctx, retry_options="RETRY"), [page(1, None)])
    assert ctx.calls[0][0] == "activity_retry"


def test_fan_out_one_sub_orchestration_per_carrier_then_commit_watermark():
    ctx = FakeCtx({"run_id": "r1", "carriers": ["a", "b", "c"], "since": "s", "until": "u"})
    results = [{"carrier": c, "pages": 1, "events": 1, "complete": True} for c in "abc"]
    yielded, out = drive(fan_out_flow(ctx), [results, None])
    assert [c[2]["carrier"] for c in ctx.calls if c[0] == "sub"] == ["a", "b", "c"]
    assert yielded[0][0] == "all" and len(yielded[0][1]) == 3  # fan-out as ONE task_all
    assert ("activity", "commit_watermark_activity", {"until": "u"}) in ctx.calls
    assert out["watermark_committed"] is True


def test_watermark_not_committed_if_any_carrier_incomplete():
    ctx = FakeCtx({"run_id": "r1", "carriers": ["a", "b"], "since": "s", "until": "u"})
    results = [{"carrier": "a", "complete": True}, {"carrier": "b", "complete": False}]
    _, out = drive(fan_out_flow(ctx), [results])
    assert out["watermark_committed"] is False
    assert not any(c[1] == "commit_watermark_activity" for c in ctx.calls if c[0] == "activity")
