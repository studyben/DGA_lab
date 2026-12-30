"""PDF originals through the public laboratory import interface."""
from hashlib import sha256
from uuid import uuid4
import pytest

from dga.laboratory.public import LaboratoryError, LaboratoryConfiguration, MethodVersionInput
from tests.laboratory_import_fixtures import setup, receive, queued
from tests.test_laboratory_import_publication import preview, publish

PDF = b'%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n'


def upload(state, name='原始.pdf', data=PDF, **values):
    _, _, actor, imports, _, batch, *_ = state
    return imports.receive_file(actor, batch['id'], role='PDF', filename=name,
        content_type='application/pdf', content=data, idempotency_key=values.pop('key', str(uuid4())),
        **values)


def test_shared_supplement_recheck_partial_publication_and_private_evidence(database_url):
    state = setup(database_url)
    engine, _, actor, imports, files, batch, sample, test, _ = state
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE', report_filenames='["原始.pdf"]')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports, actor, batch, [sample, sample | dict(external_sample_id='B'),
        sample | dict(external_sample_id='C', report_filenames='')],
        [test, test | dict(external_sample_id='B'), test | dict(external_sample_id='C')])
    unused = upload(state, '原始.PDF')['file']
    queued(imports, actor, batch)
    assert imports.process_next('pdf')
    rows = imports.samples(actor, batch['id'])['items']
    assert not preview(imports, actor, batch, rows)['can_publish']
    assert rows[0]['parsed_values']['reports'][0]['state'] == 'DECLARED_NOT_PROVIDED'
    other = publish(imports, actor, batch, preview(imports, actor, batch, rows[2:]))['items'][0]
    key = str(uuid4())
    shared = upload(state, key=key)['file']
    assert upload(state, key=key)['file'] == shared
    assert upload(state)['file'] == shared
    assert len(files.objects) == 4
    assert not imports.get(actor, batch['id'])['validation_current']
    queued(imports, actor, batch)
    assert imports.process_next('pdf')
    rows = imports.samples(actor, batch['id'])['items']
    assert rows[0]['parsed_values']['reports'][0]['state'] == 'MATCHED'
    review = preview(imports, actor, batch, rows[:2], 'FINALIZE')
    result = publish(imports, actor, batch, review)
    assert len({r['barcode'] for r in result['items']}) == 2
    for row in result['items']:
        barcode = row['barcode']
        assert imports.published_original(actor, barcode, shared['id'])['content'] == PDF
        with pytest.raises(LaboratoryError, match='import_file_not_found'):
            imports.published_original(actor, barcode, unused['id'])
    with pytest.raises(LaboratoryError, match='import_file_not_found'):
        imports.published_original(actor, other['barcode'], shared['id'])
    engine.dispose()


def test_invalid_pdf_and_name_collision_never_overwrite(database_url):
    state = setup(database_url)
    engine, _, actor, imports, files, batch, *_ = state
    for filename, data, code in [('../bad.pdf', PDF, 'invalid_import_filename'),
                                 ('bad.pdf', b'not a PDF', 'invalid_pdf'),
                                 ('bad.pdf', b'x'*20_000_001, 'import_file_size')]:
        with pytest.raises(LaboratoryError, match=code):
            upload(state, filename, data)
    with pytest.raises(LaboratoryError, match='import_digest_mismatch'):
        upload(state, expected_sha256='0'*64)
    saved = upload(state, expected_sha256=sha256(PDF).hexdigest())
    with pytest.raises(LaboratoryError, match='pdf_name_conflict'):
        upload(state, data=PDF.replace(b'1.7', b'1.6'))
    assert len(files.objects) == 1
    assert imports.original(actor, batch['id'], saved['file']['id'])['content'] == PDF
    engine.dispose()


