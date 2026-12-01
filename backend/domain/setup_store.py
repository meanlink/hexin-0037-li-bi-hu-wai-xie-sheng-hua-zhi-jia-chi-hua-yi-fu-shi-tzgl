from core.errors import DomainError


def setup(conn, setup_id, *, lock=False):
    query = "SELECT * FROM clip_setups WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (setup_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Drawing board setup not found")
    return row


def detail(conn, setup_id):
    row = conn.execute(
        """SELECT s.*,
                  COALESCE((SELECT jsonb_agg(to_jsonb(f)-'setup_id' ORDER BY f.slippage_mm NULLS LAST, f.pack_code)
                            FROM pack_forecasts f WHERE f.setup_id=s.id),'[]'::jsonb) AS forecasts,
                  COALESCE((SELECT jsonb_agg(to_jsonb(a)-'setup_id' ORDER BY a.bin_code)
                            FROM setup_allocations a WHERE a.setup_id=s.id),'[]'::jsonb) AS allocations,
                  (SELECT to_jsonb(r)-'setup_id' || jsonb_build_object(
                      'readings_mm', ARRAY(SELECT m.slip_mm FROM retest_readings m
                                           WHERE m.retest_id=r.id ORDER BY replicate))
                   FROM placement_retests r
                   WHERE r.setup_id=s.id AND r.pack_code=s.selected_pack
                   ORDER BY r.id DESC LIMIT 1) AS retest,
                  COALESCE((SELECT jsonb_agg(history ORDER BY history->>'id')
                            FROM (
                                SELECT to_jsonb(r)-'setup_id' || jsonb_build_object(
                                    'readings_mm', ARRAY(SELECT m.slip_mm FROM retest_readings m
                                                         WHERE m.retest_id=r.id ORDER BY replicate)
                                ) AS history
                                FROM placement_retests r WHERE r.setup_id=s.id
                            ) AS per_pack),'[]'::jsonb) AS retests,
                  COALESCE((SELECT jsonb_agg(to_jsonb(a)-'setup_id' ORDER BY a.id)
                            FROM pack_swap_attempts a WHERE a.setup_id=s.id),'[]'::jsonb) AS swap_attempts
           FROM clip_setups s WHERE s.id=%s""", (setup_id,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Drawing board setup not found")
    return row


def browse(conn, state):
    if state:
        return conn.execute(
            "SELECT * FROM clip_setups WHERE state=%s ORDER BY id DESC LIMIT 100", (state,),
        ).fetchall()
    return conn.execute("SELECT * FROM clip_setups ORDER BY id DESC LIMIT 100").fetchall()
