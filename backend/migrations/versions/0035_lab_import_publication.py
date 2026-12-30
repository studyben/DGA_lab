"""Formal bulk-source provenance and conditional physical receipt."""
from alembic import op
revision = '0035_lab_import_publication'
down_revision = '0034_lab_import_staging'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE oil_samples ADD COLUMN capture_channel varchar(8) NOT NULL DEFAULT 'MANUAL' CHECK(capture_channel IN('MANUAL','BULK'));
    ALTER TABLE oil_samples ADD COLUMN purpose varchar(12) NOT NULL DEFAULT 'DAILY' CHECK(purpose IN('DAILY','HISTORICAL'));
    ALTER TABLE oil_samples ADD COLUMN physical_received boolean NOT NULL DEFAULT true;
    ALTER TABLE oil_samples ADD COLUMN import_provenance jsonb;
    ALTER TABLE oil_samples ALTER COLUMN received_at DROP NOT NULL;
    ALTER TABLE oil_samples ADD CONSTRAINT oil_samples_receipt CHECK(
        (physical_received AND received_at IS NOT NULL) OR
        (NOT physical_received AND capture_channel='BULK' AND received_at IS NULL));
    ALTER TABLE oil_samples ADD CONSTRAINT oil_samples_source CHECK(
        (capture_channel='MANUAL' AND import_provenance IS NULL AND purpose='DAILY') OR
        (capture_channel='BULK' AND jsonb_typeof(import_provenance)='object') IS TRUE);
    ALTER TABLE laboratory_tests ALTER COLUMN analyst_user_id DROP NOT NULL;
    ALTER TABLE laboratory_tests ADD COLUMN source_evidence jsonb;
    ALTER TABLE laboratory_tests ADD CONSTRAINT laboratory_tests_responsibility CHECK(
        (analyst_user_id IS NOT NULL OR jsonb_typeof(source_evidence)='object') IS TRUE);
    ALTER TABLE laboratory_finalization_facts DROP CONSTRAINT laboratory_finalization_facts_snapshot_schema_version_check;
    ALTER TABLE laboratory_finalization_facts DROP CONSTRAINT laboratory_finalization_facts_check;
    ALTER TABLE laboratory_finalization_facts ADD CHECK(snapshot_schema_version IN(1,2,3));
    ALTER TABLE laboratory_finalization_facts ADD CONSTRAINT laboratory_finalization_facts_identity CHECK(
        snapshot_schema_version=1 OR (physical_asset_id IS NOT NULL
        AND jsonb_typeof(fact_snapshot)='object'
        AND fact_snapshot->>'schema_version'=snapshot_schema_version::text
        AND fact_snapshot->'sample'->>'oil_sample_id'=oil_sample_id::text
        AND fact_snapshot->'sample'->>'formal_asset_id'=physical_asset_id::text
        AND fact_snapshot->'finalization'->>'token'=finalization_token::text) IS TRUE);
    DELETE FROM role_permissions WHERE role_id=(SELECT id FROM roles WHERE role_code='analyst')
        AND permission_id=(SELECT id FROM permissions WHERE permission_code='laboratory.finalize');
    """)


def downgrade():
    op.execute("""
    DO $$ BEGIN
      IF EXISTS(SELECT 1 FROM oil_samples WHERE capture_channel='BULK')
        OR EXISTS(SELECT 1 FROM laboratory_finalization_facts WHERE snapshot_schema_version=3)
      THEN RAISE EXCEPTION 'Retained publication evidence requires forward recovery'; END IF;
    END $$;
    ALTER TABLE oil_samples DROP CONSTRAINT oil_samples_source, DROP CONSTRAINT oil_samples_receipt;
    ALTER TABLE oil_samples ALTER COLUMN received_at SET NOT NULL;
    ALTER TABLE oil_samples DROP COLUMN import_provenance, DROP COLUMN physical_received,
        DROP COLUMN purpose, DROP COLUMN capture_channel;
    ALTER TABLE laboratory_tests DROP CONSTRAINT laboratory_tests_responsibility;
    ALTER TABLE laboratory_tests ALTER COLUMN analyst_user_id SET NOT NULL;
    ALTER TABLE laboratory_tests DROP COLUMN source_evidence;
    ALTER TABLE laboratory_finalization_facts DROP CONSTRAINT laboratory_finalization_facts_identity;
    ALTER TABLE laboratory_finalization_facts DROP CONSTRAINT laboratory_finalization_facts_snapshot_schema_version_check;
    ALTER TABLE laboratory_finalization_facts ADD CHECK(snapshot_schema_version IN(1,2));
    ALTER TABLE laboratory_finalization_facts ADD CONSTRAINT laboratory_finalization_facts_check CHECK(
        snapshot_schema_version=1 OR (physical_asset_id IS NOT NULL
        AND jsonb_typeof(fact_snapshot)='object'
        AND fact_snapshot->'schema_version'='2'::jsonb
        AND fact_snapshot->'sample'->>'oil_sample_id'=oil_sample_id::text
        AND fact_snapshot->'sample'->>'formal_asset_id'=physical_asset_id::text
        AND fact_snapshot->'finalization'->>'token'=finalization_token::text) IS TRUE);
    INSERT INTO role_permissions(role_id,permission_id)
        SELECT r.id,p.id FROM roles r,permissions p WHERE r.role_code='analyst' AND p.permission_code='laboratory.finalize'
        ON CONFLICT DO NOTHING;
    """)
