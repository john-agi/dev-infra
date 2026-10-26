#!/usr/bin/env python3
"""Preserve and recover a sealed app baseline without accessing Android devices."""
import argparse
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile

CATALOG = Path(__file__).resolve().with_name('baseline-artifact.json')
DEFAULT_OUTPUT = Path.home() / '.local/state/redroid-fleet/app-baseline'
FLOOR = 3 * 1024**3
CHUNK = 1024**3
SEALS = ('manifest.json', 'baseline-release.json', 'seals/v1-final.json',
         'seals/v1-evidence.sha256', 'golden/images/v1/manifest.json')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def relative(name):
    p = PurePosixPath(name)
    if not name or p.is_absolute() or '..' in p.parts or str(p) != name or name == '.':
        raise ValueError(f'Unsafe package path: {name!r}')
    return p


def inside(root, name):
    p = root / relative(name)
    if not p.resolve().is_relative_to(root.resolve()):
        raise ValueError(f'Path escapes package: {name}')
    return p


def file_record(path):
    return {'bytes': path.stat().st_size, 'sha256': digest(path)}


def match_file(path, record):
    if path.is_symlink() or not path.is_file() or file_record(path) != record:
        raise ValueError(f'File size/hash mismatch: {path}')


def verify(root, catalog=None):
    root = root.resolve()
    if catalog:
        for name, expected in catalog['seals'].items():
            match_file(inside(root, name), expected)
    inputs = json.loads((root / 'seals/v1-final.json').read_text())
    encoded = json.dumps(inputs['files'], sort_keys=True, separators=(',', ':')).encode()
    if hashlib.sha256(encoded).hexdigest() != inputs['content_digest_sha256']:
        raise ValueError('Input seal content digest mismatch')
    for name, record in inputs['files'].items():
        path = inside(root, name)
        if record.get('type') == 'symlink':
            if not path.is_symlink() or os.readlink(path) != record['target']:
                raise ValueError(f'Symlink mismatch: {name}')
            if hashlib.sha256(record['target'].encode()).hexdigest() != record['sha256']:
                raise ValueError(f'Symlink digest mismatch: {name}')
        else:
            match_file(path, {'bytes': record['size'], 'sha256': record['sha256']})
    evidence = (root / 'seals/v1-evidence.sha256').read_text().splitlines()
    for line in evidence:
        if not re.fullmatch(r'[a-f0-9]{64}  .+', line):
            raise ValueError('Malformed evidence checksum line')
        path = inside(root, line[66:])
        if not path.is_file() or digest(path) != line[:64]:
            raise ValueError(f'Evidence hash mismatch: {line[66:]}')
    return {'status': 'pass', 'input_files': len(inputs['files']),
            'evidence_files': len(evidence), 'package': str(root)}


def scan(root):
    entries, omitted = {}, []
    for parent, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(dirs + names):
            p = Path(parent) / name
            key = p.relative_to(root).as_posix()
            s = p.lstat()
            row = {'mode': stat.S_IMODE(s.st_mode) & 0o777, 'mtime_ns': s.st_mtime_ns}
            if stat.S_ISREG(s.st_mode):
                row.update(kind='file', **file_record(p))
            elif stat.S_ISDIR(s.st_mode):
                row.update(kind='directory')
            elif stat.S_ISLNK(s.st_mode):
                target = os.readlink(p)
                if Path(target).is_absolute() or not p.resolve().is_relative_to(root):
                    omitted.append({'path': key, 'kind': 'symlink', 'target': target,
                                    'reason': 'Nonportable negative-control symlink'})
                    continue
                row.update(kind='symlink', target=target)
            else:
                omitted.append({'path': key, 'mode': s.st_mode,
                                'reason': 'Special node; stored as metadata, never opened'})
                continue
            entries[key] = row
    return dict(sorted(entries.items())), sorted(omitted, key=lambda row: row['path'])