def test_import_method_requires_pdf_even_when_undeclared(database_url):
    state = setup(database_url)
    engine, _, actor, imports, _, batch, sample, test, method = state
    config = dict(method['configuration'], version_label='pdf-only', import_pdf_required=True)
    required = LaboratoryConfiguration(engine).create_method(actor, MethodVersionInput(**config))
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE')
    test.update(measured_at='2025-06-02T13:00:00Z', method_version_id=str(required['id']))
    receive(imports, actor, batch, [sample], [test])
    queued(imports, actor, batch)
    imports.process_next('pdf')
    rows = imports.samples(actor, batch['id'])['items']
    assert 'method_pdf_required' in preview(imports, actor, batch, rows)['items'][0]['errors']
    engine.dispose()


def test_pdf_inline_and_attachment_authorization_after_withdrawal(database_url):
    from fastapi.testclient import TestClient
    from dga.main import create_app
    from dga.shared.config import Settings
    from tests.test_sample_reception import CHANGED_PASSWORD
    from tests.test_laboratory_workbench import make_workbench

    state = setup(database_url)
    engine, identity, actor, imports, files, batch, sample, test, _ = state
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE', report_filenames='["原始.pdf"]')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports, actor, batch, [sample], [test])
    root = '/api/laboratory/imports'
    settings = Settings(database_url=database_url, cookie_secure=False, auth_allowed_origins='http://testserver')
    with TestClient(create_app(settings, file_store=files)) as client:
        origin = {'Origin':'http://testserver'}
        session = client.post('/api/auth/login', headers=origin,
            json=dict(username='reception-admin', password=CHANGED_PASSWORD)).json()
        url = root+'/'+batch['id']+'/files'
        params = dict(role='PDF', filename='原始.pdf')
        headers = origin | {'Content-Type':'application/pdf', 'Idempotency-Key':str(uuid4())}
        assert client.post(url, params=params, content=PDF, headers=headers).status_code == 403
        headers['X-CSRF-Token'] = session['csrf_token']
        response = client.post(url, params=params, content=PDF, headers=headers)
        assert response.status_code == 201
        file = response.json()['file']
        bad = headers | {'Idempotency-Key':str(uuid4())}
        rejected = client.post(url, params=params, content=PDF.replace(b'1.7', b'1.6'), headers=bad)
        assert rejected.status_code == 409 and rejected.json()['disposition'] == 'DURABLE_REJECTED'
        assert imports.operation(actor, bad['Idempotency-Key'])['state'] == 'REJECTED'
        queued(imports, actor, batch)
        assert imports.process_next('pdf')
        rows = imports.samples(actor, batch['id'])['items']
        result = publish(imports, actor, batch, preview(imports, actor, batch, rows, 'FINALIZE'))
        barcode = result['items'][0]['barcode']
        make_workbench(engine, files).withdraw_finalization(actor, barcode, 'Keep original evidence')
        path = root+'/published/'+barcode+'/files/'+file['id']
        for mode in ('inline', 'attachment'):
            response = client.get(path, params={'disposition': mode})
            assert response.content == PDF
            assert response.headers['content-type'] == 'application/pdf'
            assert response.headers['content-disposition'].startswith(mode+';')
            assert '%E5%8E%9F' in response.headers['content-disposition']
            assert response.headers['cache-control'] == 'private, no-store'
        assert 'object_key' not in client.get(root+'/published/'+barcode+'/sources').text
        client.cookies.clear()
        assert client.get(path).status_code == 401
    engine.dispose()


