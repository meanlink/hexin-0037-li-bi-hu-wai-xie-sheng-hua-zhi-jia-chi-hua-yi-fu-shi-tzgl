"""Atomic clip-pack swaps on the original setup order (原单换夹).

Releasing the failed pack and reserving its replacement settle in one
transaction: the old bins are released first, then component bins are locked
in availability order so two concurrent shifts cannot double-count stock.
Failed swaps still release the old pack and park the setup in awaiting_swap.
"""
from core.errors import DomainError
from domain import setup_store, stockroom, substitutes
from psycopg.types.json import Jsonb


def _component_bins(conn, pack_code):
    return conn.execute(
        "SELECT b.code,b.total_count-b.held_count AS available,c.quantity "
        "FROM clip_bins b JOIN clip_components c ON c.bin_code=b.code "
        "WHERE c.pack_code=%s ORDER BY b.code FOR UPDATE OF b", (pack_code,),
    ).fetchall()


def _reserve(conn, setup_id, pack_code):
    bins = _component_bins(conn, pack_code)
    if not bins:
        raise DomainError(404, "Clip pack is not registered")
    short = [entry["code"] for entry in bins if entry["available"] < entry["quantity"]]
    if short:
        raise DomainError(409, "Insufficient unheld clips: " + ", ".join(short))
    for entry in bins:
        conn.execute(
            "INSERT INTO setup_allocations(setup_id,bin_code,quantity) VALUES (%s,%s,%s)",
            (setup_id, entry["code"], entry["quantity"]),
        )
        conn.execute("UPDATE clip_bins SET held_count=held_count+%s WHERE code=%s",
                     (entry["quantity"], entry["code"]))


def attempt(conn, row, actor, triggering_retest_id=None):
    """Run one swap attempt for a setup whose current pack failed.

    The caller already holds the clip_setups row FOR UPDATE.
    """
    candidates, evaluated = substitutes.evaluate(conn, row)
    chosen = None
    reason = None

    # Release the failed pack first; retries never deduct stock twice because
    # reservation only happens after the old allocation rows are released.
    stockroom.release(conn, row["id"])

    for candidate in candidates:
        try:
            _reserve(conn, row["id"], candidate["pack_code"])
            chosen = candidate["pack_code"]
            break
        except DomainError:
            candidate["reasons"].append("insufficient_unheld_components")
            continue

    if chosen is None:
        reason = "no_substitute_with_stock" if candidates else "no_substitute_passed_loso_reestimation"
        conn.execute(
            "UPDATE clip_setups SET selected_pack=NULL,state='awaiting_swap',swap_blocked_reason=%s WHERE id=%s",
            (reason, row["id"]),
        )
    else:
        conn.execute(
            "UPDATE clip_setups SET selected_pack=%s,state='held',swap_blocked_reason=NULL WHERE id=%s",
            (chosen, row["id"]),
        )

    conn.execute(
        "INSERT INTO pack_swap_attempts(setup_id,triggering_retest_id,requested_by,chosen_pack_code,"
        "evaluated,completed,reason) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (row["id"], triggering_retest_id, actor, chosen, Jsonb(evaluated), chosen is not None, reason),
    )
    return setup_store.detail(conn, row["id"])
