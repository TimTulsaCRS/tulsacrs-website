import contextlib
import copy
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
import stat
import subprocess
import sys
import textwrap
import threading
import urllib.error

import pytest

from conftest import ROOT


PUBLISHER = ROOT / 'tools/publish_helloworld.py'
SECRET = 'SYNTHETIC-FTP-SECRET'
HOST = 'pixie-ss1-ftp.porkbun.com'
ACCOUNT = 'tulsacrs.com'
RECEIPT_RELATIVE = Path('.local/state/tulsacrs-website/helloworld-release.json')
CHROME = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
CHROME_FLAGS = ('--headless=new', '--disable-background-networking', '--no-first-run',
                '--no-default-browser-check', '--disable-sync')
ROOT_SIBLINGS = {
    '/index.html': b'live home',
    '/incidents.json': b'{"live":true}\n',
    '/assets': None,
    '/privacy': None,
    '/logo.png': b'live logo',
    '/.server-note': b'leave me',
}


def page_bytes():
    return (ROOT / 'helloworld/index.html').read_bytes()


def receipt_payload(payload=None, **overrides):
    payload = page_bytes() if payload is None else payload
    data = {
        'ftps_host': HOST,
        'account': ACCOUNT,
        'target_path': '/helloworld/index.html',
        'sha256': hashlib.sha256(payload).hexdigest(),
        'size': len(payload),
        'created_directory_after_confirmed_absent': True,
    }
    data.update(overrides)
    return data


def write_receipt(home, payload=None, **overrides):
    path = home / RECEIPT_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt_payload(payload, **overrides), sort_keys=True) + '\n')
    path.chmod(0o600)
    return path


def make_source(tmp_path, *, with_page=True, payload=None, malformed=None):
    source = tmp_path / f'source-{len(list(tmp_path.glob("source-*")))}'
    (source / 'tools').mkdir(parents=True)
    (source / 'index.html').write_text('<!doctype html><title>Tulsa CRS</title>')
    (source / 'README.md').write_text('# tulsacrs.com\n')
    (source / 'tools/publish_fires.py').write_text('# marker\n')
    page = source / 'helloworld/index.html'
    if with_page or malformed:
        page.parent.mkdir()
    if malformed == 'directory':
        page.mkdir()
    elif malformed == 'broken-symlink':
        page.symlink_to(source / 'missing-page.html')
    elif with_page:
        page.write_bytes(page_bytes() if payload is None else payload)
    return source


class FakeResponse:
    def __init__(self, url, status, body):
        self._url = url
        self.status = status
        self.code = status
        self._body = io.BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
        return False

    def geturl(self):
        return self._url

    def getcode(self):
        return self.status

    def read(self, *_):
        return self._body.read()

    def close(self):
        self._body.close()


class PublicHTTP:
    def __init__(self, remote, mode):
        self.remote = remote
        self.mode = mode
        self.requests = []

    def build_opener(self, *handlers):
        assert handlers, 'publisher must install a redirect policy'
        return self

    def open(self, request, timeout=0):
        assert 0 < timeout <= 60
        url = request.full_url
        self.requests.append((url, dict(request.header_items())))
        headers = {name.lower(): value for name, value in request.header_items()}
        assert 'no-cache' in headers.get('cache-control', '').lower()
        assert headers.get('pragma', '').lower() == 'no-cache'
        path = urllib_parse_path(url)
        if self.mode == 'release-ok':
            return FakeResponse('https://tulsacrs.com/helloworld/', 200,
                                self.remote.files['/helloworld/index.html'])
        if self.mode == 'release-hidden':
            return FakeResponse(url, 200, b'<!doctype html><h1 hidden>Hello World</h1>')
        if self.mode == 'release-redirect-root':
            return FakeResponse('https://tulsacrs.com/', 200, b'<!doctype html><h1>Hello World</h1>')
        if self.mode == 'release-wrong-heading':
            return FakeResponse(url, 200, b'<!doctype html><h1>Not Hello</h1>')
        if self.mode == 'undo-ok' and path in {'/helloworld', '/helloworld/'}:
            raise urllib.error.HTTPError(url, 404, 'Not Found', {}, io.BytesIO(b'Not found'))
        if self.mode == 'undo-200':
            return FakeResponse(url, 200, b'<!doctype html><h1>Hello World</h1>')
        raise AssertionError(f'unexpected public request in {self.mode}: {url}')


