"""Separate publication history from the current testing status, per physical sample."""
from sqlalchemy import text


def progress(connection, batches):
    if not batches:
        return {}
    # Count distinct samples even if the same source was resubmitted or finalized later.
    rows = connection.execute(text("""
        WITH submitted AS (
            SELECT DISTINCT p.batch_id, s.id, s.testing_status,
                s.import_provenance->>'batch_id' = p.batch_id::text AS created_here
            FROM laboratory_import_publications p JOIN oil_samples s ON s.id=p.oil_sample_id
            WHERE p.batch_id=ANY(:ids)
        ), skips AS (
            SELECT o.batch_id, count(DISTINCT i->>'sample_id') AS skipped
            FROM lab_import_operations o, jsonb_array_elements(o.result->'items') i
            WHERE o.batch_id=ANY(:ids) AND o.state='COMPLETED' AND o.action='PUBLISH'
                AND i->>'outcome'='SKIPPED' GROUP BY o.batch_id
        ), pending AS (
            SELECT r.batch_id,count(*) AS pending FROM lab_import_rows r
            JOIN lab_import_batches b ON b.id=r.batch_id
            WHERE b.id=ANY(:ids) AND r.sheet='油样信息'
                AND r.parsed_values->>'_validation_job_id'=b.summary->>'last_job_id'
                AND NOT EXISTS (SELECT FROM laboratory_import_publications p
                    WHERE p.batch_id=r.batch_id AND p.row_id=r.id)
            GROUP BY r.batch_id
        )
        SELECT b.id,count(s.id) FILTER (WHERE s.created_here) AS created,
            count(s.id) FILTER (WHERE NOT s.created_here) AS referenced,
            count(s.id) FILTER (WHERE s.testing_status='OPEN') AS open,
            count(s.id) FILTER (WHERE s.testing_status='FINALIZED') AS finalized,
            coalesce(k.skipped,0) AS skipped,coalesce(p.pending,0) AS pending
        FROM lab_import_batches b LEFT JOIN submitted s ON b.id=s.batch_id
        LEFT JOIN skips k ON k.batch_id=b.id LEFT JOIN pending p ON p.batch_id=b.id
        WHERE b.id=ANY(:ids) GROUP BY b.id,k.skipped,p.pending
    """), dict(ids=batches)).mappings()
    return {str(r['id']): {k:v for k,v in r.items() if k!='id'} for r in rows}
