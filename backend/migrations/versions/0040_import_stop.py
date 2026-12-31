"""Retain cancellation evidence without erasing publication progress."""
from alembic import op

revision = '0040_import_stop'
down_revision = '0039_source_links'


def upgrade():
    for table in ('asset_import_batches','lab_import_batches'):
        op.execute(f"""ALTER TABLE {table} ADD COLUMN cancel_reason varchar(1000),
            ADD COLUMN cancelled_at timestamptz, ADD COLUMN cancelled_by uuid REFERENCES users(id),
            ADD CHECK(num_nonnulls(cancel_reason,cancelled_at,cancelled_by) IN (0,3))""")
    op.execute("""
        ALTER TABLE asset_import_batches DROP CONSTRAINT asset_import_batches_state_check,
            ADD CHECK(state IN ('STAGED','VALIDATED','FAILED','PUBLISHED','CANCELLED'));
        ALTER TABLE lab_import_operations DROP CONSTRAINT lab_import_operations_action_check,
            ADD CHECK(action IN ('CREATE','RECEIVE','REVISE','VALIDATE','PUBLISH','CANCEL'));
        ALTER TABLE lab_import_batches DROP CONSTRAINT lab_import_batches_validation_state_check,
            ADD CHECK(validation_state IN ('NOT_REQUESTED','QUEUED','RUNNING','COMPLETE','FAILED','CANCELLED'));
    """)


def downgrade():
    op.execute("""
        ALTER TABLE asset_import_batches DROP CONSTRAINT asset_import_batches_state_check,
            ADD CHECK(state IN ('STAGED','VALIDATED','FAILED','PUBLISHED'));
        ALTER TABLE lab_import_operations DROP CONSTRAINT lab_import_operations_action_check,
            ADD CHECK(action IN ('CREATE','RECEIVE','REVISE','VALIDATE','PUBLISH'));
        ALTER TABLE lab_import_batches DROP CONSTRAINT lab_import_batches_validation_state_check,
            ADD CHECK(validation_state IN ('NOT_REQUESTED','QUEUED','RUNNING','COMPLETE','FAILED'));
    """)
    for table in ('asset_import_batches','lab_import_batches'):
        op.execute(f"ALTER TABLE {table} DROP COLUMN cancel_reason, DROP COLUMN cancelled_at, DROP COLUMN cancelled_by")