def pack(source, output, repo, release):
    source = source.resolve()
    output = output.resolve()
    if output.is_relative_to(source):
        raise ValueError('Archive output must be outside the source package')
    verify(source)
    output.mkdir(parents=True, exist_ok=False)
    entries, omitted = scan(source)
    # Refuse to omit any original seal member, even if the archive policy rejects it.
    sealed = set(json.loads((source / 'seals/v1-final.json').read_text())['files'])
    sealed.update(line[66:] for line in (source / 'seals/v1-evidence.sha256').read_text().splitlines())
    if not sealed.issubset(entries):
        raise ValueError(f'Sealed files omitted: {sorted(sealed - entries.keys())}')
    inventory = {'schema_version': 1, 'entries': entries, 'omitted_nodes': omitted}
    inventory_path = output / 'package-inventory.json'
    inventory_text = json.dumps(inventory, indent=2) + '\n'
    raw_bytes = sum(row.get('bytes', 0) for row in entries.values())
    if shutil.disk_usage(output).free < raw_bytes * 2 + len(inventory_text.encode()) + FLOOR:
        raise RuntimeError('Insufficient disk space for archive, parts and 3 GiB reserve')
    inventory_path.write_text(inventory_text)
    archive = output / 'app-baseline.tar.gz'
    with archive.open('xb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0, compresslevel=1) as gz:
        with tarfile.open(fileobj=gz, mode='w|', format=tarfile.PAX_FORMAT) as tar:
            for name, row in entries.items():
                info = tarfile.TarInfo(name)
                info.mode = row['mode']
                info.mtime = row['mtime_ns'] / 1_000_000_000
                if row['kind'] == 'directory':
                    info.type = tarfile.DIRTYPE
                    tar.addfile(info)
                elif row['kind'] == 'symlink':
                    info.type = tarfile.SYMTYPE
                    info.linkname = row['target']
                    tar.addfile(info)
                else:
                    info.size = row['bytes']
                    with (source / name).open('rb') as content:
                        tar.addfile(info, content)
    return finish(source, output, repo, release)


def inspect_archive(archive, inventory):
    """Check the captured snapshot itself; unrelated new run files may appear later."""
    entries, seen = inventory['entries'], set()
    for name in entries:
        relative(name)
    with tarfile.open(archive, 'r|gz') as tar:
        for member in tar:
            name = member.name
            relative(name)
            if name not in entries or name in seen:
                raise ValueError(f'Unexpected/duplicate archived path: {name}')
            seen.add(name)
            row = entries[name]
            if member.mode != row['mode']:
                raise ValueError(f'Archived mode changed: {name}')
            if member.isdir() and row['kind'] == 'directory':
                continue
            if member.issym() and row['kind'] == 'symlink' and member.linkname == row['target']:
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))
                relative(target)
                continue
            if not member.isfile() or row['kind'] != 'file' or member.size != row['bytes']:
                raise ValueError(f'Archived type/size changed: {name}')
            h = hashlib.sha256()
            content = tar.extractfile(member)
            for block in iter(lambda: content.read(1024 * 1024), b''):
                h.update(block)
            if h.hexdigest() != row['sha256']:
                raise ValueError(f'File changed during archive capture: {name}')
    if seen != set(entries):
        raise ValueError('Archive has missing members')