def urllib_parse_path(url):
    from urllib.parse import urlsplit
    return urlsplit(url).path


class FakeRemote:
    def __init__(self, target='absent', payload=None, *, mode='ok'):
        payload = page_bytes() if payload is None else payload
        self.mode = mode
        self.trace = []
        self.dirs = {'/', '/assets', '/privacy'}
        self.files = {path: data for path, data in ROOT_SIBLINGS.items() if data is not None}
        self.symlinks = {'/server-link': 'managed-target'}
        if target == 'empty':
            self.dirs.add('/helloworld')
        elif target == 'exact':
            self.dirs.add('/helloworld')
            self.files['/helloworld/index.html'] = payload
        elif target == 'zero':
            self.dirs.add('/helloworld')
            self.files['/helloworld/index.html'] = b''
        elif target == 'partial':
            self.dirs.add('/helloworld')
            self.files['/helloworld/index.html'] = payload[:max(1, len(payload) // 3)]
        elif target == 'different':
            self.dirs.add('/helloworld')
            self.files['/helloworld/index.html'] = b'<!doctype html><h1>Different</h1>'
        elif target == 'extra':
            self.dirs.add('/helloworld')
            self.files['/helloworld/index.html'] = payload
            self.files['/helloworld/extra.txt'] = b'extra'
        elif target == 'dotfile-extra':
            self.dirs.add('/helloworld')
            self.files['/helloworld/.keep'] = b''
        elif target == 'wrong-type':
            self.files['/helloworld'] = b'not a directory'
        elif target == 'symlink-target':
            self.symlinks['/helloworld'] = 'elsewhere'
        elif target != 'absent':
            raise AssertionError(f'unknown target state {target}')
        self.initial_siblings = self.sibling_snapshot()

    def sibling_snapshot(self):
        return {
            'dirs': sorted(path for path in self.dirs if path in {'/assets', '/privacy'}),
            'files': {path: self.files[path] for path in ROOT_SIBLINGS if path in self.files},
            'symlinks': dict(self.symlinks),
        }

    def assert_siblings_untouched(self):
        assert self.sibling_snapshot() == self.initial_siblings

    def exists(self, path):
        return path in self.dirs or path in self.files or path in self.symlinks

    def normalize(self, cwd, path):
        if path.startswith('/'):
            raw = path
        elif cwd == '/':
            raw = '/' + path
        else:
            raw = cwd.rstrip('/') + '/' + path
        parts = []
        for part in raw.split('/'):
            if part in ('', '.'):
                continue
            if part == '..':
                if parts:
                    parts.pop()
            else:
                parts.append(part)
        return '/' + '/'.join(parts)

    def entries(self, directory):
        prefix = '' if directory == '/' else directory
        seen = {}
        for path in sorted(self.dirs | set(self.files) | set(self.symlinks)):
            if path == directory or not path.startswith(prefix.rstrip('/') + '/'):
                continue
            rest = path.removeprefix(prefix.rstrip('/') + '/')
            if '/' in rest:
                name = rest.split('/', 1)[0]
                seen.setdefault(name, 'd')
                continue
            if path in self.dirs:
                kind = 'd'
            elif path in self.files:
                kind = '-'
            else:
                kind = 'l'
            seen[rest] = kind
        return seen

    def list_lines(self, directory):
        if self.mode == 'unclear-root-list' and directory == '/':
            return ['this is not a unix listing']
        if self.mode == 'unclear-target-list' and directory == '/helloworld':
            return ['this is not a unix listing']
        lines = ['total 8',
                 'drwxr-xr-x 5 user group 4096 Jan 01 00:00 .',
                 'drwxr-xr-x 3 user group 4096 Jan 01 00:00 ..']
        for name, kind in self.entries(directory).items():
            path = directory.rstrip('/') + '/' + name if directory != '/' else '/' + name
            if kind == 'd':
                lines.append(f'drwxr-xr-x 2 user group 4096 Jan 01 00:00 {name}')
            elif kind == '-':
                lines.append(f'-rw-r--r-- 1 user group {len(self.files[path])} Jan 01 00:00 {name}')
            elif kind == 'l':
                lines.append(f'lrwxrwxrwx 1 user group 6 Jan 01 00:00 {name} -> {self.symlinks[path]}')
            else:
                raise AssertionError(kind)
        return lines


class FakeFTP:
    def __init__(self, remote, *, context, timeout):
        import ssl
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        assert 0 < timeout <= 60
        self.remote = remote
        self.cwd_path = '/'
        self.closed = False
        remote.trace.append(('tls',))

    def connect(self, host):
        assert host == HOST
        self.remote.trace.append(('connect', host))

    def login(self, user, password):
        assert user == ACCOUNT
        assert password == SECRET
        self.remote.trace.append(('login', user))
        if self.remote.mode == 'login-fail':
            raise ftplib_error_perm(f'530 password {password} rejected')

    def prot_p(self):
        self.remote.trace.append(('prot_p',))

    def cwd(self, path):
        target = self.remote.normalize(self.cwd_path, path)
        if target not in self.remote.dirs:
            raise ftplib_error_perm(f'550 not a directory: {target}')
        self.cwd_path = target
        self.remote.trace.append(('cwd', target))

    def mlsd(self, *_):
        raise ftplib_error_perm('500 Unknown command')

    def retrlines(self, command, callback):
        assert command == 'LIST'
        self.remote.trace.append(('list', self.cwd_path))
        for line in self.remote.list_lines(self.cwd_path):
            callback(line)

    def mkd(self, path):
        target = self.remote.normalize(self.cwd_path, path)
        self.remote.trace.append(('mkd', target))
        if self.remote.mode == 'mkd-fail':
            raise ftplib_error_perm('550 mkdir refused')
        if self.remote.mode == 'mkd-unclear':
            self.remote.files[target] = b'not a directory'
            return target
        if self.remote.exists(target):
            raise ftplib_error_perm('550 already exists')
        self.remote.dirs.add(target)
        return target

    def storbinary(self, command, stream):
        verb, name = command.split(' ', 1)
        assert verb == 'STOR'
        target = self.remote.normalize(self.cwd_path, name)
        self.remote.trace.append(('store', target))
        assert target == '/helloworld/index.html'
        if '/helloworld' not in self.remote.dirs:
            raise ftplib_error_perm('550 missing directory')
        self.remote.files[target] = stream.read()

    def retrbinary(self, command, callback):
        verb, name = command.split(' ', 1)
        assert verb == 'RETR'
        target = self.remote.normalize(self.cwd_path, name)
        self.remote.trace.append(('retrieve', target))
        if target not in self.remote.files:
            raise ftplib_error_perm('550 missing file')
        data = self.remote.files[target]
        if self.remote.mode == 'download-mismatch':
            data += b'corrupt'
        callback(data[:7])
        callback(data[7:])

    def delete(self, name):
        target = self.remote.normalize(self.cwd_path, name)
        self.remote.trace.append(('delete', target))
        if target not in self.remote.files:
            raise ftplib_error_perm('550 missing file')
        del self.remote.files[target]

    def rmd(self, path):
        target = self.remote.normalize(self.cwd_path, path)
        self.remote.trace.append(('rmd', target))
        if target not in self.remote.dirs:
            raise ftplib_error_perm('550 missing directory')
        if self.remote.entries(target):
            raise ftplib_error_perm('550 directory not empty')
        self.remote.dirs.remove(target)

    def quit(self):
        self.remote.trace.append(('quit',))
        if self.remote.mode == 'quit-fail':
            raise ftplib_error_perm('421 quit failed')
        self.closed = True

    def close(self):
        self.remote.trace.append(('close',))
        self.closed = True


def ftplib_error_perm(message):
    import ftplib
    return ftplib.error_perm(message)


def import_publisher():
    if 'publish_helloworld' in sys.modules:
        return sys.modules['publish_helloworld']
    sys.path.insert(0, str(PUBLISHER.parent))
    try:
        return importlib.import_module('publish_helloworld')
    finally:
        sys.path.remove(str(PUBLISHER.parent))


def run_publisher(monkeypatch, tmp_path, remote, public_mode, source, *, password=SECRET, home=None):
    publisher = import_publisher()
    public = PublicHTTP(remote, public_mode)
    if home is None:
        home = tmp_path / f'home-{len(list(tmp_path.glob("home-*")))}'
        home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('SDLC_SOURCE', str(source))
    if password is None:
        monkeypatch.delenv('PORKBUN_FTP_PASSWORD', raising=False)
    else:
        monkeypatch.setenv('PORKBUN_FTP_PASSWORD', password)
    monkeypatch.setattr(publisher.ftplib, 'FTP_TLS',
                        lambda **kwargs: FakeFTP(remote, **kwargs))
    monkeypatch.setattr(publisher.urllib.request, 'build_opener', public.build_opener)
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = publisher.main()
    return {
        'code': code,
        'stdout': stdout.getvalue(),
        'stderr': stderr.getvalue(),
        'home': home,
        'receipt': home / RECEIPT_RELATIVE,
        'public': public,
        'remote': remote,
    }


def assert_refused(result, *words):
    assert result['code'] != 0
    assert result['stdout'] == ''
    message = result['stderr'].lower()
    for word in words:
        assert word in message


def assert_success(result):
    assert result['code'] == 0, result['stderr']
    assert result['stdout'] == ''
    assert result['stderr'] == ''


def trace_actions(remote, name):
    return [item for item in remote.trace if item and item[0] == name]


def test_O1_helloworld_route_shows_visible_heading(tmp_path):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == '/harness':
                markup = b'''<!doctype html><meta charset="utf-8">
<script type="application/json" id="report"></script>
<iframe id="page" src="/helloworld"></iframe>
<script>
const report = document.querySelector('#report');
const frame = document.querySelector('#page');
function visibleHeading(doc) {
  for (const node of doc.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
    const style = frame.contentWindow.getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    if (node.textContent.trim() === 'Hello World' && style.display !== 'none' &&
        style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0) return true;
  }
  return false;
}
Promise.all([
  fetch('/helloworld', {cache: 'no-store', redirect: 'follow'}).then(response => ({
    status: response.status,
    origin: new URL(response.url).origin,
    path: new URL(response.url).pathname
  })),
  new Promise(resolve => frame.addEventListener('load', () => resolve({
    origin: frame.contentWindow.location.origin,
    path: frame.contentWindow.location.pathname,
    heading: visibleHeading(frame.contentDocument)
  })))
]).then(([response, frameState]) => {
  report.textContent = JSON.stringify({response, frame: frameState});
});
</script>'''
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(markup)))
                self.end_headers()
                self.wfile.write(markup)
                return
            return super().do_GET()

    if not CHROME.is_file():
        pytest.skip('Installed Google Chrome not found.')
    try:
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=ROOT))
    except OSError as error:
        if error.errno in {1, 13}:
            pytest.skip('Sandbox blocks loopback HTTP.')
        raise
    with server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        worker.start()
        profile = tmp_path / 'chrome-profile'
        origin = f'http://127.0.0.1:{server.server_port}'
        try:
            result = subprocess.run([str(CHROME), *CHROME_FLAGS, '--window-size=900,700',
                                     f'--user-data-dir={profile}', '--virtual-time-budget=4000',
                                     '--dump-dom', origin + '/harness'],
                                    capture_output=True, text=True, timeout=30)
        finally:
            server.shutdown()
            worker.join()
    assert result.returncode == 0, result.stderr[-2000:]
    marker = '<script type="application/json" id="report">'
    start = result.stdout.find(marker)
    end = result.stdout.find('</script>', start)
    assert start != -1 and end != -1, result.stdout[-2000:]
    report = json.loads(result.stdout[start + len(marker):end])
    assert report['response'] == {'status': 200, 'origin': origin, 'path': '/helloworld/'}
    assert report['frame'] == {'origin': origin, 'path': '/helloworld/', 'heading': True}