@pytest.mark.parametrize('database_url', ['head'], indirect=True)
def test_asset_summary_only_cannot_read_published_report(database_url):
    from sqlalchemy import text
    from tests.identity_seed import seed_legacy_user
    from tests.test_sample_reception import INITIAL_PASSWORD, CHANGED_PASSWORD
    from dga.shared.auth.public import IdentityError
    state = setup(database_url)
    engine, identity, actor, imports, _, batch, sample, test, _ = state
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE', report_filenames='["原始.pdf"]')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports, actor, batch, [sample], [test])
    file = upload(state)['file']
    queued(imports, actor, batch)
    assert imports.process_next('pdf')
    rows = imports.samples(actor, batch['id'])['items']
    barcode = publish(imports, actor, batch, preview(imports, actor, batch, rows))['items'][0]['barcode']
    # Only the isolated historical schema's synthetic role grants are changed.
    with engine.begin() as c:
        c.execute(text("""DELETE FROM role_permissions
            WHERE role_id=(SELECT id FROM roles WHERE role_code='field_engineer')
            AND permission_id<>(SELECT id FROM permissions WHERE permission_code='assets.read')"""))
    seed_legacy_user(database_url,'pdf-field','Only assets',INITIAL_PASSWORD,['field_engineer'])
    login = identity.login('pdf-field', INITIAL_PASSWORD)
    reader = identity.change_password(login.token, INITIAL_PASSWORD, CHANGED_PASSWORD).actor
    assert reader.permissions == {'assets.read'}
    with pytest.raises(IdentityError, match='permission_denied'):
        imports.published_original(reader, barcode, file['id'])
    with pytest.raises(IdentityError, match='permission_denied'):
        imports.published_sources(reader, barcode)
    engine.dispose()


def test_pdf_capacity_counts_reservations_and_replay(database_url):
    state = setup(database_url)
    for index in range(100):
        upload(state, f'{index}.pdf')
    assert upload(state, '99.pdf')['file']['state'] == 'RECEIVED'
    with pytest.raises(LaboratoryError, match='pdf_batch_limit'):
        upload(state, 'overflow.pdf')
    state[0].dispose()


def test_pdf_decimal_byte_boundary_allows_explicit_recheck(database_url):
    state = setup(database_url)
    engine, _, actor, imports, _, batch, sample, test, _ = state
    receive(imports, actor, batch, [sample], [test])
    data = PDF.replace(b'endobj', b' ' * (20_000_000-len(PDF)) + b'endobj')
    for index in range(10):
        upload(state, f'full-{index}.pdf', data)
    with pytest.raises(LaboratoryError, match='pdf_batch_limit'):
        upload(state, 'overflow.pdf')
    queued(imports, actor, batch)
    assert imports.process_next('pdf-limit')
    current = imports.get(actor, batch['id'])
    assert current['validation_current']
    assert len(current['summary']['unreferenced_pdfs']) == 10
    engine.dispose()


def test_pdf_lost_commit_and_corrupt_source_preserve_evidence(database_url):
    from contextlib import contextmanager
    state = setup(database_url)
    engine, _, actor, imports, files, batch, sample, test, _ = state
    sample.update(sampled_at='2025-06-01T12:00:00Z', sampling_context='SITE', report_filenames='["原始.pdf"]')
    test.update(measured_at='2025-06-02T13:00:00Z')
    receive(imports, actor, batch, [sample], [test])

    class LostAck:
        commits = 0

        @contextmanager
        def begin(self):
            with engine.begin() as connection:
                yield connection
            self.commits += 1
            if self.commits == 2:
                raise ConnectionError('receipt commit response lost')

    key = str(uuid4())
    imports.engine = LostAck()
    with pytest.raises(ConnectionError, match='response lost'):
        upload(state, key=key)
    imports.engine = engine
    result = imports.operation(actor, key)
    assert result['state'] == 'COMPLETED'
    assert upload(state, key=key)['operation'] == result
    assert len(files.objects) == 3
    queued(imports, actor, batch)
    assert imports.process_next('pdf')
    rows = imports.samples(actor, batch['id'])['items']
    review = preview(imports, actor, batch, rows)
    stored = next(k for k,v in files.objects.items() if v == PDF)
    files.objects[stored] = b'corrupt'
    with pytest.raises(LaboratoryError, match='import_original_integrity_failed'):
        publish(imports, actor, batch, review)
    assert imports.get(actor, batch['id'])['business_state'] == 'STAGED'
    files.objects[stored] = PDF
    published = publish(imports, actor, batch, review)
    assert published['items'][0]['outcome'] == 'IMPORTED'
    engine.dispose()
