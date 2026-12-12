"""Rank recurring signals for investigation without assuming causal savings."""

import sqlite3

from . import shadow
from .hypotheses import history, plan_identity, replays


def measurements(affected: list[sqlite3.Row]) -> dict:
    metered = [
        row for row in affected
        if row["requests"] > 0 and row["metered"] == row["requests"] and row["tokens"] > 0
    ]
    return {
        "adverse_turns": sum(
            row["state"] == "failed" or row["verdict"] in ("needs_correction", "rejected")
            for row in affected
        ),
        "fully_metered_turns": len(metered),
        "affected_tokens": sum(row["tokens"] for row in metered) if len(metered) == len(affected) else None,
        "affected_elapsed_ms": sum(row["elapsed_ms"] for row in affected),
    }


def _read_evidence(conn: sqlite3.Connection, item: dict) -> list[str]:
    observed = shadow.report(conn)
    item["shadow"] = {
        key: observed[key] for key in (
            "observed_repeat_turns", "best_case_repeat_turns", "different_results", "unverified_results",
        )
    }
    reasons = []
    if observed["different_results"] or observed["unverified_results"]:
        reasons.append("review_read_risks")
    if observed["observed_repeat_turns"] == observed["best_case_repeat_turns"]:
        reasons.append("no_observed_reduction")
    return reasons


def rank(conn: sqlite3.Connection, patterns: dict) -> dict:
    plans = {plan["id"]: plan["state"] for plan in history(conn)}
    trials = replays(conn)
    ranked, deferred = [], []
    for finding in patterns["findings"]:
        key, _ = plan_identity(finding["signal"])
        state = plans.get(key, "new")
        item = {**finding, "plan_state": state}
        if state != "new":
            item["hypothesis_id"] = key
        reasons = []
        if state not in ("new", "proposed"):
            reasons.append("trial_finished")
        else:
            if key in trials:
                item["synthetic_replay"] = trials[key]["state"]
                if item["synthetic_replay"] == "rejected":
                    reasons.append("synthetic_replay_rejected")
            if finding["signal"] == "repeated_reads":
                reasons.extend(_read_evidence(conn, item))
        if reasons:
            deferred.append({**item, "reasons": reasons})
        else:
            ranked.append(item)

    # A single unit across the queue keeps incomplete metering from looking cheap.
    cost = "affected_elapsed_ms" if any(item["affected_tokens"] is None for item in ranked) else "affected_tokens"
    order = ["adverse_turns", "affected_turns", "affected_session_groups", cost]
    ranked.sort(key=lambda item: (*(-item[field] for field in order), item["signal"]))
    return {
        "eligible_turns": patterns["eligible_turns"],
        "session_groups": patterns["session_groups"],
        "minimum_affected_turns": patterns["minimum_affected_turns"],
        "minimum_affected_session_groups": patterns["minimum_affected_session_groups"],
        "order_descending": order if ranked else [],
        "next_signal": ranked[0]["signal"] if ranked else None,
        "ranked": ranked,
        "deferred": deferred,
    }
