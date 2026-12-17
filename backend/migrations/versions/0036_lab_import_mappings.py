"""Stable source mappings and publication evidence owned by laboratory."""
from alembic import op
revision = '0036_lab_import_mappings'
down_revision = '0035_lab_import_publication'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE lab_import_operations DROP CONSTRAINT lab_import_operations_action_check;
    ALTER TABLE lab_import_operations ADD CHECK(action IN('CREATE','RECEIVE','REVISE','VALIDATE','PUBLISH'));
    ALTER TABLE lab_import_batches DROP CONSTRAINT lab_import_batches_business_state_check;
    ALTER TABLE lab_import_batches ADD CHECK(business_state IN('STAGED','PARTIAL','COMPLETE'));
    CREATE TABLE laboratory_import_sample_sources(
      source_lab_id uuid NOT NULL REFERENCES laboratory_source_labs(id),external_sample_id varchar(160) NOT NULL,
      oil_sample_id uuid NOT NULL UNIQUE REFERENCES oil_samples(id),content_digest char(64) NOT NULL,
      created_at timestamptz NOT NULL,PRIMARY KEY(source_lab_id,external_sample_id));
    CREATE TABLE laboratory_import_test_sources(
      source_lab_id uuid NOT NULL,external_sample_id varchar(160) NOT NULL,external_test_id varchar(160) NOT NULL,
      test_id uuid NOT NULL UNIQUE REFERENCES laboratory_tests(id),PRIMARY KEY(source_lab_id,external_sample_id,external_test_id),
      FOREIGN KEY(source_lab_id,external_sample_id) REFERENCES laboratory_import_sample_sources(source_lab_id,external_sample_id));
    CREATE TABLE laboratory_import_publications(
      batch_id uuid NOT NULL REFERENCES lab_import_batches(id),row_id uuid NOT NULL REFERENCES lab_import_rows(id),
      oil_sample_id uuid NOT NULL REFERENCES oil_samples(id),source_evidence jsonb NOT NULL,
      published_by uuid NOT NULL REFERENCES users(id),published_at timestamptz NOT NULL,
      PRIMARY KEY(batch_id,row_id));
    """)


def downgrade():
    op.execute("""
    DO $$ BEGIN IF EXISTS(SELECT 1 FROM laboratory_import_sample_sources)
      OR EXISTS(SELECT 1 FROM lab_import_operations WHERE action='PUBLISH')
      THEN RAISE EXCEPTION 'Retained publication evidence requires forward recovery'; END IF; END $$;
    DROP TABLE laboratory_import_publications,laboratory_import_test_sources,laboratory_import_sample_sources;
    ALTER TABLE lab_import_operations DROP CONSTRAINT lab_import_operations_action_check;
    ALTER TABLE lab_import_operations ADD CHECK(action IN('CREATE','RECEIVE','REVISE','VALIDATE'));
    ALTER TABLE lab_import_batches DROP CONSTRAINT lab_import_batches_business_state_check;
    ALTER TABLE lab_import_batches ADD CHECK(business_state='STAGED');
    """)
