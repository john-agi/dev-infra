#!/usr/bin/env python3
"""Host-only artifact recovery checks; no credentials, network, ADB or Docker."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('baseline_artifacts', Path(__file__).resolve().parents[2] / 'templates/gcp-dev/redroid/baseline.py')
b = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(b)


def package(root):
    root.mkdir()
    files = {'manifest.json': b'{}', 'baseline-release.json': b'{}',
             'golden/images/v1/manifest.json': b'{}', 'golden/images/v1/data.tar': b'synthetic sealed cold archive',
             'README.md': b'Fixture recovery documentation'}
    records = {}
    for name, data in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        records[name] = {'type': 'file', 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    (root / 'seals').mkdir()
    encoded = json.dumps(records, sort_keys=True, separators=(',', ':')).encode()
    (root / 'seals/v1-final.json').write_text(json.dumps({'files': records, 'content_digest_sha256': hashlib.sha256(encoded).hexdigest()}))
    (root / 'evidence').mkdir()
    (root / 'evidence/native.json').write_text('native proof')
    (root / 'seals/v1-evidence.sha256').write_text(b.digest(root / 'evidence/native.json') + '  evidence/native.json\n')


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        package(self.source)

    def packed(self):
        out = self.root / 'packed'
        return b.pack(self.source, out, 'owner/private-repo', 'baseline-v1'), out

    def archive(self, members):
        p = self.root / 'test.tar.gz'
        with tarfile.open(p, 'w:gz') as tar:
            for info, data in members:
                tar.addfile(info, io.BytesIO(data) if data is not None else None)
        return p

    def test_full_pack_and_cached_restore_verify_both_seals(self):
        (self.source / 'history.txt').write_text('preserved unsealed history')
        catalog, out = self.packed()
        target = self.root / 'restored'
        with patch.object(b.subprocess, 'run', side_effect=AssertionError('No external processes expected')):
            result = b.fetch(catalog, target, out)
            self.assertEqual(result['status'], 'pass')
            self.assertEqual(b.fetch(catalog, target, out), result)
        self.assertEqual((target / 'history.txt').read_text(), 'preserved unsealed history')
        self.assertEqual(b.scan(self.source)[0].keys(), b.scan(target)[0].keys())

    def test_existing_modified_package_is_never_overwritten(self):
        catalog, out = self.packed()
        (self.source / 'README.md').write_text('preserve my modification')
        with patch.object(b, 'download', side_effect=AssertionError('No download')):
            with self.assertRaises(ValueError):
                b.fetch(catalog, self.source, out)
        self.assertEqual((self.source / 'README.md').read_text(), 'preserve my modification')

    def test_evidence_tamper_fails(self):
        (self.source / 'evidence/native.json').write_text('changed')
        with self.assertRaises(ValueError):
            b.verify(self.source)

    def test_input_seal_digest_tamper_fails(self):
        p = self.source / 'seals/v1-final.json'
        value = json.loads(p.read_text())
        value['files'].pop('README.md')
        p.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            b.verify(self.source)

    def test_special_negative_controls_are_metadata_only(self):
        (self.source / 'external-link').symlink_to('/data/example')
        os.mkfifo(self.source / 'control-fifo')
        catalog, out = self.packed()
        self.assertEqual(len(catalog['omitted_nodes']), 2)
        with tarfile.open(out / 'app-baseline.tar.gz') as tar:
            self.assertNotIn('external-link', tar.getnames())
            self.assertNotIn('control-fifo', tar.getnames())

    def test_internal_symlink_is_preserved(self):
        (self.source / 'doc-link').symlink_to('README.md')
        catalog, out = self.packed()
        b.fetch(catalog, self.root / 'restored', out)
        self.assertEqual(os.readlink(self.root / 'restored/doc-link'), 'README.md')

    def test_readonly_golden_modes_survive_recovery(self):
        (self.source / 'golden/images/v1/data.tar').chmod(0o444)
        catalog, out = self.packed()
        b.fetch(catalog, self.root / 'restored', out)
        self.assertEqual((self.root / 'restored/golden/images/v1/data.tar').stat().st_mode & 0o777, 0o444)

    def test_bad_cached_part_fails_before_destination_creation(self):
        catalog, out = self.packed()
        (out / catalog['parts'][0]['name']).write_text('corrupt')
        with self.assertRaises(ValueError):
            b.fetch(catalog, self.root / 'restored', out)
        self.assertFalse((self.root / 'restored').exists())

    def test_download_is_hash_checked_before_cache_publication(self):
        catalog, _ = self.packed()
        cache = self.root / 'cache'
        cache.mkdir()
        record = catalog['parts'][0]
        def corrupt(command, **kwargs):
            (Path(command[-1]) / record['name']).write_bytes(b'wrong')
        with patch.object(b.subprocess, 'run', side_effect=corrupt):
            with self.assertRaises(ValueError):
                b.download(catalog, record, cache)
        self.assertFalse((cache / record['name']).exists())

    def test_traversal_absolute_and_normalized_paths_are_rejected(self):
        for name in ('../outside', '/absolute', 'a/../b', './a', 'a//b'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                b.relative(name)

    def test_duplicate_archive_member_is_rejected(self):
        info = tarfile.TarInfo('a')
        info.size = 1
        archive = self.archive([(info, b'a'), (info, b'a')])
        inventory = {'entries': {'a': {'kind': 'file', 'bytes': 1, 'sha256': hashlib.sha256(b'a').hexdigest(), 'mode': 0o644}}}
        with self.assertRaises(ValueError):
            b.extract(archive, inventory, self.root / 'result')

    def test_absolute_symlink_and_hardlink_are_rejected(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(kind=kind):
                info = tarfile.TarInfo('link')
                info.type, info.linkname = kind, '/tmp/outside'
                archive = self.archive([(info, None)])
                with self.assertRaises(ValueError):
                    b.extract(archive, {'entries': {'link': {'kind': 'symlink', 'target': '/tmp/outside'}}}, self.root / str(kind))

    def test_unlisted_or_missing_members_are_rejected(self):
        info = tarfile.TarInfo('a')
        info.size = 1
        archive = self.archive([(info, b'a')])
        with self.assertRaises(ValueError):
            b.extract(archive, {'entries': {}}, self.root / 'unlisted')
        archive = self.archive([])
        with self.assertRaises(ValueError):
            b.extract(archive, {'entries': {'a': {'kind': 'file'}}}, self.root / 'missing')

    def test_extraction_cannot_replace_existing_directory(self):
        target = self.root / 'existing'
        target.mkdir()
        (target / 'work.txt').write_text('keep')
        with self.assertRaises(FileExistsError):
            b.extract(self.archive([]), {'entries': {}}, target)
        self.assertEqual((target / 'work.txt').read_text(), 'keep')

    def test_catalog_requires_seal_anchors_and_complete_parts(self):
        catalog, out = self.packed()
        path = out / 'baseline-artifact.json'
        self.assertEqual(b.load_catalog(path), catalog)
        catalog['seals'] = {}
        path.write_text(json.dumps(catalog))
        with self.assertRaises(ValueError):
            b.load_catalog(path)

    def test_inventory_count_and_bytes_must_agree(self):
        catalog, out = self.packed()
        inventory = json.loads((out / 'package-inventory.json').read_text())
        b.validate_inventory(inventory, catalog)
        inventory['entries'].pop('README.md')
        with self.assertRaises(ValueError):
            b.validate_inventory(inventory, catalog)

    def test_pack_space_guard_runs_before_writing_inventory_or_archive(self):
        out = self.root / 'packed'
        with patch.object(b.shutil, 'disk_usage', return_value=SimpleNamespace(free=b.FLOOR)):
            with self.assertRaises(RuntimeError):
                b.pack(self.source, out, 'owner/repo', 'v1')
        self.assertFalse((out / 'package-inventory.json').exists())
        self.assertFalse((out / 'app-baseline.tar.gz').exists())

    def test_fetch_space_guard_prevents_download_and_target_creation(self):
        catalog, out = self.packed()
        with patch.object(b.shutil, 'disk_usage', return_value=SimpleNamespace(free=b.FLOOR)), \
                patch.object(b, 'download', side_effect=AssertionError('No download expected')):
            with self.assertRaises(RuntimeError):
                b.fetch(catalog, self.root / 'restored', out)
        self.assertFalse((self.root / 'restored').exists())

    def test_archived_file_mutation_is_rejected(self):
        catalog, out = self.packed()
        inventory = json.loads((out / 'package-inventory.json').read_text())
        inventory['entries']['README.md']['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            b.inspect_archive(out / 'app-baseline.tar.gz', inventory)

    def test_later_unrelated_run_additions_do_not_change_the_checkpoint(self):
        catalog, out = self.packed()
        (self.source / 'new-run.json').write_text('separate task')
        inventory = json.loads((out / 'package-inventory.json').read_text())
        b.inspect_archive(out / 'app-baseline.tar.gz', inventory)
        self.assertNotIn('new-run.json', inventory['entries'])
        self.assertEqual(b.verify(self.source, catalog)['status'], 'pass')

    def test_finish_cannot_replace_a_completed_catalog(self):
        catalog, out = self.packed()
        original = (out / 'baseline-artifact.json').read_bytes()
        with self.assertRaises(FileExistsError):
            b.finish(self.source, out, 'owner/repo', 'v2')
        self.assertEqual((out / 'baseline-artifact.json').read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