def test_O2_publish_writes_only_helloworld_and_refuses_foreign_target(monkeypatch, tmp_path):
    source = make_source(tmp_path)
    for target in ['empty', 'exact', 'zero', 'partial', 'different', 'extra', 'wrong-type', 'symlink-target']:
        remote = FakeRemote(target)
        before = copy.deepcopy((remote.dirs, remote.files, remote.symlinks))
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source)
        assert_refused(result, target.replace('-', ' ').split()[0] if target != 'exact' else 'exact')
        assert (remote.dirs, remote.files, remote.symlinks) == before
        remote.assert_siblings_untouched()
        assert not result['receipt'].exists()

    for mode in ['mkd-fail', 'mkd-unclear']:
        remote = FakeRemote('absent', mode=mode)
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source)
        assert_refused(result, 'helloworld')
        assert not trace_actions(remote, 'store')
        assert not result['receipt'].exists()

    remote = FakeRemote('absent')
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source)
    assert_success(result)
    assert remote.files['/helloworld/index.html'] == page_bytes()
    assert trace_actions(remote, 'mkd') == [('mkd', '/helloworld')]
    assert trace_actions(remote, 'store') == [('store', '/helloworld/index.html')]
    assert remote.trace.index(('mkd', '/helloworld')) < remote.trace.index(('store', '/helloworld/index.html'))
    assert result['receipt'].exists()
    receipt = json.loads(result['receipt'].read_text())
    assert receipt == receipt_payload()
    assert SECRET not in result['receipt'].read_text()
    assert stat.S_IMODE(result['receipt'].stat().st_mode) & 0o077 == 0
    remote.assert_siblings_untouched()

    original_save = import_publisher().save_receipt
    def failing_save(*args, **kwargs):
        raise OSError('simulated receipt write failure')
    monkeypatch.setattr(import_publisher(), 'save_receipt', failing_save)
    remote = FakeRemote('absent')
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source)
    assert_refused(result, 'receipt', 'may remain')
    assert '/helloworld' in remote.dirs
    assert '/helloworld/index.html' not in remote.files
    monkeypatch.setattr(import_publisher(), 'save_receipt', original_save)

    remote = FakeRemote('empty')
    home = tmp_path / 'manual-home-empty'
    home.mkdir()
    write_receipt(home)
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, home=home)
    assert_success(result)
    assert not trace_actions(remote, 'mkd')
    assert trace_actions(remote, 'store') == [('store', '/helloworld/index.html')]

    remote = FakeRemote('exact')
    home = tmp_path / 'manual-home-exact'
    home.mkdir()
    write_receipt(home)
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, home=home)
    assert_success(result)
    assert not trace_actions(remote, 'store')
    assert trace_actions(remote, 'retrieve')

    for target in ['zero', 'partial', 'different', 'extra', 'wrong-type']:
        remote = FakeRemote(target)
        home = tmp_path / f'manual-home-{target}'
        home.mkdir()
        receipt = write_receipt(home)
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, home=home)
        assert_refused(result, target.replace('-', ' ').split()[0])
        assert receipt.exists()
        assert not trace_actions(remote, 'store')
        remote.assert_siblings_untouched()

    for receipt_data in [
        {'not': 'json'},
        receipt_payload(created_directory_after_confirmed_absent=1),
        receipt_payload(size=str(len(page_bytes()))),
        receipt_payload(target_path='/other/index.html'),
    ]:
        remote = FakeRemote('exact')
        home = tmp_path / f'bad-receipt-{len(list(tmp_path.glob("bad-receipt-*")))}'
        home.mkdir()
        path = home / RECEIPT_RELATIVE
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(receipt_data))
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, home=home)
        assert_refused(result, 'receipt')
        assert path.exists()
        assert remote.trace == []

    remote = FakeRemote('exact')
    home = tmp_path / 'unreadable-receipt'
    home.mkdir()
    unreadable = write_receipt(home)
    unreadable.chmod(0)
    try:
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            original_read_text = Path.read_text
            def denied_read_text(path, *args, **kwargs):
                if path == unreadable:
                    raise PermissionError('simulated unreadable receipt')
                return original_read_text(path, *args, **kwargs)
            monkeypatch.setattr(Path, 'read_text', denied_read_text)
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, home=home)
        assert_refused(result, 'receipt')
        assert unreadable.exists()
        assert remote.trace == []
    finally:
        unreadable.chmod(0o600)

    for public_mode, reason in [('release-hidden', 'visible'), ('release-redirect-root', 'helloworld'),
                                ('release-wrong-heading', 'visible')]:
        remote = FakeRemote('absent')
        result = run_publisher(monkeypatch, tmp_path, remote, public_mode, source)
        assert_refused(result, reason)
        assert remote.files['/helloworld/index.html'] == page_bytes()

    remote = FakeRemote('absent', mode='download-mismatch')
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source)
    assert_refused(result, 'verify')

    remote = FakeRemote('absent')
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source, password=None)
    assert_refused(result, 'password')
    assert remote.trace == []

    bad_source = tmp_path / 'not-a-checkout'
    bad_source.mkdir()
    remote = FakeRemote('absent')
    result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', bad_source)
    assert_refused(result, 'checkout')
    assert remote.trace == []

    for malformed in ['broken-symlink', 'directory']:
        source_with_bad_page = make_source(tmp_path, with_page=False, malformed=malformed)
        remote = FakeRemote('exact')
        home = tmp_path / f'malformed-{malformed}'
        home.mkdir()
        write_receipt(home)
        result = run_publisher(monkeypatch, tmp_path, remote, 'release-ok', source_with_bad_page, home=home)
        assert_refused(result, 'source')
        assert remote.trace == []
        assert remote.files['/helloworld/index.html'] == page_bytes()

    wrapper = textwrap.dedent('''
        import ftplib, runpy, ssl, sys
        class FakeFTP:
            def __init__(self, *, context, timeout):
                assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
            def connect(self, host): pass
            def login(self, user, password):
                raise ftplib.error_perm('530 leaked ' + password)
            def close(self): pass
            def quit(self): pass
        ftplib.FTP_TLS = FakeFTP
        sys.argv.pop(0)
        runpy.run_path(sys.argv[0], run_name='__main__')
    ''')
    secret_source = make_source(tmp_path)
    env = dict(os.environ, HOME=str(tmp_path / 'secret-home'), SDLC_SOURCE=str(secret_source),
               PORKBUN_FTP_PASSWORD=SECRET)
    proc = subprocess.run([sys.executable, '-c', wrapper, str(PUBLISHER)],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=10)
    assert proc.returncode != 0
    assert SECRET not in proc.stdout + proc.stderr + ' '.join(proc.args)


