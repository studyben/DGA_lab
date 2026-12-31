"""Keep civil dates distinct from exact instants. No legacy rewrite."""
from alembic import op

revision = '0038_business_dates'
down_revision = '0037_import_pdf'

TABLES = [('oil_samples','sampled'), ('laboratory_tests','measured'),
          ('laboratory_finalization_facts','sampled')]


def upgrade():
    for table, key in TABLES:
        op.execute(f"""ALTER TABLE {table} ADD COLUMN {key}_date date,
            ALTER COLUMN {key}_at DROP NOT NULL,
            ADD CONSTRAINT {table}_time_choice CHECK (num_nonnulls({key}_at,{key}_date)=1)""")


def downgrade():
    for table, key in TABLES:
        op.execute(f"""ALTER TABLE {table} ALTER COLUMN {key}_at SET NOT NULL,
            DROP CONSTRAINT {table}_time_choice, DROP COLUMN {key}_date""")
