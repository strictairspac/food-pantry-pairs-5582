from collections import Counter, defaultdict
from fractions import Fraction
from uuid import uuid4

from app import feedback, releases
from app.errors import BusinessError, Conflict, Missing
from app.jsoncodec import dump, integer, load, text

# A "取粮回执" records a household taking grain after a shown pair. A pickup is
# either a recorded selected/completed event or a confirmed external receipt.
PICKUP_EVENTS = ("selected", "completed")
RATE_SCALE = 1_000_000
RECEIPT_STATES = {"pending", "confirmed", "void"}


def _invalid(generation):
    return Conflict("Stored observations failed validation", details={"generation": generation})


def _observed_items(db, generation):
    exposure_items = {}
    rows = db.execute("SELECT id, ids FROM impressions WHERE generation=? ORDER BY id", (generation,))
    for row in rows:
        try:
            items = load(row["ids"])
        except BusinessError as error:
            raise _invalid(generation) from error
        if (not isinstance(items, list)
                or any(not isinstance(item, str) or not item.strip() or len(item) > 1024
                       or any(ord(letter) < 32 for letter in item) for item in items)
                or len(set(items)) != len(items)):
            raise _invalid(generation)
        exposure_items[row["id"]] = set(items)
    return exposure_items


def _response_counts(db, generation, exposure_items):
    responders = defaultdict(set)
    counts = Counter()
    rows = db.execute(
        "SELECT impression,item,event FROM responses JOIN impressions ON impressions.id=responses.impression "
        "WHERE impressions.generation=? ORDER BY impression,item,event", (generation,))
    for row in rows:
        key, item, event = row["impression"], row["item"], row["event"]
        if event not in feedback.EVENTS or item not in exposure_items[key]:
            raise _invalid(generation)
        responders[event].add(key)
        counts[event] += 1
    return counts, responders


def _receipt_rows(db, generation):
    rows = []
    for row in db.execute("SELECT id,state,actor,body,created FROM receipts "
                          "WHERE generation=? ORDER BY id", (generation,)):
        try:
            body = load(row["body"])
        except BusinessError as error:
            raise _invalid(generation) from error
        if not isinstance(body, dict) or row["state"] not in RECEIPT_STATES:
            raise _invalid(generation)
        rows.append({"id": row["id"], "state": row["state"], "actor": row["actor"],
                     "created": row["created"], "impression_id": body.get("impression_id"),
                     "item_id": body.get("item_id"), "note": body.get("note")})
    return rows


def _counts(db, release):
    generation = release["generation"]
    exposure_items = _observed_items(db, generation)
    counts, responders = _response_counts(db, generation, exposure_items)
    receipts = _receipt_rows(db, generation)
    pickup_impressions = set()
    for event in PICKUP_EVENTS:
        pickup_impressions |= responders[event]
    # An external receipt without a matching non-empty exposure stands as its own
    # pickup. Confirmed receipts also mark their exposure as picked up even when
    # no feedback event was filed; pending ones may do so once settled.
    external = pending = confirmed = 0
    for row in receipts:
        if row["state"] == "confirmed":
            confirmed += 1
            impression = row["impression_id"]
            if impression is not None and exposure_items.get(impression):
                pickup_impressions.add(impression)
            else:
                external += 1
        elif row["state"] == "pending":
            pending += 1
    # Counted after all confirmed rows, so a pending receipt already covered by a
    # confirmed pickup does not inflate the best-case bound. Linked pending rows
    # add at most one pickup per distinct exposure; unlinked rows each add one.
    linked_additions = set()
    standalone_additions = 0
    for row in receipts:
        if row["state"] != "pending":
            continue
        impression = row["impression_id"]
        if impression is not None and exposure_items.get(impression):
            if impression not in pickup_impressions:
                linked_additions.add(impression)
        else:
            standalone_additions += 1
    pending_additions = len(linked_additions) + standalone_additions
    nonempty = sum(bool(exposed) for exposed in exposure_items.values())
    return {"generation": generation, "exposure_items": exposure_items, "counts": counts,
            "responders": responders, "impressions": len(exposure_items), "nonempty": nonempty,
            "pickup_impressions": pickup_impressions, "external_receipts": external,
            "confirmed_receipts": confirmed, "pending_receipts": pending,
            "pending_additions": pending_additions, "receipts": receipts,
            "distinct": len({item for items in exposure_items.values() for item in items})}


def _pickup_count(raw):
    return len(raw["pickup_impressions"]) + raw["external_receipts"]


