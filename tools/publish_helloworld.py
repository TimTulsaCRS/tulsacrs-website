#!/usr/bin/env python3
"""Publish or undo the first /helloworld page release."""

from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
import ftplib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import ssl
import stat
import sys
import tempfile
from urllib.parse import urljoin, urlsplit
import urllib.error
import urllib.request


HOST = 'pixie-ss1-ftp.porkbun.com'
ACCOUNT = 'tulsacrs.com'
TARGET_DIR = '/helloworld'
TARGET_NAME = 'index.html'
TARGET_FILE = '/helloworld/index.html'
PUBLIC_ORIGIN = 'https://tulsacrs.com'
PUBLIC_RELEASE_PATHS = ('/helloworld', '/helloworld/')
PUBLIC_ABSENCE_PATHS = ('/helloworld', '/helloworld/')
RECEIPT_RELATIVE = Path('.local/state/tulsacrs-website/helloworld-release.json')
FTP_ERRORS = ftplib.all_errors + (OSError, TimeoutError, ssl.SSLError, socket.error)
MAX_PUBLIC_BYTES = 1024 * 1024


class Refusal(Exception):
    """A safe, user-facing refusal reason."""


class RedirectRefused(Exception):
    """Raised when a public check sees a redirect outside the approved path."""


class VisibleHeading(HTMLParser):
    VOID_ELEMENTS = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
    NON_VISIBLE_ELEMENTS = frozenset('head title style script noscript template'.split())
    HEADINGS = frozenset(f'h{level}' for level in range(1, 7))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.capture_tag = None
        self.capture = []
        self.found = False

    def current_hidden(self):
        return bool(self.stack and self.stack[-1][1])

    def tag_hidden(self, tag, attrs):
        values = {name.lower(): value for name, value in attrs}
        style = (values.get('style') or '').replace(' ', '').lower()
        return (self.current_hidden() or tag in self.NON_VISIBLE_ELEMENTS or 'hidden' in values
                or values.get('aria-hidden', '').lower() == 'true'
                or 'display:none' in style or 'visibility:hidden' in style)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        hidden = self.tag_hidden(tag, attrs)
        if tag not in self.VOID_ELEMENTS:
            self.stack.append((tag, hidden))
            if tag in self.HEADINGS and not hidden and self.capture_tag is None:
                self.capture_tag = tag
                self.capture = []
        elif tag in self.HEADINGS and not hidden and self.capture_tag is None:
            self.capture_tag = tag
            self.capture = []

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.HEADINGS and not self.tag_hidden(tag, attrs):
            self.capture_tag = tag
            self.capture = []
            self.finish_heading(tag)

    def handle_data(self, data):
        if self.capture_tag is not None and not self.current_hidden():
            self.capture.append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.capture_tag == tag:
            self.finish_heading(tag)
        if tag in self.VOID_ELEMENTS:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def finish_heading(self, tag):
        text = ' '.join(''.join(self.capture).split())
        if tag == self.capture_tag and text == 'Hello World':
            self.found = True
        self.capture_tag = None
        self.capture = []


@dataclass
class TargetState:
    name: str
    description: str
    payload: bytes | None = None


def fail(message):
    print(message, file=sys.stderr)
    return 1


def receipt_path():
    try:
        return Path.home() / RECEIPT_RELATIVE
    except RuntimeError as error:
        raise Refusal('Could not locate the local release receipt directory.') from error


def page_digest(payload):
    return hashlib.sha256(payload).hexdigest()


def expected_receipt(payload):
    return {
        'ftps_host': HOST,
        'account': ACCOUNT,
        'target_path': TARGET_FILE,
        'sha256': page_digest(payload),
        'size': len(payload),
        'created_directory_after_confirmed_absent': True,
    }


