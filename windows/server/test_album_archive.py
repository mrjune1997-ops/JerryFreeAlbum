"""Colleague archives preserve editable data; legacy ZIP remains a separate path."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import zipfile

import pytest
from PIL import Image

from server import album_archive as A, branding, db, images, unpack


def picture(alpha=False):
    output = io.BytesIO()
    Image.new('RGBA' if alpha else 'RGB', (40, 30),
              (80, 110, 180, 35) if alpha else (80, 110, 180)).save(output, 'PNG')
    return output.getvalue()


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(images, 'IMAGES_DIR', tmp_path / 'source-images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', tmp_path / 'source-branding')
    source = db.connect(tmp_path / 'source.db')
    target = db.connect(tmp_path / 'target.db')
    with db.transaction(source):
        aid = db.create_album(source, '完整画册', 'CNY', 17.5)
        pid = db.create_product(source, aid, 'Y240', '带透明品牌图', 3600,
                                spec={'功率': '100W', '材质': 'Aluminum Alloy'})
        vid = db.create_variant(source, pid, 'H7', 4150, spec={'功率': '110W'})
        db.create_variant(source, pid, 'H1', None)
        db.create_variant(source, pid, 'H4', 4200, spec={})
        source.execute("UPDATE products SET price_override_cents=3999,lump_price_cents=9000,spec_json=? WHERE id=?",
                       ('{"原始备份": "不能改写"}', pid))
        source.execute("UPDATE product_variants SET price_override_cents=4567,spec_mode='overlay',spec_json=? WHERE id=?",
                       ('{unparseable legacy backup', vid))
        source.execute("UPDATE albums SET folder_path='X:/原机器/文件夹',packed_revision=revision,packed_at='2026-01-01' WHERE id=?", (aid,))
        for kind in ('cover', 'logo', 'custlogo'):
            info = branding.save(aid, kind + '.png', picture(True), kind)
            source.execute(f'UPDATE albums SET {kind}_stored=?,{kind}_filename=? WHERE id=?',
                           (info['stored'], kind + '.png', aid))
        for owner, variant in ((pid, None), (pid, vid), (None, None)):
            info = images.save(aid, '待认领或型号图.png', picture())
            db.add_image(source, aid, owner, info['filename'], info['stored'], info['ext'],
                         info['width'], info['height'], info['bytes'], variant_id=variant)
        db.create_profile(source, name='导出身份', company='源公司', bank_name='测试银行')
        sid = db.create_selection(source, aid, customer='测试客户')
        db.add_selection_item(source, sid, pid, vid, qty=3, unit_price_cents=6789)
        source.execute("INSERT INTO currency_changes(album_id,from_currency,to_currency,mode,affected,cleared,created_at) VALUES(?,'USD','CNY','keep',1,0,'2026-01-01')", (aid,))
    with db.transaction(target):
        existing = db.create_album(target, '本机原画册', 'USD', 0)
        db.create_product(target, existing, 'EXISTING', price_base_cents=12345)
        profile = db.create_profile(target, name='本机身份', company='本机公司')
    original = list(source.iterdump())
    package = Path(A.export_archive(source, aid, tmp_path / 'exports')['path'])
    assert list(source.iterdump()) == original
    data = A.collect(source, aid)
    resources = {name: A.resource_path(res).read_bytes() for name, res in A._resources(data).items()}
    monkeypatch.setattr(images, 'IMAGES_DIR', tmp_path / 'target-images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', tmp_path / 'target-branding')
    yield dict(source=source, target=target, aid=aid, pid=pid, vid=vid, sid=sid,
               package=package, data=data, resources=resources, tmp=tmp_path, profile=profile)
    source.close()
    target.close()


def assert_no_changes(s, operation, error=A.ArchiveError):
    conn = s['target']
    before = list(conn.iterdump())
    files = {p: p.read_bytes() for root in (images.IMAGES_DIR, branding.BRANDING_DIR)
             if root.exists() for p in root.rglob('*') if p.is_file()}
    with pytest.raises(error):
        operation()
    assert list(conn.iterdump()) == before
    after = {p: p.read_bytes() for root in (images.IMAGES_DIR, branding.BRANDING_DIR)
             if root.exists() for p in root.rglob('*') if p.is_file()}
    assert after == files


def rewritten(s, *, modify=None, entry=None, remove=None):
    with zipfile.ZipFile(s['package']) as z:
        contents = {i.filename: z.read(i.filename) for i in z.infolist()}
    manifest, data = A.read_archive(s['package'])
    if modify:
        modify(manifest, data)
        raw = A.encoded(data)
        contents['records.json'] = raw
        manifest['records'].update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    contents[A.MANIFEST] = A.encoded(manifest)
    if entry:
        contents.update(entry)
    if remove:
        contents.pop(remove)
    path = s['tmp'] / 'changed.zip'
    with zipfile.ZipFile(path, 'w') as z:
        for name, value in contents.items():
            z.writestr(name, value)
    return path


def test_roundtrip_all_tables_prices_raw_parameters_and_resources(sample):
    s, conn = sample, sample['target']
    result = unpack.unpack_file(conn, s['package'], name_override='同事副本')
    assert result['archiveFormat'] == A.FORMAT
    assert (result['products'], result['variants'], result['images'], result['images_missing']) == (1, 3, 3, 0)
    maps = result['idMap']
    for table in A.TABLES:
        for source_row in s['data'][table]:
            expected = deepcopy(source_row)
            if table in A.IDENTITIES:
                expected['id'] = maps[table][expected['id']]
            for field, parent in A.FOREIGN.get(table, {}).items():
                if expected[field] is not None:
                    expected[field] = maps[parent][expected[field]]
            if table == 'price_anchors':
                owner_table = 'products' if expected['owner_kind'] == 'product' else 'product_variants'
                expected['owner_id'] = maps[owner_table][expected['owner_id']]
            if table == 'albums':
                expected.update(name='同事副本', folder_path='', packed_revision=-1, packed_at=None)
            elif table == 'profiles':
                expected['is_default'] = 0
            elif table in ('products', 'product_variants'):
                expected['dirty'] = 1
            elif table == 'param_tag':
                expected['use_count'] = sum(r['tag_id'] == source_row['id'] for t in ('product_param', 'variant_param') for r in s['data'][t])
            if table in A.IDENTITIES:
                actual = dict(conn.execute(f'SELECT * FROM {table} WHERE id=?', (expected['id'],)).fetchone())
            else:
                owner = 'product_id' if table == 'product_param' else 'variant_id'
                actual = dict(conn.execute(f'SELECT * FROM {table} WHERE {owner}=? AND tag_id=?', (expected[owner], expected['tag_id'])).fetchone())
            assert actual == expected, table
    assert db.default_profile(conn)['id'] == s['profile']['id']
    assert db.default_profile(conn)['name'] == '本机身份'
    assert conn.execute("SELECT price_base_cents FROM products WHERE sku='EXISTING'").fetchone()[0] == 12345
    for member, resource in A._resources(s['data']).items():
        file = A.resource_path(resource, maps['albums'][resource[1]])
        assert file.read_bytes() == s['resources'][member]
        if member.endswith('.png'):
            assert Image.open(file).getpixel((0, 0))[3] == 35
    # Identical tags are reused automatically on the next import, not renamed.
    count = conn.execute('SELECT COUNT(*) FROM param_tag').fetchone()[0]
    again = A.restore_archive(conn, s['package'])
    assert again['album_id'] != result['album_id']
    assert not again['tagRenames']
    assert conn.execute('SELECT COUNT(*) FROM param_tag').fetchone()[0] == count


def local_conflict(s, *, compatible=True):
    tag = s['data']['param_tag'][0]
    conn = s['target']
    with db.transaction(conn):
        row = dict(tag, id='local_tag', group_id='本机分组', unit=tag['unit'] if compatible else 'V')
        A._insert(conn, 'param_tag', row)
    return tag['id']


@pytest.mark.parametrize('choice', ['separate', 'local:local_tag'])
def test_tag_conflicts_require_choice_before_any_write(sample, choice):
    s, conn = sample, sample['target']
    tid = local_conflict(s)
    before = list(conn.iterdump())
    with pytest.raises(A.TagConflicts) as exc:
        A.restore_archive(conn, s['package'])
    assert list(conn.iterdump()) == before
    assert exc.value.conflicts[0]['localChoices'] == [{'id': 'local_tag', 'name': s['data']['param_tag'][0]['name']}]
    result = A.restore_archive(conn, s['package'], resolutions={tid: choice}, expected_fingerprint=exc.value.fingerprint)
    mapped = result['idMap']['param_tag'][tid]
    if choice == 'separate':
        assert mapped != 'local_tag'
        assert result['tagRenames']
        assert 'TAG_RENAMES' in {w['code'] for w in result['warnings']}
    else:
        assert mapped == 'local_tag'
    assert conn.execute("SELECT group_id FROM param_tag WHERE id='local_tag'").fetchone()[0] == '本机分组'


def test_incompatible_units_cannot_be_reused(sample):
    s = sample
    tid = local_conflict(s, compatible=False)
    with pytest.raises(A.TagConflicts) as exc:
        A.restore_archive(s['target'], s['package'])
    assert not exc.value.conflicts[0]['localChoices']
    assert_no_changes(s, lambda: A.restore_archive(s['target'], s['package'], resolutions={tid: 'local:local_tag'}, expected_fingerprint=exc.value.fingerprint))


@pytest.mark.parametrize('choice', [None, '', 'invalid'])
def test_bad_or_stale_tag_choices_do_not_write(sample, choice):
    s = sample
    tid = local_conflict(s)
    with pytest.raises(A.TagConflicts) as exc:
        A.restore_archive(s['target'], s['package'])
    assert_no_changes(s, lambda: A.restore_archive(s['target'], s['package'], resolutions={tid: choice}, expected_fingerprint=exc.value.fingerprint))
    with db.transaction(s['target']):
        s['target'].execute("UPDATE param_tag SET sort_order=55 WHERE id='local_tag'")
    assert_no_changes(s, lambda: A.restore_archive(s['target'], s['package'], resolutions={tid: 'separate'}, expected_fingerprint=exc.value.fingerprint))


@pytest.mark.parametrize('damage', ['hash', 'resource', 'missing', 'slip', 'unknown', 'future', 'duplicate-id', 'bad-type', 'missing-foreign', 'wrong-owner', 'counts', 'bad-aliases'])
def test_broken_archive_rejected_without_writing(sample, damage):
    s = sample
    member = next(iter(s['resources']))
    if damage == 'hash':
        path = rewritten(s, entry={'records.json': b'{}'})
    elif damage == 'resource':
        path = rewritten(s, entry={member: b'broken'})
    elif damage == 'missing':
        path = rewritten(s, remove=member)
    elif damage == 'slip':
        path = rewritten(s, entry={'../outside.txt': b'no'})
    else:
        def modify(m, d):
            if damage == 'unknown': d['products'][0]['unknown_column'] = 'no'
            if damage == 'future': m['databaseSchema'] = db.SCHEMA_VERSION + 1
            if damage == 'duplicate-id':
                d['products'].append(deepcopy(d['products'][0])); m['counts']['products'] += 1
            if damage == 'bad-type': d['products'][0]['price_base_cents'] = True
            if damage == 'missing-foreign': d['products'][0]['album_id'] = 999999
            if damage == 'wrong-owner': d['images'][0]['product_id'] = None; d['images'][0]['variant_id'] = s['vid']
            if damage == 'counts': m['counts']['products'] = 99
            if damage == 'bad-aliases': d['param_tag'][0]['aliases'] = '{}'
        path = rewritten(s, modify=modify)
    assert_no_changes(s, lambda: unpack.unpack_file(s['target'], path))


def test_duplicate_zip_member_and_size_limits(sample, monkeypatch):
    path = rewritten(sample)
    with zipfile.ZipFile(path, 'a') as z:
        with pytest.warns(UserWarning): z.writestr('records.json', b'{}')
    assert_no_changes(sample, lambda: A.restore_archive(sample['target'], path))
    monkeypatch.setattr(A, 'MAX_MEMBER', 1)
    assert_no_changes(sample, lambda: A.restore_archive(sample['target'], sample['package']))


def test_resource_write_failure_rolls_back_and_preserves_existing_files(sample, monkeypatch):
    s = sample
    existing = images.IMAGES_DIR / '2' / 'existing.jpg'
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b'keep')
    original = A._copy_resource
    calls = []
    def failing(*args):
        calls.append(args[1])
        if len(calls) == 2: raise OSError('simulated disk error')
        return original(*args)
    monkeypatch.setattr(A, '_copy_resource', failing)
    assert_no_changes(s, lambda: A.restore_archive(s['target'], s['package']))
    assert len(calls) == 2


def test_existing_destination_is_never_overwritten_or_deleted(sample):
    s = sample
    member, resource = next(iter(A._resources(s['data']).items()))
    existing = A.resource_path(resource, 2)
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b'preexisting file')
    assert_no_changes(s, lambda: A.restore_archive(s['target'], s['package']))
    assert existing.read_bytes() == b'preexisting file'


def test_export_missing_resource_fails_and_leaves_no_partial_package(sample, monkeypatch):
    s = sample
    monkeypatch.setattr(images, 'IMAGES_DIR', s['tmp'] / 'source-images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', s['tmp'] / 'source-branding')
    file = next(images.IMAGES_DIR.rglob('*_t.jpg'))
    file.unlink()
    output = s['tmp'] / 'failed-export'
    before = list(s['source'].iterdump())
    with pytest.raises(A.ArchiveError, match='缺少资源'):
        A.export_archive(s['source'], s['aid'], output)
    assert not list(output.iterdir())
    assert list(s['source'].iterdump()) == before


def test_dependencies_include_cycles_and_selection_source_albums(tmp_path, monkeypatch):
    monkeypatch.setattr(images, 'IMAGES_DIR', tmp_path / 'images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', tmp_path / 'branding')
    conn = db.connect(tmp_path / 'deps.db')
    try:
        with db.transaction(conn):
            aids = [db.create_album(conn, f'来源{i}', 'CNY', i) for i in range(3)]
            pids = [db.create_product(conn, aid, f'P{i}', price_base_cents=100) for i, aid in enumerate(aids)]
            # Existing historical rows can reference another album, including a cycle.
            for aid, pid in ((aids[0], pids[1]), (aids[1], pids[0])):
                conn.execute('INSERT INTO album_refs(album_id,product_id,created_at) VALUES(?,?,?)', (aid, pid, db._ts()))
            sid = db.create_selection(conn, aids[0])
            db.add_selection_item(conn, sid, pids[0])
            conn.execute('UPDATE selection_items SET product_id=? WHERE order_id=?', (pids[2], sid))
        result = A.export_archive(conn, aids[0], tmp_path / 'export')
        restored = A.restore_archive(conn, result['path'])
        assert len(restored['importedAlbums']) == 3
        assert len(restored['idMap']['album_refs']) == 2
        assert len(restored['idMap']['selection_items']) == 1
        assert conn.execute('PRAGMA foreign_key_check').fetchone() is None
        order = db.get_selection_row(conn, restored['idMap']['selection_orders'][sid])
        assert order['profile_id'] is not None  # An empty source must not acquire recipient identity.
        assert db.get_profile(conn, order['profile_id'])['name'] == ''
    finally:
        conn.close()


def test_empty_source_identity_never_becomes_target_default(tmp_path, monkeypatch):
    monkeypatch.setattr(images, 'IMAGES_DIR', tmp_path / 'images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', tmp_path / 'branding')
    source = db.connect(tmp_path / 'empty-identity.db')
    target = db.connect(tmp_path / 'local-identity.db')
    try:
        with db.transaction(source):
            aid = db.create_album(source, '空身份画册', 'CNY', 0)
            sid = db.create_selection(source, aid)
        with db.transaction(target):
            default = db.create_profile(target, name='本机收件人')
        package = A.export_archive(source, aid, tmp_path / 'exports')['path']
        result = A.restore_archive(target, package)
        order = db.get_selection_row(target, result['idMap']['selection_orders'][sid])
        assert order['profile_id'] != default['id']
        assert db.get_profile(target, order['profile_id'])['name'] == ''
        assert db.default_profile(target)['id'] == default['id']
        assert not source.execute('SELECT * FROM profiles').fetchall()
    finally:
        source.close()
        target.close()


def test_missing_quotation_identity_is_rejected(sample):
    def modify(m, d):
        d['selection_orders'][0]['profile_id'] = None
    path = rewritten(sample, modify=modify)
    assert_no_changes(sample, lambda: A.restore_archive(sample['target'], path))


def test_existing_empty_resource_directory_is_preserved_on_failure(sample, monkeypatch):
    existing = images.IMAGES_DIR / '2'
    existing.mkdir(parents=True)
    def fail(*args):
        raise OSError('simulated disk failure')
    monkeypatch.setattr(A, '_copy_resource', fail)
    assert_no_changes(sample, lambda: A.restore_archive(sample['target'], sample['package']))
    assert existing.is_dir()