def _pickup_rate(raw):
    if not raw["nonempty"]:
        return None
    return round(_pickup_count(raw) / raw["nonempty"], 6)


def _exact_rate(raw):
    if not raw["nonempty"]:
        return None
    return Fraction(_pickup_count(raw), raw["nonempty"])


def _six(value):
    return None if value is None else float(round(value, 6))


def _ppm(value):
    return None if value is None else int(round(value * RATE_SCALE))


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def _summarize(db, release):
    raw = _counts(db, release)
    return {**{key: raw[key] for key in ("generation", "impressions")},
            "exposures": sum(map(len, raw["exposure_items"].values())),
            "events": dict(raw["counts"]),
            "nonempty_impressions": raw["nonempty"],
            "distinct_exposed_items": raw["distinct"],
            "event_impression_rates": {event: _rate(len(raw["responders"][event]), raw["nonempty"])
                                       for event in sorted(feedback.EVENTS)},
            "empty_result_rate": _rate(raw["impressions"] - raw["nonempty"], raw["impressions"]),
            "pickup_count": _pickup_count(raw),
            "pickup_rate": _pickup_rate(raw),
            "confirmed_receipts": raw["confirmed_receipts"],
            "pending_receipts": raw["pending_receipts"]}, raw


def _exact_pickup_delta(current, previous):
    new_rate, old_rate = _exact_rate(current), _exact_rate(previous)
    return None if new_rate is None or old_rate is None else new_rate - old_rate


def _exact_event_delta(event, current, previous):
    if not current["nonempty"] or not previous["nonempty"]:
        return None
    # Subtract exact fractions and round once at the end. Subtracting two rates
    # already rounded to millionths erases smaller gaps and reports a false tie.
    return _six(Fraction(len(current["responders"][event]), current["nonempty"])
                - Fraction(len(previous["responders"][event]), previous["nonempty"]))


def _delta(current, previous):
    return {
        "impressions": current["impressions"] - previous["impressions"],
        "exposures": sum(map(len, current["exposure_items"].values()))
        - sum(map(len, previous["exposure_items"].values())),
        "events": {event: current["counts"].get(event, 0) - previous["counts"].get(event, 0)
                   for event in sorted(feedback.EVENTS)},
        "event_impression_rates": {event: _exact_event_delta(event, current, previous)
                                   for event in sorted(feedback.EVENTS)},
        "pickup_rate": _six(_exact_pickup_delta(current, previous)),
        "pickup_count": _pickup_count(current) - _pickup_count(previous),
    }


def measurements(db, generation):
    release = releases.get_release(db, generation)
    current, raw = _summarize(db, release)
    parent = release["parent"]
    if parent is None:
        previous, delta, stats = None, None, None
    else:
        previous, old_raw = _summarize(db, releases.get_release(db, parent))
        delta = _delta(raw, old_raw)
        stats = _handover_stats(db, release, old_raw, raw)
    # "交班统计" reads the same block: the print advice and signing gap stay
    # available on the measurements endpoint after a receipt settles.
    return {**current, "previous": previous, "delta": delta, "handover": stats}


def _version_block(raw):
    confirmed = raw["confirmed_receipts"]
    pending = raw["pending_receipts"]
    return {"generation": raw["generation"],
            "nonempty_impressions": raw["nonempty"],
            "pickup_count": _pickup_count(raw),
            "pickup_rate": _pickup_rate(raw),
            "confirmed_receipts": confirmed,
            "pending_receipts": pending}


def _advice(old, new):
    old_rate, new_rate = _exact_rate(old), _exact_rate(new)
    if old_rate is None or new_rate is None:
        return "hold", None, "a version has no exposed pairs to rate"
    # Confirming every pending receipt is the best case; voiding all of them is
    # the worst case. A pending receipt on the trailing version can flip the lead,
    # so printing before it is settled risks printing the lower rate.
    old_low, old_high = old_rate, old_rate + Fraction(old["pending_additions"], old["nonempty"])
    new_low, new_high = new_rate, new_rate + Fraction(new["pending_additions"], new["nonempty"])
    if new_low > old_high:
        return "print", new["generation"], "newer version leads even if pending receipts are confirmed"
    if old_low > new_high:
        return "print", old["generation"], "earlier version leads even if pending receipts are confirmed"
    if old["pending_additions"] == new["pending_additions"] == 0:
        return "hold", None, "versions tie to the millionth; neither rate leads"
    return "hold", None, "a pending receipt could change which version leads"