def load_receipt(path, expected):
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return 'missing', None
    except OSError:
        return 'invalid', None
    if not stat.S_ISREG(info.st_mode):
        return 'invalid', None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return 'invalid', None
    if not isinstance(data, dict) or set(data) != set(expected):
        return 'invalid', data
    string_fields = ('ftps_host', 'account', 'target_path', 'sha256')
    if any(type(data[field]) is not str for field in string_fields):
        return 'invalid', data
    if type(data['size']) is not int:
        return 'invalid', data
    if type(data['created_directory_after_confirmed_absent']) is not bool:
        return 'invalid', data
    if data != expected:
        return 'mismatched', data
    return 'valid', data


def prepare_receipt_parent(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.parent.is_dir():
        raise OSError('receipt parent is not a directory')
    os.chmod(path.parent, 0o700)


def save_receipt(path, data):
    prepare_receipt_parent(path)
    payload = (json.dumps(data, sort_keys=True, separators=(',', ':')) + '\n').encode()
    temporary = None
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False) as file:
        temporary = Path(file.name)
        os.chmod(temporary, 0o600)
        file.write(payload)
        file.flush()
        os.fsync(file.fileno())
    try:
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def remove_receipt(path):
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError as error:
        raise Refusal('Could not remove the local release receipt.') from error


def validate_checkout(path):
    if not path.is_dir():
        raise Refusal('SDLC_SOURCE is not a checkout of this site.')
    required = ('index.html', 'README.md', 'tools/publish_fires.py')
    if not all((path / item).is_file() for item in required):
        raise Refusal('SDLC_SOURCE is not a checkout of this site.')


def read_regular_file(path, message):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise
    except OSError as error:
        raise Refusal(message) from error
    if not stat.S_ISREG(info.st_mode):
        raise Refusal(message)
    try:
        return path.read_bytes()
    except OSError as error:
        raise Refusal(message) from error


def source_plan():
    raw = os.environ.get('SDLC_SOURCE')
    if not raw:
        raise Refusal('SDLC_SOURCE is not configured.')
    try:
        source_root = Path(raw).expanduser().resolve(strict=True)
    except OSError as error:
        raise Refusal('SDLC_SOURCE is not a checkout of this site.') from error
    validate_checkout(source_root)
    source_page = source_root / TARGET_FILE.lstrip('/')
    try:
        payload = read_regular_file(source_page, 'Source helloworld/index.html must be a readable regular file.')
        return 'release', payload
    except FileNotFoundError:
        command_page = Path(__file__).resolve().parents[1] / TARGET_FILE.lstrip('/')
        return 'undo', read_regular_file(
            command_page, 'Released helloworld/index.html is not available to undo.')


@contextmanager
def connect(password):
    ftp = None
    ready = False
    try:
        ftp = ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=30)
        ftp.connect(HOST)
        ftp.login(ACCOUNT, password)
        ftp.prot_p()
        ftp.cwd('/')
        ready = True
        yield ftp
    finally:
        if ftp is not None:
            if ready:
                try:
                    ftp.quit()
                except Exception:
                    pass
            else:
                try:
                    ftp.close()
                except Exception:
                    pass


def parse_list_line(line):
    if not line or line.startswith('total '):
        return None
    parts = line.split(maxsplit=8)
    if len(parts) != 9 or not parts[0]:
        raise Refusal('Could not safely parse the live directory listing.')
    kind = parts[0][0]
    name = parts[8]
    if kind == 'l' and ' -> ' in name:
        name = name.split(' -> ', 1)[0]
    if name in ('.', '..'):
        return None
    return name, kind


def list_dir(ftp, path):
    lines = []
    try:
        ftp.cwd(path)
        ftp.retrlines('LIST', lines.append)
    except ftplib.all_errors as error:
        raise Refusal(f'Could not safely list the live {path} target.') from error
    finally:
        try:
            ftp.cwd('/')
        except ftplib.all_errors:
            pass
    entries = []
    for line in lines:
        entry = parse_list_line(line)
        if entry is not None:
            entries.append(entry)
    return entries


def download_target(ftp):
    received = bytearray()
    try:
        ftp.cwd(TARGET_DIR)
        ftp.retrbinary(f'RETR {TARGET_NAME}', received.extend)
    except ftplib.all_errors as error:
        raise Refusal('Could not download the live /helloworld/index.html for verification.') from error
    finally:
        try:
            ftp.cwd('/')
        except ftplib.all_errors:
            pass
    return bytes(received)


