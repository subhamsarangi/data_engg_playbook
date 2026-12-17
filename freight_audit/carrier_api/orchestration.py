"""Durable Functions orchestration LOGIC, written against a duck-typed `ctx`.

The @orchestration_trigger wrappers in blueprints/carrier_events.py just delegate here.
Keeping the logic in plain generators means we can unit-test it by driving the
generator by hand with a fake context (see tests/test_orchestration.py), no Azure needed.

THE RULES OF ORCHESTRATOR CODE (it is *replayed* from history after every await):
  * deterministic: no datetime.now(), random, uuid4, env reads that may change
      -> use ctx.current_utc_datetime, ctx.new_uuid()
  * no I/O of any kind (HTTP, storage, DB). All I/O goes in activities.
  * never `time.sleep` -> use `yield ctx.create_timer(...)`
  * inputs/outputs must be JSON-serializable

SHAPE OF THE PROBLEM
  Cursor pagination is inherently sequential *within* a carrier (you need page N's
  cursor to ask for page N+1), so we cannot fan out across pages. We fan out ACROSS
  CARRIERS instead: one sub-orchestration per carrier running in parallel, each looping
  over its own pages. That is the fan-out/fan-in.
"""
from __future__ import annotations

from datetime import timedelta

MAX_PAGES_PER_CARRIER = 500  # safety valve against a runaway cursor
MAX_RATE_LIMIT_WAITS = 50


def _call(ctx, name, payload, retry_options=None):
    if retry_options is not None:
        return ctx.call_activity_with_retry(name, retry_options, payload)
    return ctx.call_activity(name, payload)


def carrier_pages_flow(ctx, retry_options=None):
    """Sub-orchestrator: pull every page for ONE carrier, sequentially.

    input: {"carrier", "run_id", "since", "until"}
    """
    cfg = ctx.get_input()
    cursor = None
    page_index = 0
    events = 0
    waits = 0

    while page_index < MAX_PAGES_PER_CARRIER:
        result = yield _call(
            ctx,
            "fetch_page_activity",
            {**cfg, "cursor": cursor, "page_index": page_index},
            retry_options,
        )
        if result["status"] == "rate_limited":
            waits += 1
            if waits > MAX_RATE_LIMIT_WAITS:
                raise RuntimeError(f"{cfg['carrier']}: gave up after {waits} rate-limit waits")
            # Durable timer: the orchestration is unloaded while it waits (costs nothing).
            fire_at = ctx.current_utc_datetime + timedelta(seconds=result["retry_after"])
            yield ctx.create_timer(fire_at)
            continue  # same cursor, same page_index -> retry the same page

        events += result["event_count"]
        page_index += 1
        cursor = result["next_cursor"]
        if cursor is None:
            break

    return {
        "carrier": cfg["carrier"],
        "pages": page_index,
        "events": events,
        "complete": cursor is None,
    }


def fan_out_flow(ctx):
    """Parent orchestrator: fan out one sub-orchestration per carrier, fan in, then commit
    the watermark ONLY if every carrier finished (so a failed run is simply re-run over
    the same window next time, nothing is skipped).

    input: {"run_id", "carriers": [...], "since", "until"}
    """
    cfg = ctx.get_input()
    tasks = [
        ctx.call_sub_orchestrator(
            "fetch_carrier_orchestrator",
            {"carrier": c, "run_id": cfg["run_id"], "since": cfg["since"], "until": cfg["until"]},
        )
        for c in cfg["carriers"]
    ]
    results = yield ctx.task_all(tasks)  # fan-in

    complete = all(r["complete"] for r in results)
    if complete:
        yield ctx.call_activity("commit_watermark_activity", {"until": cfg["until"]})
    return {"run_id": cfg["run_id"], "watermark_committed": complete, "carriers": results}
