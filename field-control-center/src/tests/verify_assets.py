"""Check extracted Control Center assets and checksums without importing robot code."""

import argparse
import ast
from collections import deque
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import unquote, urljoin, urlsplit


SHA_ENTRY = re.compile(r'([a-fA-F0-9]{64}) [ *](.+)')
MODULE_REFERENCE = re.compile(
    r"""^\s*(?:import|export)\s+(?:[^'";]+?\s+from\s+)?['"]([^'"]+)['"]"""
    r"""|\bimport\(\s*['"]([^'"]+)['"]\s*\)""",
    re.MULTILINE,
)
CSS_REFERENCE = re.compile(r"""url\(\s*['"]?([^\s'")]+)['"]?\s*\)|@import\s+['"]([^'"]+)['"]""")
MOTION_PATH = '/api/pick-motion/'
SHARED = Path('lekiwi_web_operator/xlerobot_web_operator')
NATIVE = Path('prepared-native/lekiwi_web_operator')
ROUTE = '/mobile/'


class InvalidBundle(ValueError):
    pass


class HtmlReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []
        self.ids = set()

    def handle_starttag(self, tag, attr):
        attrs = dict(attr)
        if attrs.get('id'):
            self.ids.add(attrs['id'])
        if tag in ('script', 'img', 'source', 'video', 'audio') and attrs.get('src'):
            self.references.append(attrs['src'])
        if tag == 'link' and attrs.get('href'):
            if {'stylesheet', 'icon', 'modulepreload', 'preload'} & set(attrs.get('rel', '').split()):
                self.references.append(attrs['href'])


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_file(root, relative):
    path = PurePosixPath(relative)
    if path.is_absolute() or not path.parts or '..' in path.parts or '\\' in relative or ':' in relative:
        raise InvalidBundle(f'Unsafe relative path: {relative}')
    file = root.joinpath(*path.parts)
    if not file.is_file() or file.is_symlink() or not file.resolve().is_relative_to(root):
        raise InvalidBundle(f'Missing or linked file: {root / path}')
    return file


def verify_hashes(root):
    manifest = checked_file(root, 'SHA256SUMS')
    seen = set()
    for line_no, line in enumerate(manifest.read_text(encoding='utf-8-sig').splitlines(), 1):
        if not line.strip():
            continue
        parsed = SHA_ENTRY.fullmatch(line)
        if parsed is None:
            raise InvalidBundle(f'Malformed checksum at {manifest}:{line_no}')
        expected, relative = parsed.groups()
        normalized = PurePosixPath(relative).as_posix()
        if normalized in seen or normalized == 'SHA256SUMS':
            raise InvalidBundle(f'Duplicate or self-referential checksum: {relative}')
        file = checked_file(root, relative)
        if digest(file) != expected.lower():
            raise InvalidBundle(f'Checksum differs: {relative}')
        seen.add(normalized)
    if not seen:
        raise InvalidBundle('SHA256SUMS is empty')
    return len(seen)


def python_tree(path):
    return ast.parse(path.read_bytes(), filename=str(path))


def literal_mapping(tree, name):
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        ):
            value = ast.literal_eval(statement.value)
            if isinstance(value, dict):
                return value
    raise InvalidBundle(f'Cannot read {name} asset registry')


def packaged_routes(release):
    shared = release / SHARED
    web = release / 'lekiwi_web_operator/web'
    registry = literal_mapping(python_tree(checked_file(shared, 'web_assets.py')), 'FILES')
    routes = {}
    for route, name in registry.items():
        if not route.startswith('/') or urlsplit(route).path != route:
            raise InvalidBundle(f'Unexpected mobile asset route: {route}')
        routes[ROUTE.rstrip('/') + route] = checked_file(web / 'mobile', name)
    if ROUTE not in routes:
        raise InvalidBundle('Mobile index is not registered')
    return routes


def file_references(path):
    artifact = path.read_text(encoding='utf-8-sig')
    if path.suffix == '.html':
        parser = HtmlReferences()
        parser.feed(artifact)
        return parser.references, parser.ids
    if path.suffix == '.js':
        return [source or lazy for source, lazy in MODULE_REFERENCE.findall(artifact)], set()
    if path.suffix == '.css':
        return [url or css for url, css in CSS_REFERENCE.findall(artifact)], set()
    return [], set()