def upload_target(ftp, payload):
    try:
        ftp.cwd(TARGET_DIR)
        ftp.storbinary(f'STOR {TARGET_NAME}', io.BytesIO(payload))
    finally:
        try:
            ftp.cwd('/')
        except ftplib.all_errors:
            pass


def delete_target_file(ftp):
    try:
        ftp.cwd(TARGET_DIR)
        ftp.delete(TARGET_NAME)
    finally:
        try:
            ftp.cwd('/')
        except ftplib.all_errors:
            pass


def remove_target_dir(ftp):
    ftp.rmd(TARGET_DIR)
    try:
        ftp.cwd('/')
    except ftplib.all_errors:
        pass


def inspect_target(ftp, expected):
    root_entries = {name: kind for name, kind in list_dir(ftp, '/')}
    kind = root_entries.get('helloworld')
    if kind is None:
        return TargetState('absent', '/helloworld is absent')
    if kind != 'd':
        if kind == 'l':
            description = '/helloworld is the wrong type: a symlink, not a directory'
        elif kind == '-':
            description = '/helloworld is the wrong type: a file, not a directory'
        else:
            description = '/helloworld has the wrong type'
        return TargetState('wrong-type', description)

    entries = list_dir(ftp, TARGET_DIR)
    if not entries:
        return TargetState('empty', '/helloworld is an empty directory')
    if entries != [(TARGET_NAME, '-')]:
        return TargetState('extra', '/helloworld contains extra or unexpected entries')

    payload = download_target(ftp)
    if payload == expected:
        return TargetState('exact', '/helloworld/index.html is an exact copy of this release', payload)
    if not payload:
        return TargetState('zero', '/helloworld/index.html is zero bytes', payload)
    if expected.startswith(payload) or payload.startswith(expected):
        return TargetState('partial', '/helloworld/index.html is a partial page', payload)
    return TargetState('different', '/helloworld/index.html is different from this release', payload)


def verify_download(ftp, expected):
    if download_target(ftp) != expected:
        raise Refusal('Could not verify /helloworld/index.html by exact FTPS download.')


def create_confirmed_directory(ftp):
    try:
        ftp.mkd(TARGET_DIR)
    except ftplib.all_errors as error:
        raise Refusal('Could not create /helloworld; no upload was attempted and the live target may remain.') from error
    state = inspect_target(ftp, b'')
    if state.name != 'empty':
        raise Refusal('Created /helloworld, but could not confirm it is empty; no upload was attempted. '
                      '/helloworld may remain.')


def is_public_origin(parsed):
    return parsed.scheme == 'https' and parsed.netloc == 'tulsacrs.com'


class StrictRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urljoin(req.full_url, newurl)
        parsed = urlsplit(absolute)
        if not is_public_origin(parsed):
            raise RedirectRefused('Public check refused a cross-origin redirect.')
        if self.mode == 'release':
            if parsed.path not in PUBLIC_RELEASE_PATHS:
                raise RedirectRefused('Public check refused a redirect outside /helloworld.')
        else:
            original_path = urlsplit(req.full_url).path
            if parsed.path != original_path:
                raise RedirectRefused('Public absence check refused a redirect to another path.')
        return super().redirect_request(req, fp, code, msg, headers, absolute)


def public_request(path, mode):
    request = urllib.request.Request(
        PUBLIC_ORIGIN + path,
        headers={
            'Cache-Control': 'no-cache, max-age=0',
            'Pragma': 'no-cache',
            'User-Agent': 'tulsacrs-sdlc-release-check/1.0',
        },
    )
    opener = urllib.request.build_opener(StrictRedirectHandler(mode))
    try:
        with opener.open(request, timeout=30) as response:
            return response.getcode(), response.read(MAX_PUBLIC_BYTES + 1), response.geturl()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read(MAX_PUBLIC_BYTES + 1), error.geturl()
    except RedirectRefused as error:
        raise Refusal(str(error)) from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Refusal('Could not complete the public /helloworld check.') from error


