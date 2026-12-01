from core.errors import DomainError
from domain import placement_rules, setup_store, swaps
from domain.contracts import RetestIn


def record(conn, row, body: RetestIn, actor):
    if row["state"] != "held":
        raise DomainError(409, "Hold the selected pack before recording its physical mock retest")
    already = conn.execute(
        "SELECT 1 FROM placement_retests WHERE setup_id=%s AND pack_code=%s LIMIT 1",
        (row["id"], row["selected_pack"]),
    ).fetchone()
    if already is not None:
        raise DomainError(409, "This pack already has a retest on the setup; swap packs before retesting")
    decision = placement_rules.disposition(body.readings_mm, row["slip_limit_mm"], body.edge_mark)
    report = conn.execute(
        "INSERT INTO placement_retests(setup_id,pack_code,measured_by,disposition,edge_mark,inspection_note) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
        (row["id"], row["selected_pack"], actor, decision, body.edge_mark, body.note),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO retest_readings(retest_id,replicate,slip_mm) VALUES (%s,%s,%s)",
            [(report["id"], number, sample) for number, sample in enumerate(body.readings_mm, 1)],
        )
    if decision == "repeatable":
        conn.execute("UPDATE clip_setups SET state='awaiting_signoff' WHERE id=%s", (row["id"],))
        return setup_store.detail(conn, row["id"])
    # A physical failure stays on the original order: release this pack and try
    # a re-estimated substitute in the same transaction (两班一起落定).
    return swaps.attempt(conn, row, actor, triggering_retest_id=report["id"])


def sign(conn, row, note, actor):
    if row["state"] != "awaiting_signoff":
        raise DomainError(409, "Only a repeatable retest can receive signoff")
    # Signoff recognizes only a passing retest of the pack currently held.
    report = conn.execute(
        "SELECT id,measured_by FROM placement_retests "
        "WHERE setup_id=%s AND pack_code=%s AND disposition='repeatable' ORDER BY id DESC LIMIT 1",
        (row["id"], row["selected_pack"]),
    ).fetchone()
    if report is None:
        raise DomainError(409, "The current pack has no passing retest on record")
    if report["measured_by"] == actor:
        raise DomainError(409, "A different user must review the mock retest")
    conn.execute(
        "UPDATE placement_retests SET signed_by=%s,signed_at=now(),sign_note=%s WHERE id=%s",
        (actor, note, report["id"]),
    )
    conn.execute("UPDATE clip_setups SET state='signed' WHERE id=%s", (row["id"],))
    return setup_store.detail(conn, row["id"])
