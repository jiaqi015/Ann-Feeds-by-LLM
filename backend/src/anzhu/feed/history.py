"""Decide whether an event or a newly affected visit is news for this owner."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256

from anzhu.feed.context import stable_post_id
from anzhu.feed.editorial import Exclusion
from anzhu.shared.values import timestamp


def digest(obj):
    return sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def signature(ctx):
    # Exclude editorial labels, generated prose, keys and ingestion time. A scheduled window is a fact.
    evidence = sorted((f["label"], f["display"]) for f in ctx.facts.values() if not f.get("basis"))
    return digest([ctx.subject["id"], ctx.event["type"], evidence])


def appointment_keys(ctx, owner):
    """Identify the affected slots, including two visits at one time, without saving the schedule."""
    visits = Counter(ctx.affected_visits(owner))
    return sorted(
        digest([ctx.event["appointment_entry"], at.timestamp(), i])
        for at, count in visits.items()
        for i in range(count)
    )


def filter_delivered_events(batch, history):
    """Return updated candidates plus explicit reasons to hold, before making any model call."""
    if len(batch.owners) != 1:
        raise ValueError("不能跨业主复用发布记录")
    delivered = [r for r in history if timestamp(r["at"]) <= batch.as_of]
    current = {r["id"]: r for r in sorted(delivered, key=lambda r: timestamp(r["at"]))}
    signatures = {r["signature"] for r in current.values()}
    alerted = {
        (r["signature"], visit) for r in current.values() for visit in r.get("appointment_keys", [])
    }
    keep, excluded = [], list(batch.excluded)
    seen = set()
    for ctx in batch.contexts:
        eid = ctx.event["id"]
        old = current.get(stable_post_id(batch.mode, batch.identifier, eid))
        fingerprint = signature(ctx)
        slots = appointment_keys(ctx, batch.owners[0])
        # Let new affected appointments through even for a previously published notice.
        conflict = any((fingerprint, slot) not in alerted for slot in slots)
        if old and ctx.event.get("revision", 1) < old["revision"]:
            excluded.append(Exclusion.SUPERSEDED.record(eid))
        elif old and ctx.event.get("revision", 1) == old["revision"] and old["signature"] != fingerprint:
            raise ValueError(f"{eid} 证据改变但版本未递增")
        elif not conflict and fingerprint in signatures:
            excluded.append(Exclusion.ALREADY_DELIVERED.record(eid))
        elif (fingerprint, tuple(slots)) in seen:
            excluded.append(Exclusion.DUPLICATE.record(eid))
        else:
            if old and old["signature"] != fingerprint:
                # Old material is never injected back into facts. Only tell the editor where to look.
                prior = set(old.get("fact_keys", []))
                focus = (
                    [
                        k
                        for k, f in ctx.facts.items()
                        if not f.get("basis") and digest([f["label"], f["display"]]) not in prior
                    ]
                    if prior
                    else []
                )
                ctx = replace(
                    ctx,
                    owner={
                        **(ctx.owner or {}),
                        "continuation": {"previous_revision": old["revision"], "changed_facts": focus},
                    },
                )
            seen.add((fingerprint, tuple(slots)))
            keep.append(ctx)
    return replace(batch, contexts=keep, excluded=excluded)