def require_final_url(final_url, allowed_paths):
    parsed = urlsplit(final_url)
    if not is_public_origin(parsed) or parsed.path not in allowed_paths:
        raise Refusal('Public check did not finish at the approved /helloworld path.')


def require_public_release():
    status, payload, final_url = public_request('/helloworld', 'release')
    require_final_url(final_url, PUBLIC_RELEASE_PATHS)
    if status != 200:
        raise Refusal('Public /helloworld check did not return HTTP 200.')
    if len(payload) > MAX_PUBLIC_BYTES:
        raise Refusal('Public /helloworld response is too large to verify safely.')
    parser = VisibleHeading()
    try:
        parser.feed(payload.decode('utf-8', errors='replace'))
        parser.close()
    except Exception as error:
        raise Refusal('Public /helloworld response could not be parsed.') from error
    if not parser.found:
        raise Refusal("Public /helloworld response does not contain a visible 'Hello World' heading.")


def require_public_absent():
    for public_path in PUBLIC_ABSENCE_PATHS:
        status, _, final_url = public_request(public_path, 'undo')
        require_final_url(final_url, (public_path,))
        if status != 404:
            raise Refusal(f'Public {public_path} check did not return HTTP 404.')


def upload_and_verify(ftp, payload):
    upload_target(ftp, payload)
    verify_download(ftp, payload)
    require_public_release()


def fresh_release(ftp, payload, path, receipt):
    try:
        prepare_receipt_parent(path)
    except OSError as error:
        raise Refusal('Could not prepare the local release receipt; no upload was attempted.') from error
    create_confirmed_directory(ftp)
    try:
        save_receipt(path, receipt)
    except OSError as error:
        raise Refusal('Could not save the local release receipt; /helloworld may remain empty.') from error
    upload_and_verify(ftp, payload)


def release(ftp, payload, receipt_status, path, receipt):
    state = inspect_target(ftp, payload)
    if receipt_status == 'missing':
        if state.name != 'absent':
            raise Refusal(f'Fresh release refused because {state.description}.')
        fresh_release(ftp, payload, path, receipt)
        return

    if state.name == 'absent':
        remove_receipt(path)
        fresh_release(ftp, payload, path, receipt)
        return
    if state.name == 'empty':
        upload_and_verify(ftp, payload)
        return
    if state.name == 'exact':
        verify_download(ftp, payload)
        require_public_release()
        return
    raise Refusal(f'Release retry refused because {state.description}.')


def undo(ftp, released_payload, receipt_status, path):
    state = inspect_target(ftp, released_payload)
    if receipt_status == 'missing':
        if state.name != 'absent':
            raise Refusal(f'Undo without a release receipt refused because {state.description}.')
        require_public_absent()
        return

    if state.name == 'exact':
        delete_target_file(ftp)
        state = inspect_target(ftp, released_payload)
    if state.name == 'empty':
        remove_target_dir(ftp)
        state = inspect_target(ftp, released_payload)
    if state.name == 'absent':
        remove_receipt(path)
        require_public_absent()
        return
    raise Refusal(f'Undo refused because {state.description}.')


def main():
    try:
        mode, payload = source_plan()
        password = os.environ.get('PORKBUN_FTP_PASSWORD')
        if not password:
            raise Refusal('FTP password is not configured.')
        path = receipt_path()
        receipt = expected_receipt(payload)
        receipt_status, _ = load_receipt(path, receipt)
        if receipt_status in {'invalid', 'mismatched'}:
            raise Refusal('The local release receipt is unreadable, invalid or does not match this release.')
        with connect(password) as ftp:
            if mode == 'release':
                release(ftp, payload, receipt_status, path, receipt)
            else:
                undo(ftp, payload, receipt_status, path)
        return 0
    except Refusal as error:
        return fail(str(error))
    except FTP_ERRORS:
        return fail('FTPS operation failed.')


if __name__ == '__main__':
    raise SystemExit(main())
