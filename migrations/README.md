# Database Migrations

This directory contains SQL migration scripts for PostgreSQL schema changes.

## Migration Naming Convention

Format: `{number}_{description}.sql`

Example: `001_active_context.sql`

## Applying Migrations

```bash
# On a fresh database, with POSTGRES_URL supplied by the authorized launcher
for migration in migrations/[0-9][0-9][0-9]_*.sql; do
  psql -X -1 -v ON_ERROR_STOP=1 "$POSTGRES_URL" -f "$migration" || exit 1
done

# Verify tables created
psql "$POSTGRES_URL" -c "\dt"
```

## Current Migrations

- `001_active_context.sql` - L1/L2 memory tables (active_context, working_memory)
- `002_l2_tsvector_index.sql` - L2 full-text search index
- `003_add_memory_metrics.sql` - CIAR and access metrics for L2
- `004_add_working_memory_metadata.sql` - L2 provenance/project metadata column and project lookup index
- `005_ciar_replay_identity.sql` - scoped uniqueness for opt-in CIAR replay identities.
  Apply before admitting keyed CIAR writes. Unkeyed rows keep legacy identity.

## Upgrade from 001–004

Apply 005 before starting keyed writers. Older versions of 002 could finish
partially when psql continued past an invalid time-dependent index predicate.
On an existing schema with 001–004 installed, safely rerun the corrected 002
before 005 to restore the session/score index and any missing full-text DDL:

```bash
psql -X -1 -v ON_ERROR_STOP=1 "$POSTGRES_URL" -f migrations/002_l2_tsvector_index.sql &&
psql -X -1 -v ON_ERROR_STOP=1 "$POSTGRES_URL" -f migrations/005_ciar_replay_identity.sql
```

Index creation takes a table lock. Schedule upgrades for the database’s
maintenance policy. If 005 finds conflicting existing keys it aborts the
transaction; resolve the data conflict before enabling keyed writers.