def test_O3_undo_removes_only_release_owned_page_and_is_retry_safe(monkeypatch, tmp_path):
    source = make_source(tmp_path, with_page=False)

    remote = FakeRemote('absent')
    result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source)
    assert_success(result)
    assert [urllib_parse_path(url) for url, _ in result['public'].requests] == ['/helloworld', '/helloworld/']
    assert not trace_actions(remote, 'delete')
    assert not trace_actions(remote, 'rmd')

    for target in ['empty', 'exact', 'zero', 'partial', 'different', 'extra', 'wrong-type']:
        remote = FakeRemote(target)
        before = copy.deepcopy((remote.dirs, remote.files, remote.symlinks))
        result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source)
        assert_refused(result, target.replace('-', ' ').split()[0] if target != 'exact' else 'exact')
        assert (remote.dirs, remote.files, remote.symlinks) == before
        remote.assert_siblings_untouched()

    remote = FakeRemote('exact')
    home = tmp_path / 'undo-owned-exact'
    home.mkdir()
    receipt = write_receipt(home)
    result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
    assert_success(result)
    assert '/helloworld/index.html' not in remote.files
    assert '/helloworld' not in remote.dirs
    assert not receipt.exists()
    assert trace_actions(remote, 'delete') == [('delete', '/helloworld/index.html')]
    assert trace_actions(remote, 'rmd') == [('rmd', '/helloworld')]
    assert [urllib_parse_path(url) for url, _ in result['public'].requests] == ['/helloworld', '/helloworld/']
    remote.assert_siblings_untouched()

    result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
    assert_success(result)
    assert not trace_actions(remote, 'delete')[1:]

    remote = FakeRemote('empty')
    home = tmp_path / 'undo-owned-empty'
    home.mkdir()
    receipt = write_receipt(home)
    result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
    assert_success(result)
    assert '/helloworld' not in remote.dirs
    assert not receipt.exists()
    assert not trace_actions(remote, 'delete')
    assert trace_actions(remote, 'rmd') == [('rmd', '/helloworld')]

    for target in ['zero', 'partial', 'different', 'extra', 'wrong-type']:
        remote = FakeRemote(target)
        before = copy.deepcopy((remote.dirs, remote.files, remote.symlinks))
        home = tmp_path / f'undo-refuse-{target}'
        home.mkdir()
        receipt = write_receipt(home)
        result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
        assert_refused(result, target.replace('-', ' ').split()[0])
        assert (remote.dirs, remote.files, remote.symlinks) == before
        assert receipt.exists()
        remote.assert_siblings_untouched()

    for receipt_data in [
        {'not': 'json'},
        receipt_payload(created_directory_after_confirmed_absent=1),
        receipt_payload(sha256='0' * 64),
    ]:
        remote = FakeRemote('exact')
        home = tmp_path / f'undo-bad-receipt-{len(list(tmp_path.glob("undo-bad-receipt-*")))}'
        home.mkdir()
        path = home / RECEIPT_RELATIVE
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(receipt_data))
        result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
        assert_refused(result, 'receipt')
        assert path.exists()
        assert remote.files['/helloworld/index.html'] == page_bytes()
        assert remote.trace == []

    remote = FakeRemote('exact')
    home = tmp_path / 'undo-unreadable-receipt'
    home.mkdir()
    unreadable = write_receipt(home)
    unreadable.chmod(0)
    try:
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            original_read_text = Path.read_text
            def denied_read_text(path, *args, **kwargs):
                if path == unreadable:
                    raise PermissionError('simulated unreadable receipt')
                return original_read_text(path, *args, **kwargs)
            monkeypatch.setattr(Path, 'read_text', denied_read_text)
        result = run_publisher(monkeypatch, tmp_path, remote, 'undo-ok', source, home=home)
        assert_refused(result, 'receipt')
        assert unreadable.exists()
        assert remote.trace == []
    finally:
        unreadable.chmod(0o600)

    remote = FakeRemote('exact')
    home = tmp_path / 'undo-public-still-live'
    home.mkdir()
    receipt = write_receipt(home)
    result = run_publisher(monkeypatch, tmp_path, remote, 'undo-200', source, home=home)
    assert_refused(result, 'public')
    assert not receipt.exists()
    assert '/helloworld' not in remote.dirs