def check_web_graph(release, routes):
    mandatory_routes = {
        ROUTE, '/mobile/mobile.css', '/mobile/mobile.js', '/mobile/icon.svg',
        '/mobile/exploration_mission.js', '/mobile/mission.js', '/mobile/rack_alignment_preview.js',
        '/mobile/rack_approach_geometry.js', '/mobile/native/connection.js',
        '/mobile/native/widgets/map_view.js', '/mobile/native/widgets/canvas.js',
        '/mobile/native/format.js',
    }
    mandatory_ids = {
        'pickMotionSetup', 'pickMotionAcquire', 'pickMotionStart', 'pickMotionConfirm',
        'pickMotionStop', 'pickMotionCamera', 'pickMotionCameraSelect', 'pickMotionNavSetup',
        'rackUseForPickPlace', 'rackPalletHeld', 'rackHandoffStart', 'rackHandoffStop',
    }
    missing = mandatory_routes - routes.keys()
    if missing:
        raise InvalidBundle('Unregistered Control Center routes: ' + ', '.join(sorted(missing)))
    seen = set()
    queue = deque([ROUTE])
    while queue:
        route = queue.popleft()
        if route in seen:
            continue
        seen.add(route)
        file = routes.get(route)
        if file is None:
            # SharedRequestHandler delegates non-mobile root assets to native web.
            file = checked_file(release / 'prepared-native/web', route.lstrip('/'))
        if file.suffix not in ('.html', '.js', '.css'):
            continue
        references, ids = file_references(file)
        if route == ROUTE and (mandatory_ids - ids):
            raise InvalidBundle('Missing integrated Pick&Place UI IDs: ' + ', '.join(sorted(mandatory_ids - ids)))
        for reference in references:
            spec = urlsplit(reference)
            if spec.scheme == 'data' or reference.startswith('#'):
                continue
            if spec.scheme or spec.netloc:
                raise InvalidBundle(f'External static dependency at {route}: {reference}')
            target = unquote(urlsplit(urljoin(route, reference)).path)
            if target.startswith('/mobile/') and target not in routes:
                raise InvalidBundle(f'Unregistered asset {target} referenced by {route}')
            queue.append(target)
    unused = mandatory_routes - seen
    if unused:
        raise InvalidBundle('Required assets are disconnected from the entrypoint: ' + ', '.join(sorted(unused)))
    return len(seen)


def verify_native(release, routes):
    native = release / NATIVE
    server = checked_file(native, 'http_server.py')
    proxy = checked_file(native, 'pick_motion_proxy.py')
    for path in (server, proxy, release / SHARED / 'shared_http.py'):
        python_tree(path)
    source = server.read_text(encoding='utf-8')
    if 'PickMotionProxy.from_environment' not in source or 'PICK_MOTION_PATH' not in source:
        raise InvalidBundle('Native server does not register the Pick&Place proxy')
    script = routes['/mobile/mobile.js'].read_text(encoding='utf-8')
    for action in ('start', 'confirm', 'stop', 'status'):
        if MOTION_PATH + action not in script:
            raise InvalidBundle(f'Integrated web script does not call {MOTION_PATH + action}')
    plan = json.loads(checked_file(native.parent, 'xlerobot-hook-plan.json').read_text(encoding='utf-8'))
    if plan.get('schema_version') != 1 or not isinstance(plan.get('fingerprints'), dict):
        raise InvalidBundle('Invalid prepared-native fingerprint manifest')
    if not {'lekiwi_web_operator/http_server.py', 'lekiwi_web_operator/robot.py'} <= plan['fingerprints'].keys():
        raise InvalidBundle('Native fingerprint manifest is missing required files')
    for relative, expected in plan['fingerprints'].items():
        if digest(checked_file(native.parent, relative)) != expected:
            raise InvalidBundle(f'Prepared-native fingerprint differs: {relative}')


def find_release(root):
    releases = [
        path.parents[2] for path in (root / 'robot').rglob('web_assets.py')
        if path.parent.name == SHARED.name and (path.parents[2] / NATIVE / 'http_server.py').is_file()
    ]
    if len(releases) != 1:
        raise InvalidBundle('Pass --release with the exact extracted release containing prepared-native and lekiwi_web_operator')
    return releases[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path, help='Extracted ZIP root containing SHA256SUMS')
    parser.add_argument('--release', type=Path, help='Actual extracted release directory, including prepared-native')
    parser.add_argument('--web-routes-json', action='store_true', help='Emit verified route-to-file mapping for browser fixtures')
    args = parser.parse_args()
    try:
        root = args.bundle.resolve(strict=True)
        checksum_count = verify_hashes(root)
        release = args.release.resolve(strict=True) if args.release else find_release(root)
        routes = packaged_routes(release)
        reference_count = check_web_graph(release, routes)
        verify_native(release, routes)
        if args.web_routes_json:
            print(json.dumps({route: str(file) for route, file in routes.items()}, ensure_ascii=False))
        else:
            print(f'PASS: {checksum_count} checksums, {len(routes)} registered assets, {reference_count} referenced assets, native routes and fingerprints')
    except (OSError, ValueError, SyntaxError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == '__main__':
    main()
