-- Temporary access for canonical baseline creation, not normal runtime.
-- Run with psql -X -v ON_ERROR_STOP=1 -v target_db=<approved database>.
\if :{?target_db}
\else
  \quit 3
\endif
SELECT current_database() = :'target_db' AS correct_target \gset
\if :correct_target
\else
  \quit 3
\endif
BEGIN;
GRANT CREATE ON DATABASE :"target_db" TO py07_owner;
GRANT USAGE, CREATE ON SCHEMA public TO py07_owner;
GRANT REFERENCES (dispute_id) ON public.dispute_case TO py07_owner;
GRANT REFERENCES (dispute_claim_id, dispute_id) ON public.dispute_claim TO py07_owner;
GRANT REFERENCES (line_item_id, dispute_id) ON public.dispute_line_item TO py07_owner;
-- NOINHERIT: the approved migration operator must explicitly SET ROLE py07_owner.
GRANT py07_owner TO py07_migrator;
COMMIT;
