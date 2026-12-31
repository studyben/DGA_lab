"""Several explicitly reviewed source keys may identify one bottle."""
from alembic import op

revision = '0039_source_links'
down_revision = '0038_business_dates'


def upgrade():
    op.execute("""
    ALTER TABLE laboratory_import_sample_sources DROP CONSTRAINT laboratory_import_sample_sources_oil_sample_id_key;
    CREATE INDEX lab_sample_links ON laboratory_import_sample_sources(oil_sample_id);
    ALTER TABLE laboratory_import_test_sources ADD COLUMN content_key text;
    CREATE TABLE lab_source_changes(
      id uuid PRIMARY KEY, batch_id uuid NOT NULL REFERENCES lab_import_batches(id),
      row_id uuid NOT NULL REFERENCES lab_import_rows(id), oil_sample_id uuid NOT NULL REFERENCES oil_samples(id),
      decision jsonb NOT NULL, actor_id uuid NOT NULL REFERENCES users(id), changed_at timestamptz NOT NULL);
    """)


def downgrade():
    op.execute("""
    DO $$ BEGIN IF EXISTS(SELECT FROM lab_source_changes) THEN RAISE EXCEPTION 'Retain source decisions'; END IF; END $$;
    DROP TABLE lab_source_changes;
    ALTER TABLE laboratory_import_test_sources DROP COLUMN content_key;
    DROP INDEX lab_sample_links;
    ALTER TABLE laboratory_import_sample_sources ADD UNIQUE(oil_sample_id);
    """)
