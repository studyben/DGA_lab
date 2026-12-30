"""Multiple immutable, filename-addressed PDF originals per laboratory batch."""
from alembic import op

revision = '0037_import_pdf'
down_revision = '0036_lab_import_mappings'
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE lab_import_files
          DROP CONSTRAINT lab_import_files_role_check,
          DROP CONSTRAINT lab_import_files_byte_size_check,
          ADD CONSTRAINT lab_import_files_role_check CHECK(role IN ('WORKBOOK','SAMPLES','TESTS','PDF')),
          ADD CONSTRAINT lab_import_files_byte_size_check CHECK(
            byte_size BETWEEN 1 AND CASE WHEN role='PDF' THEN 20000000 ELSE 10485760 END
            AND (role <> 'PDF' OR content_type='application/pdf'));
        DROP INDEX lab_import_files_active_role;
        CREATE UNIQUE INDEX lab_import_files_active_role ON lab_import_files(batch_id,role)
          WHERE active AND role <> 'PDF';
        CREATE UNIQUE INDEX lab_import_pdf_name ON lab_import_files(batch_id,filename COLLATE "C")
          WHERE role='PDF';
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM lab_import_files WHERE role='PDF') THEN
                RAISE EXCEPTION 'Retained PDF originals require forward recovery';
            END IF;
        END $$;
        DROP INDEX lab_import_pdf_name;
        DROP INDEX lab_import_files_active_role;
        CREATE UNIQUE INDEX lab_import_files_active_role ON lab_import_files(batch_id,role) WHERE active;
        ALTER TABLE lab_import_files
          DROP CONSTRAINT lab_import_files_role_check,
          DROP CONSTRAINT lab_import_files_byte_size_check,
          ADD CONSTRAINT lab_import_files_role_check CHECK(role IN ('WORKBOOK','SAMPLES','TESTS')),
          ADD CONSTRAINT lab_import_files_byte_size_check CHECK(byte_size BETWEEN 1 AND 10485760);
    """)
