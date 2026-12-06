-- Scoped idempotent writes opt into a stable CIAR replay key in JSONB metadata.
-- Legacy records stay outside the unique index and retain their physical identity.
CREATE UNIQUE INDEX IF NOT EXISTS idx_working_memory_ciar_replay_identity
ON working_memory (session_id, (metadata->>'ciar_replay_key'))
WHERE metadata ? 'ciar_replay_key';