def _handover_stats(db, release, old_raw=None, new_raw=None):
    parent = release["parent"]
    if parent is None:
        raise Conflict("A handover needs a previous version to compare",
                       details={"generation": release["generation"]})
    old_raw = old_raw or _counts(db, releases.get_release(db, parent))
    new_raw = new_raw or _counts(db, release)
    decision, printed, reason = _advice(old_raw, new_raw)
    old_rate, new_rate = _exact_rate(old_raw), _exact_rate(new_raw)
    if old_rate is None or new_rate is None:
        rate_delta = signed_delta = None
        rate_delta_ppm = signed_delta_ppm = None
        leading_generation = None
    else:
        rate_delta = new_rate - old_rate
        leading_generation = (new_raw["generation"] if rate_delta > 0
                              else old_raw["generation"] if rate_delta < 0 else None)
        # The signing gap is always the lead itself, whichever version leads.
        # The next shift rechecks this after the pending receipt is settled.
        signed_delta = abs(rate_delta)
        rate_delta_ppm = _ppm(rate_delta)
        signed_delta_ppm = _ppm(signed_delta)
    pending = [row for row in old_raw["receipts"] + new_raw["receipts"] if row["state"] == "pending"]
    return {"generation": new_raw["generation"], "previous_generation": old_raw["generation"],
            "versions": [_version_block(old_raw), _version_block(new_raw)],
            "pickup_rate_delta": _six(rate_delta),
            "pickup_rate_delta_ppm": rate_delta_ppm,
            "signed_delta": _six(signed_delta),
            "signed_delta_ppm": signed_delta_ppm,
            "leading_generation": leading_generation,
            "print_advice": {"decision": decision, "print_generation": printed, "reason": reason},
            "pending_receipts": pending}


def handover(db, generation):
    return _handover_stats(db, releases.get_release(db, generation))


def record_receipt(db, actor, payload):
    raw_impression = payload.get("impression_id")
    exposed_ids = None
    impression = None
    if raw_impression is not None:
        impression = text(raw_impression, "impression", 32)
        row = db.execute("SELECT generation,ids FROM impressions WHERE id=?", (impression,)).fetchone()
        if row is None:
            raise Missing("Impression does not exist")
        generation = row["generation"]
        exposed_ids = load(row["ids"])
        stated = payload.get("generation")
        if stated is not None and integer(stated, "generation", 1) != generation:
            raise Conflict("A late receipt is attributed to the version that recorded its exposure",
                           details={"generation": generation})
    else:
        generation = integer(payload.get("generation"), "generation", 1)
        releases.get_release(db, generation)
    item = payload.get("item_id")
    if item is not None:
        item = text(item, "item", 80)
    if exposed_ids is not None and item is not None and item not in exposed_ids:
        raise BusinessError("Item was absent from the recorded response")
    note = payload.get("note")
    if note is not None:
        note = text(note, "note", 200)
    state = payload.get("state", "confirmed")
    if state not in {"pending", "confirmed"}:
        raise BusinessError("A receipt must be pending or confirmed")
    receipt = uuid4().hex
    body = {"impression_id": impression, "item_id": item, "note": note}
    db.execute("INSERT INTO receipts(id,generation,actor,body,state) VALUES (?,?,?,?,?)",
               (receipt, generation, actor, dump(body), state))
    db.execute("INSERT INTO receipt_audit(receipt,action,actor,detail) VALUES (?,?,?,?)",
               (receipt, "record", actor, dump({"state": state, "generation": generation})))
    return {"receipt_id": receipt, "generation": generation, "state": state}


def set_receipt_state(db, actor, payload):
    receipt = text(payload.get("receipt_id"), "receipt", 32)
    state = payload.get("state")
    if state not in {"confirmed", "void"}:
        raise BusinessError("A receipt can only be confirmed or voided")
    row = db.execute("SELECT state,generation FROM receipts WHERE id=?", (receipt,)).fetchone()
    if row is None:
        raise Missing("Receipt does not exist")
    if row["state"] == state:
        return {"receipt_id": receipt, "state": state, "generation": row["generation"], "changed": False}
    if row["state"] != "pending":
        raise Conflict("Receipt was already settled", details={"state": row["state"]})
    db.execute("UPDATE receipts SET state=? WHERE id=?", (state, receipt))
    db.execute("INSERT INTO receipt_audit(receipt,action,actor,detail) VALUES (?,?,?,?)",
               (receipt, state, actor, dump({"from": "pending"})))
    return {"receipt_id": receipt, "state": state, "generation": row["generation"], "changed": True}


def receipt_list(db, generation):
    release = releases.get_release(db, generation)
    return {"generation": generation, "receipts": _receipt_rows(db, release["generation"])}