def finish(source, output, repo, release):
    """Resume only a complete archive whose bytes match its original inventory."""
    source, output = source.resolve(), output.resolve()
    if (output / 'baseline-artifact.json').exists():
        raise FileExistsError('Existing artifact catalog is preserved')
    inventory_path = output / 'package-inventory.json'
    inventory = json.loads(inventory_path.read_text())
    entries, omitted = inventory['entries'], inventory['omitted_nodes']
    verify(source)
    for name in SEALS:
        match_file(source / name, {k: entries[name][k] for k in ('bytes', 'sha256')})
    sealed = set(json.loads((source / 'seals/v1-final.json').read_text())['files'])
    sealed.update(line[66:] for line in (source / 'seals/v1-evidence.sha256').read_text().splitlines())
    if not sealed.issubset(entries):
        raise ValueError('Captured archive omits original sealed members')
    archive = output / 'app-baseline.tar.gz'
    inspect_archive(archive, inventory)
    raw_bytes = sum(row.get('bytes', 0) for row in entries.values())
    if shutil.disk_usage(output).free < archive.stat().st_size + FLOOR:
        raise RuntimeError('Insufficient space for archive parts and 3 GiB reserve')
    parts = []
    with archive.open('rb') as stream:
        for index in range((archive.stat().st_size + CHUNK - 1) // CHUNK):
            path = output / f'app-baseline.tar.gz.part-{index:03d}'
            remaining = CHUNK
            with path.open('xb') as target:
                while remaining:
                    block = stream.read(min(remaining, 1024 * 1024))
                    if not block:
                        break
                    target.write(block)
                    remaining -= len(block)
            parts.append({'name': path.name, **file_record(path)})
    catalog = {'schema_version': 1, 'baseline_id': 'redroid-app-baseline-v1',
               'repository': repo, 'release': release,
               'archive': file_record(archive), 'parts': parts,
               'inventory': {'name': inventory_path.name, **file_record(inventory_path)},
               'unpacked_bytes': raw_bytes, 'entry_count': len(entries),
               'omitted_nodes': omitted,
               'seals': {name: file_record(source / name) for name in SEALS},
               'original_operator_path': str(source),
               'original_coordination_path': '/home/john-agi/dev/Android-App-Graph/.claude/worktrees/coord-57/.coord',
               'scope': 'Frozen setup package and regular-file history captured in package-inventory.json; subsequent live-run additions are outside this checkpoint. Not a current-device snapshot. Device14 later native handback did not renew private-state acceptance.'}
    (output / 'baseline-artifact.json').write_text(json.dumps(catalog, indent=2) + '\n')
    return catalog


def load_catalog(path):
    catalog = json.loads(path.read_text())
    if catalog['schema_version'] != 1:
        raise ValueError('Unsupported artifact catalog')
    if set(catalog['seals']) != set(SEALS):
        raise ValueError('Catalog must pin all required seal/manifest files')
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', catalog['repository']):
        raise ValueError('Invalid GitHub repository')
    if not re.fullmatch(r'[A-Za-z0-9][\w.-]*', catalog['release']):
        raise ValueError('Invalid release tag')
    names = []
    for row in [catalog['inventory'], *catalog['parts']]:
        if not re.fullmatch(r'[A-Za-z0-9][\w.-]*', row['name']):
            raise ValueError('Invalid asset name')
        names.append(row['name'])
    if len(names) != len(set(names)) or not catalog['parts']:
        raise ValueError('Duplicate/missing release assets')
    if sum(row['bytes'] for row in catalog['parts']) != catalog['archive']['bytes']:
        raise ValueError('Archive/part size mismatch')
    return catalog


def validate_inventory(inventory, catalog):
    if inventory['schema_version'] != 1 or len(inventory['entries']) != catalog['entry_count']:
        raise ValueError('Inventory schema/count mismatch')
    if sum(row.get('bytes', 0) for row in inventory['entries'].values()) != catalog['unpacked_bytes']:
        raise ValueError('Inventory unpacked size mismatch')
    for name, row in inventory['entries'].items():
        relative(name)
        if row['kind'] not in ('file', 'directory', 'symlink'):
            raise ValueError(f'Unsupported inventory node: {name}')


def download(catalog, record, cache):
    path = cache / record['name']
    expected = {k: record[k] for k in ('bytes', 'sha256')}
    if path.exists():
        match_file(path, expected)
        return path
    with tempfile.TemporaryDirectory(prefix='.download-', dir=cache) as staging:
        subprocess.run(['gh', 'release', 'download', catalog['release'], '--repo', catalog['repository'],
                        '--pattern', record['name'], '--dir', staging], check=True, timeout=1200)
        candidate = Path(staging) / record['name']
        match_file(candidate, expected)
        os.link(candidate, path)
    return path


def extract(archive, inventory, target):
    # Exclusive creation means a failed extraction cannot overwrite an existing package.
    target.mkdir(exist_ok=False)
    entries, seen, directories, links = inventory['entries'], set(), [], []
    for name in entries:
        relative(name)
    with tarfile.open(archive, 'r|gz') as tar:
        for member in tar:
            name = member.name
            relative(name)
            if name in seen or name not in entries:
                raise ValueError(f'Duplicate/unlisted archive member: {name}')
            seen.add(name)
            row = entries[name]
            path = inside(target, name)
            for parent in path.parents:
                if parent == target:
                    break
                if parent.is_symlink():
                    raise ValueError('Archive member has a symlink parent')
            path.parent.mkdir(parents=True, exist_ok=True)
            if member.isdir() and row['kind'] == 'directory':
                path.mkdir(exist_ok=True)
                directories.append((path, row['mode']))
            elif member.issym() and row['kind'] == 'symlink' and member.linkname == row['target']:
                if Path(member.linkname).is_absolute() or not (path.parent / member.linkname).resolve().is_relative_to(target.resolve()):
                    raise ValueError('Archive symlink escapes package')
                links.append((path, member.linkname))
            elif member.isfile() and row['kind'] == 'file' and member.size == row['bytes']:
                content = tar.extractfile(member)
                with path.open('xb') as output:
                    shutil.copyfileobj(content, output)
                match_file(path, {'bytes': row['bytes'], 'sha256': row['sha256']})
                path.chmod(row['mode'] & 0o777)
            else:
                raise ValueError(f'Unexpected member type or size: {name}')
    if seen != set(entries):
        raise ValueError('Archive is missing inventory members')
    for path, link in links:
        path.symlink_to(link)
    # Validate again after all links exist; chained links cannot escape the root.
    for path, _ in links:
        inside(target, path.relative_to(target).as_posix())
    for path, mode in reversed(directories):
        path.chmod(mode & 0o777)


def fetch(catalog, target, cache):
    target, cache = target.absolute(), cache.absolute()
    if target.is_symlink():
        raise ValueError('Package destination cannot be a symlink')
    if target.exists():
        return verify(target, catalog)
    if cache.is_relative_to(target) or target.is_relative_to(cache):
        raise ValueError('Cache and package destination must be separate')
    cache.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    required = catalog['unpacked_bytes'] + 2 * catalog['archive']['bytes'] + FLOOR
    if shutil.disk_usage(cache).free < required or shutil.disk_usage(target.parent).free < catalog['unpacked_bytes'] + FLOOR:
        raise RuntimeError('Insufficient space for download/extraction and 3 GiB reserve')
    with (cache / 'fetch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        inventory_path = download(catalog, catalog['inventory'], cache)
        inventory = json.loads(inventory_path.read_text())
        validate_inventory(inventory, catalog)
        parts = [download(catalog, row, cache) for row in catalog['parts']]
        archive = cache / 'app-baseline.tar.gz'
        if not archive.exists():
            with tempfile.NamedTemporaryFile(prefix='.archive-', dir=cache, delete=False) as output:
                temporary = Path(output.name)
                for part in parts:
                    with part.open('rb') as source:
                        shutil.copyfileobj(source, output)
            match_file(temporary, catalog['archive'])
            os.link(temporary, archive)
            temporary.unlink()
        match_file(archive, catalog['archive'])
        extract(archive, inventory, target)
        return verify(target, catalog)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('fetch', 'verify'):
        sub = commands.add_parser(command)
        sub.add_argument('--catalog', type=Path, default=CATALOG)
        sub.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
        if command == 'fetch':
            sub.add_argument('--cache', type=Path, default=Path.home() / '.cache/redroid-baseline/v1-20261026')
    for command in ('pack', 'finish'):
        sub = commands.add_parser(command)
        sub.add_argument('--source', type=Path, default=DEFAULT_OUTPUT)
        sub.add_argument('--output', type=Path, required=True)
        sub.add_argument('--repo', default='john-agi/dev-infra')
        sub.add_argument('--release', required=True)
    args = parser.parse_args()
    if args.command in ('pack', 'finish'):
        operation = pack if args.command == 'pack' else finish
        result = operation(args.source, args.output, args.repo, args.release)
        print(json.dumps({'status': 'packed', 'parts': len(result['parts']), 'compressed_bytes': result['archive']['bytes'],
                          'unpacked_bytes': result['unpacked_bytes'], 'omitted_nodes': result['omitted_nodes']}))
    elif args.command == 'verify':
        print(json.dumps(verify(args.output, load_catalog(args.catalog))))
    else:
        print(json.dumps(fetch(load_catalog(args.catalog), args.output, args.cache)))


if __name__ == '__main__':
    main()
