-- Pack substitution after a physical mock retest fails.
-- A failed retest stays on the original setup (原单换夹): readings and paper
-- marks remain attributed to the pack that actually produced them, while the
-- setup moves through clip-pack swaps instead of being re-created.

-- Retest history becomes one row per (setup, pack): the same setup can hold
-- several packs over its life, and each pack keeps its own readings and marks.
-- 1) detach the reading rows from the old composite primary key first
ALTER TABLE retest_readings DROP CONSTRAINT retest_readings_setup_id_fkey;
ALTER TABLE retest_readings ADD COLUMN retest_id bigint;

-- 2) give placement_retests a surrogate key and remember which pack was tested
ALTER TABLE placement_retests DROP CONSTRAINT placement_retests_pkey;
ALTER TABLE placement_retests
    ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY;
ALTER TABLE placement_retests ADD CONSTRAINT placement_retests_pkey PRIMARY KEY (id);
ALTER TABLE placement_retests ADD COLUMN pack_code text;
UPDATE placement_retests r SET pack_code = s.selected_pack
FROM clip_setups s WHERE s.id = r.setup_id;
ALTER TABLE placement_retests ALTER COLUMN pack_code SET NOT NULL;
ALTER TABLE placement_retests
    ADD CONSTRAINT placement_retests_pack_fkey
    FOREIGN KEY (setup_id, pack_code) REFERENCES pack_forecasts(setup_id, pack_code);
ALTER TABLE placement_retests
    ADD CONSTRAINT placement_retests_one_open_retest_per_pack UNIQUE (setup_id, pack_code);

-- 3) point the reading rows at the retest row that owns their pack
UPDATE retest_readings m SET retest_id = r.id
FROM placement_retests r WHERE r.setup_id = m.setup_id;
ALTER TABLE retest_readings ALTER COLUMN retest_id SET NOT NULL;
ALTER TABLE retest_readings
    ADD CONSTRAINT retest_readings_retest_fkey
    FOREIGN KEY (retest_id) REFERENCES placement_retests(id) ON DELETE CASCADE;
-- readings now belong to a specific retest row; the old composite key used
-- setup_id, which must become nullable once retests can be per-pack
ALTER TABLE retest_readings DROP CONSTRAINT retest_readings_pkey;
ALTER TABLE retest_readings ALTER COLUMN setup_id DROP NOT NULL;
ALTER TABLE retest_readings
    ADD CONSTRAINT retest_readings_pkey PRIMARY KEY (retest_id, replicate);

-- Re-evaluation snapshots for every swap attempt, including failed ones, so
-- leave-one-series-out evidence is preserved even when no substitute qualifies.
CREATE TABLE pack_swap_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    setup_id bigint NOT NULL REFERENCES clip_setups,
    triggering_retest_id bigint REFERENCES placement_retests(id),
    requested_by bigint NOT NULL REFERENCES users,
    chosen_pack_code text REFERENCES clip_packs,
    evaluated jsonb NOT NULL,
    completed boolean NOT NULL DEFAULT true,
    reason text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX pack_swap_attempts_by_setup ON pack_swap_attempts(setup_id, id);

-- New state: the old pack is released and the setup waits for a qualifying
-- substitute (either none passed re-estimation or none had stock). While it
-- waits there is no selected pack, so the original selected_pack check is
-- rewritten to allow nulls in awaiting_swap.
ALTER TABLE clip_setups DROP CONSTRAINT clip_setups_state_check;
ALTER TABLE clip_setups ADD CONSTRAINT clip_setups_state_check CHECK (state IN (
    'queued','shortlist','blocked','held','awaiting_signoff','retest_rejected',
    'awaiting_swap','signed','issued','returned'
));
-- The original unnamed check gets an auto-generated name; drop whichever exists.
ALTER TABLE clip_setups DROP CONSTRAINT IF EXISTS clip_setups_check;
ALTER TABLE clip_setups DROP CONSTRAINT IF EXISTS clip_setups_check1;
ALTER TABLE clip_setups ADD CONSTRAINT clip_setups_pack_state_check CHECK (
    state IN ('queued','shortlist','blocked','awaiting_swap') OR selected_pack IS NOT NULL
);
ALTER TABLE clip_setups ADD COLUMN swap_blocked_reason text;
ALTER TABLE clip_setups ADD CONSTRAINT clip_setups_swap_reason_check
    CHECK (swap_blocked_reason IS NULL OR state = 'awaiting_swap');

-- A swap can reserve the same bin again for the same setup; allocation rows
-- become a history of hold generations instead of one row per (setup, bin).
ALTER TABLE setup_allocations DROP CONSTRAINT setup_allocations_pkey;
ALTER TABLE setup_allocations
    ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY;
