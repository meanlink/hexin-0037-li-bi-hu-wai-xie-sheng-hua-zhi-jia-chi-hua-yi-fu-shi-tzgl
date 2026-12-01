"""Substitute-pack re-evaluation after a failed physical mock retest.

Substitutes are scored with the original calibration trials re-estimated
leave-one-series-out (逐组留出重估). A pack only qualifies when every fold can
produce an estimate inside observed wind-dial coverage and below the workshop
limit; any fold that cannot estimate, lacks wind-dial coverage, or predicts a
limit breach rules the pack out of the replacement pool. The ranking metric is
the worst (largest) fold estimate, ascending (最坏估值从低到高).
"""
from domain import calibration, equipment, placement_rules, robust_fit


def leave_one_series_out_folds(trials):
    series = sorted({row["series"] for row in trials})
    for held_series in series:
        training = [row for row in trials if row["series"] != held_series]
        yield held_series, training


def evaluate(conn, row):
    """Return (candidates, estimates) for every pack not already retested."""
    placement = equipment.placement(conn, row["board_code"], row["pad_code"], row["paper_code"])
    trials = calibration.history(conn)
    packs = equipment.pack_geometry(conn)
    tried = {
        item["pack_code"]
        for item in conn.execute(
            "SELECT pack_code FROM placement_retests WHERE setup_id=%s", (row["id"],)
        ).fetchall()
    }
    tried.add(row["selected_pack"])
    estimates = {pack["pack_code"]: {"folds": [], "reasons": []} for pack in packs}

    for held_series, training in leave_one_series_out_folds(trials):
        try:
            model, _meta = robust_fit.fit(training)
        except robust_fit.TrialCoverage:
            # One un-estimable fold disqualifies every remaining candidate.
            for pack in packs:
                code = pack["pack_code"]
                if code in tried:
                    continue
                estimates[code]["reasons"].append(f"fold_series_{held_series}_unestimable")
            continue
        ranges = placement_rules.wind_dial_ranges(training)
        for pack in packs:
            code = pack["pack_code"]
            if code in tried:
                continue
            entry = estimates[code]
            hard = placement_rules.hard_exclusions(placement, pack, row["wind_dial"], ranges)
            if hard:
                entry["reasons"].extend(f"fold_series_{held_series}:{reason}" for reason in hard)
                continue
            slippage = robust_fit.forecast(
                model, {**placement, **pack, "wind_dial": row["wind_dial"]}
            )
            entry["folds"].append(slippage)
            if slippage > row["slip_limit_mm"]:
                entry["reasons"].append(f"fold_series_{held_series}:predicted_slippage_exceeds_limit")

    candidates = []
    evaluated = []
    for pack in packs:
        code = pack["pack_code"]
        entry = estimates[code]
        worst = max(entry["folds"]) if entry["folds"] else None
        if worst is None and not entry["reasons"]:
            entry["reasons"] = ["no_fold_produced_an_estimate"]
        record = {
            "pack_code": code,
            "already_tried": code in tried,
            "fold_estimates_mm": entry["folds"],
            "worst_estimate_mm": worst,
            "reasons": entry["reasons"],
        }
        evaluated.append(record)
        if not record["already_tried"] and not record["reasons"]:
            candidates.append(record)
    candidates.sort(key=lambda item: (item["worst_estimate_mm"], item["pack_code"]))
    evaluated.sort(key=lambda item: item["pack_code"])
    return candidates, evaluated
