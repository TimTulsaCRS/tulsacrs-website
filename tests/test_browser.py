from base64 import b64decode
from contextlib import contextmanager
import errno
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import pytest

from conftest import ROOT, cli, utc


CHROME = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
CHROME_FLAGS = ('--headless=new', '--disable-background-networking', '--no-first-run',
                '--no-default-browser-check', '--disable-sync')
REFRESH_BUDGET = 305_000
CONTACT = 'https://crspackout.com/tulsa'
MAP = 'https://maps.app.goo.gl/B7iq4xRLAgbKBYXF7'
WHO = ("We're a locally owned, IICRC certified team in Tulsa. When fire, water, smoke or microbial "
       'growth damages a home or business, we pack out, clean, store and return the belongings.')
ADDRESS = '2640 N Darlington Avenue, Tulsa, OK 74115'
SERVICE_AREA = 'Serving Tulsa and the surrounding areas since 2023.'
WEBPS = {
    'red': 'UklGRiAAAABXRUJQVlA4TBQAAAAvB0ABAAcQ/Y/+BwCC8L9tIqL/IQ==',
    'green': 'UklGRiAAAABXRUJQVlA4TBQAAAAvB0ABAAdQwIj+BwCC8L9tIqL/IQ==',
    'blue': 'UklGRiAAAABXRUJQVlA4TBQAAAAvB0ABAAcQ0f/+BwCC8L9tIqL/IQ==',
}

HARNESS = '''<!doctype html><meta charset="utf-8"><title>Homepage test</title>
<style>body{margin:0}iframe{display:block;border:0;height:900px}</style>
<script type="application/json" id="report"></script>
<body>
<script>
const frames = {};
for (const width of WIDTHS) {
  const frame = document.createElement('iframe');
  frame.style.width = `${width}px`;
  const states = [];
  const heroStates = [];
  let loads = 0;
  frame.addEventListener('load', () => {
    loads++;
    const page = frame.contentDocument;
    const view = frame.contentWindow;
    if (FOLLOW_PRIVACY && loads > 1) {
      frames[width].privacy = {path: view.location.pathname, heading: page.querySelector('h1')?.innerText};
      document.querySelector('#report').textContent = JSON.stringify(frames);
      return;
    }
    const panel = page.querySelector('[data-photo="hero"]');
    if (HOVER) {
      for (const [at, type] of [[1000, 'pointerenter'], [14000, 'pointerleave']]) {
        view.setTimeout(() => panel.dispatchEvent(new view.PointerEvent(type, {pointerType:'mouse'})), at);
      }
    }
    const text = (selector) => page.querySelector(selector)?.textContent.trim() ?? '';
    const snapshot = () => {
      if (frame.contentDocument !== page) return;
      const events = [...page.querySelectorAll('#fire-events li')].map((item) => item.textContent.trim());
      const state = {status: text('#fire-status'), updated: text('#fire-updated'), events,
        updatedAt: page.querySelector('#fire-updated time')?.dateTime ?? null};
      if (!states.length || JSON.stringify(states.at(-1)) !== JSON.stringify(state)) states.push(state);
      const contact = page.querySelector('header a[href="https://crspackout.com/tulsa"]');
      const rect = contact?.getBoundingClientRect();
      const contactStyle = contact && view.getComputedStyle(contact);
      const contactLabel = page.createRange();
      if (contact) contactLabel.selectNodeContents(contact);
      const labelRect = contactLabel.getBoundingClientRect();
      const logo = page.querySelector('header img')?.getBoundingClientRect();
      const header = page.querySelector('header')?.getBoundingClientRect();
      const hero = panel?.getBoundingClientRect();
      const photo = panel?.querySelector('img');
      const heroState = {
        src: photo?.getAttribute('src') ?? null, alt: photo?.alt ?? null,
        ready: !!photo?.complete && photo.naturalWidth === 8,
        images: panel?.querySelectorAll('img').length, text: panel?.textContent.trim(),
        children: [...(panel?.children ?? [])].map(node => node.localName),
      };
      if (JSON.stringify(heroStates.at(-1)?.state) !== JSON.stringify(heroState)) {
        heroStates.push({at: view.performance.now(), state: heroState});
      }
      frames[width] = {
        states, loads, width: view.innerWidth, scrollWidth: page.documentElement.scrollWidth,
        contactVisible: !!(rect && logo && header) && rect.width > 0 && rect.height > 0 &&
          rect.left >= logo.right && rect.right <= width && rect.top >= header.top &&
          rect.bottom <= Math.min(header.bottom, 160) && contactStyle.visibility === 'visible' &&
          contactStyle.backgroundColor !== 'rgba(0, 0, 0, 0)',
        contactType: [contactStyle?.fontSize, contactStyle?.fontWeight],
        contactLabelFits: !!rect && labelRect.width > 0 && labelRect.height > 0 &&
          labelRect.left >= rect.left && labelRect.right <= rect.right &&
          labelRect.top >= rect.top && labelRect.bottom <= rect.bottom,
        fireHeadingTop: page.querySelector('#incidents-heading').getBoundingClientRect().top,
        heroRatio: hero?.width / hero?.height,
        heroStates, reducedMotion: view.matchMedia('(prefers-reduced-motion: reduce)').matches,
        landmarks: [...page.querySelectorAll('header, main, main > *, footer')].map(node => node.id || node.localName),
        headings: [...page.querySelectorAll('h1, h2, h3, h4, h5, h6')].map(node => node.innerText),
        intro: [...page.querySelectorAll('#intro p')].map(node => node.innerText),
        buttonControls: page.querySelectorAll('button, [role="button"], input[type="button"], input[type="submit"]').length,
        statusRole: page.querySelector('#fire-status')?.getAttribute('role'),
        scannerDescription: text('#fire-description'),
        notice: text('#fire-notice'), eventLinks: page.querySelectorAll('#fire-events a').length,
        firesOrder: [...page.querySelector('#fires').children].map(node => node.id || node.localName),
        rows: [...page.querySelectorAll('#fire-events > li')].map(row => {
          const style = view.getComputedStyle(row);
          return {
            children: [...row.children].map(node => [node.localName, node.dateTime ?? '', node.innerText]),
            text: row.textContent.trim(), top: row.getBoundingClientRect().top,
            background: style.backgroundColor, border: style.borderTopWidth,
          };
        }),
        unsafeNodes: page.querySelectorAll('#fire-events [data-unsafe]').length,
        times: [...page.querySelectorAll('#fires time')].map((node) => [node.dateTime, node.textContent.trim()]),
        resources: view.performance.getEntriesByType('resource').map((entry) => [entry.name, entry.startTime]),
        images: [...page.images].map((image) => [image.currentSrc, image.complete && image.naturalWidth > 0]),
        font: [...page.fonts].some((font) => font.family.includes('Plus Jakarta Sans') && font.status === 'loaded'),
        panelNames: [...page.querySelectorAll('[data-photo]')].map((panel) => panel.dataset.photo),
        anchors: [...page.querySelectorAll('a[href]')].map((link) => [link.getAttribute('href'), link.innerText]),
        mapAttributes: [...page.querySelectorAll('#intro a')].map(link => [link.target, link.rel]),
        footer: text('footer p'),
      };
      document.querySelector('#report').textContent = JSON.stringify(frames);
    };
    new view.MutationObserver(snapshot).observe(page.body, {subtree:true, childList:true, characterData:true});
    new view.PerformanceObserver(snapshot).observe({type:'resource', buffered:true});
    page.fonts.ready.then(snapshot);
    snapshot();
    view.setTimeout(snapshot, 1500);
    if (FOLLOW_PRIVACY) page.querySelector('footer a[href="/privacy"]')?.click();
  });
  frame.src = '/';
  document.body.append(frame);
}
</script>'''


def model(age=60, areas=()):
    now = int(time.time())
    return {'updated_at': utc(now - age), 'events': [
        {'occurred_at': utc(now - 4000), 'area': area} for area in areas]}


def json_reply(value):
    return 200, json.dumps(value).encode()


@contextmanager
def site(feed, widths, *, photos_dir=None, hover=False, follow_privacy=False):
    requests = []
    errors = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == '/harness':
                markup = (HARNESS.replace('WIDTHS', json.dumps(widths)).replace('HOVER', json.dumps(hover))
                          .replace('FOLLOW_PRIVACY', json.dumps(follow_privacy)))
                return self.reply(200, 'text/html', markup.encode())
            if photos_dir is not None and self.path.startswith('/photos/'):
                path = photos_dir / self.path.removeprefix('/photos/')
                if not path.is_file() or path.parent != photos_dir:
                    return self.reply(404, 'text/plain', b'Not found')
                return self.reply(200, 'application/json' if path.suffix == '.json' else 'image/webp',
                                  path.read_bytes())
            if self.path == '/incidents.json':
                requests.append(self.headers.get('Cache-Control', ''))
                try:
                    status, body = feed(len(requests))
                except Exception as error:
                    errors.append(error)
                    status, body = 500, b''
                if status is None:
                    self.close_connection = True
                    return
                return self.reply(status, 'application/json', body)
            return super().do_GET()

        def reply(self, status, kind, data):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    try:
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=ROOT))
    except OSError as error:
        if error.errno in (errno.EPERM, errno.EACCES):
            pytest.skip('Sandbox blocks loopback HTTP; run Chrome tests outside the sandbox.')
        raise
    with server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', requests
            assert not errors, errors
        finally:
            server.shutdown()
            worker.join()


def browse(tmp_path, feed, widths=(900,), budget=4000, *, photos_dir=None, hover=False, reduced=False,
           follow_privacy=False):
    if not CHROME.is_file():
        pytest.skip('Installed Google Chrome not found.')
    with site(feed, widths, photos_dir=photos_dir, hover=hover, follow_privacy=follow_privacy) as (origin, requests):
        profile = tmp_path / f'chrome-{time.monotonic_ns()}'
        result = subprocess.run([str(CHROME), *CHROME_FLAGS,
                                 *(['--force-prefers-reduced-motion'] if reduced else []),
                                 '--window-size=1500,1000', f'--user-data-dir={profile}',
                                 f'--virtual-time-budget={budget}', '--dump-dom', origin + '/harness'],
                                capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, TZ='Pacific/Honolulu'))
        assert result.returncode == 0, result.stderr[-2000:]
        report = re.search(r'<script type="application/json" id="report">(.*?)</script>', result.stdout, re.S)
        assert report and report[1], 'Chrome did not render the test iframe.'
        return json.loads(report[1]), origin, requests[:]


@contextmanager
def real_time_chrome(tmp_path):
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect

    profile = tmp_path / 'chrome-real-time'
    port_file = profile / 'DevToolsActivePort'
    log_path = tmp_path / 'chrome-real-time.log'
    with log_path.open('wb') as log:
        chrome = subprocess.Popen([str(CHROME), *CHROME_FLAGS, '--window-size=1500,1000',
                                   f'--user-data-dir={profile}', '--remote-debugging-port=0', 'about:blank'],
                                  stdout=subprocess.DEVNULL, stderr=log, env=dict(os.environ, TZ='Pacific/Honolulu'))
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and chrome.poll() is None:
                try:
                    endpoint = port_file.read_text().splitlines()
                except FileNotFoundError:
                    endpoint = []
                if len(endpoint) == 2 and endpoint[1].startswith('/devtools/browser/'):
                    break
                time.sleep(0.05)
            else:
                pytest.fail(f'Chrome did not publish its DevTools endpoint: {log_path.read_text()[-2000:]}')

            with connect(f'ws://127.0.0.1:{endpoint[0]}{endpoint[1]}', proxy=None,
                         open_timeout=5, close_timeout=1) as socket:
                ids = count(1)

                def cdp(method, params=None, *, session=None):
                    command = {'id': next(ids), 'method': method, 'params': params or {}}
                    if session is not None:
                        command['sessionId'] = session
                    socket.send(json.dumps(command))
                    deadline = time.monotonic() + 5
                    while True:
                        reply = json.loads(socket.recv(timeout=max(0, deadline - time.monotonic())))
                        if reply.get('id') == command['id']:
                            assert 'error' not in reply, (method, reply)
                            return reply['result']

                try:
                    yield cdp
                finally:
                    try:
                        socket.send(json.dumps({'id': next(ids), 'method': 'Browser.close'}))
                    except ConnectionClosed:
                        pass
        finally:
            try:
                chrome.wait(timeout=3)
            except subprocess.TimeoutExpired:
                chrome.terminate()
                try:
                    chrome.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    chrome.kill()
                    chrome.wait()


def rendered(tmp_path, feed, **options):
    return browse(tmp_path, feed, **options)[0]['900']


class Homepage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.feed((ROOT / 'index.html').read_text())

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def attrs(self, tag):
        return [attrs for name, attrs in self.tags if name == tag]


def test_page_has_only_requested_sections(tmp_path):
    page = Homepage()
    assert [attrs.get('id') for attrs in page.attrs('section')] == ['intro', 'fires']
    frame = rendered(tmp_path, lambda _: json_reply(model()))
    assert frame['landmarks'] == ['header', 'main', 'intro', 'div', 'fires', 'footer']
    assert frame['headings'] == ['Content Recovery Specialists', 'Recent fire calls']
    assert frame['intro'] == [WHO, ADDRESS, SERVICE_AREA]
    assert frame['panelNames'] == ['hero']
    assert frame['footer'] == '© 2026 Content Recovery Specialists of Tulsa. All rights reserved.'


def test_one_contact_button(tmp_path):
    assert [attrs.get('href') for attrs in Homepage().attrs('a')] == [CONTACT, MAP, '/privacy']
    frame = rendered(tmp_path, lambda _: json_reply(model()))
    assert frame['anchors'] == [[CONTACT, 'Contact Us Now'], [MAP, ADDRESS], ['/privacy', 'Privacy']]
    assert frame['contactVisible'] and frame['buttonControls'] == 0


@pytest.fixture
def hero_files(tmp_path):
    folder = tmp_path / 'photos'
    folder.mkdir()
    for color, encoded in WEBPS.items():
        (folder / f'{color}.webp').write_bytes(b64decode(encoded))
    (folder / 'corrupt.webp').write_bytes(b'Not a WebP')
    return folder


def photo_entry(name):
    return {'src': f'photos/{name}.webp', 'alt': f'{name.capitalize()} test image'}


def render_hero(tmp_path, hero_files, **options):
    return rendered(tmp_path, lambda _: json_reply(model()), photos_dir=hero_files, **options)


def shown_photos(frame):
    visible = [entry for entry in frame['heroStates'] if entry['state']['src'] is not None]
    for entry in visible:
        state = entry['state']
        assert state['ready'] and state['images'] == 1
        assert state['children'] == ['img'] and state['text'] == ''
    return [(entry['state']['src'], entry['state']['alt'], entry['at']) for entry in visible]


def test_hero_rotates(tmp_path, hero_files):
    if not CHROME.is_file():
        pytest.skip('Installed Google Chrome not found.')
    photos = [photo_entry(color) for color in ('red', 'green', 'blue')]
    corrupt = photo_entry('corrupt')
    (hero_files / 'hero.json').write_text(json.dumps([photos[0], corrupt, *photos[1:]]))
    with site(lambda _: json_reply(model()), (900,), photos_dir=hero_files) as (origin, _):
        with real_time_chrome(tmp_path) as cdp:
            target = next(target for target in cdp('Target.getTargets')['targetInfos'] if target['type'] == 'page')
            session = cdp('Target.attachToTarget', {'targetId': target['targetId'], 'flatten': True})['sessionId']
            deadline = time.monotonic() + 21
            navigation = cdp('Page.navigate', {'url': origin + '/harness'}, session=session)
            assert 'errorText' not in navigation, navigation
            shown = []
            while time.monotonic() < deadline:
                report = cdp('Runtime.evaluate', {
                    'expression': "JSON.parse(document.querySelector('#report')?.textContent || '{}')['900'] ?? null",
                    'returnByValue': True,
                }, session=session)
                assert 'exceptionDetails' not in report, report
                frame = report['result']['value']
                if frame is not None:
                    shown = shown_photos(frame)
                    if len(shown) >= 4:
                        break
                time.sleep(0.1)
            else:
                pytest.fail(f'Hero did not complete a rotation in real time: {shown}')

    assert origin + '/' + corrupt['src'] in {url for url, _ in frame['resources']}
    assert [(src, alt) for src, alt, _ in shown] == [(photo['src'], photo['alt']) for photo in [*photos, photos[0]]]
    assert shown[0][2] < 1000
    for previous, current in zip(shown, shown[1:]):
        assert current[2] - previous[2] == pytest.approx(6000, abs=250)


@pytest.mark.parametrize('scenario', ['reduced', 'hover', 'single'])
def test_hero_holds_still(tmp_path, hero_files, scenario):
    colors = ['red'] if scenario == 'single' else ['red', 'green']
    (hero_files / 'hero.json').write_text(json.dumps([photo_entry(color) for color in colors]))
    frame = render_hero(tmp_path, hero_files, budget=24_000, hover=scenario == 'hover', reduced=scenario == 'reduced')
    shown = shown_photos(frame)
    expected = ['red', 'green'] if scenario == 'hover' else ['red']
    assert frame['reducedMotion'] == (scenario == 'reduced')
    assert [src for src, _, _ in shown] == [photo_entry(color)['src'] for color in expected]
    if scenario == 'hover':
        assert 14_000 <= shown[1][2] <= 21_000


@pytest.mark.parametrize('scenario', ['empty', 'missing', 'json', 'not-array', 'blank-alt', 'external', 'subdir',
                                     'traversal', 'query', 'wrong-extension', 'all-fail'])
def test_hero_without_photos(tmp_path, hero_files, scenario):
    if scenario == 'empty':
        assert json.loads((ROOT / 'photos/hero.json').read_text()) == []
    invalid_paths = {'external': 'https://example.invalid/red.webp', 'subdir': 'photos/extra/red.webp',
                     'traversal': 'photos/../red.webp', 'query': 'photos/red.webp?x=1', 'wrong-extension': 'photos/red.png'}
    if scenario != 'missing':
        if scenario == 'json':
            manifest = '{broken'
        else:
            entries = {'empty': [], 'not-array': {}, 'blank-alt': [photo_entry('red'), dict(photo_entry('blue'), alt='  ')],
                       'all-fail': [photo_entry('corrupt'), photo_entry('missing')]}
            if scenario in invalid_paths:
                entries[scenario] = [photo_entry('red'), {'src': invalid_paths[scenario], 'alt': 'Bad path'}]
            manifest = json.dumps(entries[scenario])
        (hero_files / 'hero.json').write_text(manifest)
    frame = render_hero(tmp_path, hero_files)
    assert frame['panelNames'] == ['hero']
    assert [entry['state'] for entry in frame['heroStates']] == [
        {'src': None, 'alt': None, 'ready': False, 'images': 0, 'text': 'CRS / TULSA', 'children': ['span']},
    ]
    if scenario != 'all-fail':
        assert not any(url.split('?', 1)[0].endswith(('.webp', '/red.png')) for url, _ in frame['resources'])


def test_fires_are_a_simple_list(tmp_path):
    feed = model(areas=[f'Garnet Street {index}' for index in range(6)])
    for index, event in enumerate(feed['events']):
        event['occurred_at'] = utc(int(time.time()) - 3600 - 300 * index)
    frame = rendered(tmp_path, lambda _: json_reply(feed))
    assert len(frame['rows']) == 5
    assert frame['firesOrder'] == ['incidents-heading', 'div', 'fire-description', 'fire-events', 'fire-notice']
    for row, event in zip(frame['rows'], feed['events']):
        time_node, area = row['children']
        assert time_node[:2] == ['time', event['occurred_at']]
        assert area[1:] == ['', event['area']]
        assert row['text'] == f"{time_node[2]} {event['area']}"
        assert row['background'] == 'rgba(0, 0, 0, 0)' and row['border'] == '0px'
    tops = [row['top'] for row in frame['rows']]
    assert tops == sorted(set(tops))


def test_new_fire_reaches_open_page(scanner, tmp_path):
    """A second publish adds a sanitized call and advances the update time without reloading Chrome."""
    out = tmp_path / 'published.json'
    scanner.recording('clip', 300)
    scanner.call('initial', '4210 S Jasper Avenue', age=7200)

    def publish():
        result = cli('--db', scanner.path, '--out', out)
        assert result.returncode == 0, result.stderr.decode()

    def serve(number):
        if number == 2:
            scanner.call('new', '8721 East Garnet Street', age=3800)
            scanner.recording('next-clip', 60)
            publish()
        return 200, out.read_bytes()

    publish()
    frames, origin, requests = browse(tmp_path, serve, budget=REFRESH_BUDGET)
    frame = frames['900']
    first = next(state for state in frame['states'] if state['events'])
    last = frame['states'][-1]
    assert len(first['events']) == 1 and '4200 block of S Jasper Avenue' in first['events'][0]
    assert len(last['events']) == 2 and '8700 block of East Garnet Street' in last['events'][0]
    assert last['events'][1] == first['events'][0] and frame['loads'] == 1
    assert first['updatedAt'] < last['updatedAt'] == json.loads(out.read_bytes())['updated_at']
    assert last['status'] == 'Latest scanner-reported calls.'
    assert len(requests) == 2 and all('no-cache' in header for header in requests)
    starts = [started for url, started in frame['resources'] if url == origin + '/incidents.json']
    assert len(starts) == 2 and 299_000 <= starts[1] - starts[0] <= 301_000


@pytest.mark.parametrize('age_on_open', [True, False], ids=['old-on-load', 'ages-after-failure'])
def test_old_feed_says_paused(tmp_path, age_on_open):
    """Show paused for a stale feed on arrival or after a failed refresh, retaining calls and update time."""
    feed = model(age=(181 if age_on_open else 179) * 60, areas=['East Garnet'])
    frame = rendered(tmp_path, lambda count: json_reply(feed) if count == 1 else (503, b''),
                     budget=4000 if age_on_open else REFRESH_BUDGET)
    first = next(state for state in frame['states'] if state['events'])
    last = frame['states'][-1]
    assert ('Updates paused' in first['status']) == age_on_open
    assert 'Updates paused' in last['status'] and last['events'] == first['events']
    assert 'Last update' in last['updated'] and last['updated'] == first['updated']
    assert first['updatedAt'] == last['updatedAt'] == feed['updated_at']
    if not age_on_open:
        assert 'refresh' in last['status'].lower()


@pytest.mark.parametrize('scenario', ['http', 'network', 'broken-json', 'committed-empty', 'future',
                                     'missing', 'rollover', 'later-http', 'later-json', 'later-invalid',
                                     'later-missing-time', 'later-future',
                                     'no-events-key', 'non-array', 'invalid-entry',
                                     'later-no-events-key', 'later-non-array', 'later-invalid-entry',
                                     'later-mixed-entries'])
def test_feed_failures_are_honest(tmp_path, scenario):
    """Distinguish unavailable feeds from failed refreshes that retain the last valid calls and timestamp."""
    fresh = model(areas=['West Amber Finch'])
    missing_events = {'updated_at': fresh['updated_at']}
    non_array = dict(fresh, events={'area': 'West Amber Finch'})
    invalid_entry = dict(fresh, events=[dict(fresh['events'][0], occurred_at='invalid')])
    mixed_entries = dict(fresh, events=[*fresh['events'], dict(fresh['events'][0], area=123)])
    unavailable = {
        'http': (503, b''), 'network': (None, b''), 'broken-json': (200, b'{broken'),
        'future': json_reply(model(age=-660, areas=['East Garnet'])),
        'missing': json_reply({'events': model(areas=['East Garnet'])['events']}),
        'rollover': json_reply(dict(model(areas=['East Garnet']), updated_at='2026-02-30T09:00:00Z')),
        'later-http': (503, b''), 'later-json': (200, b'{broken'),
        'later-invalid': json_reply(dict(non_array, updated_at=None)),
        'later-missing-time': json_reply({'events': None}),
        # Stay beyond the 600s future tolerance after Chrome advances 300s for the refresh.
        'later-future': json_reply(dict(non_array, updated_at=model(age=-1200)['updated_at'])),
        'no-events-key': json_reply(missing_events), 'later-no-events-key': json_reply(missing_events),
        'non-array': json_reply(non_array), 'later-non-array': json_reply(non_array),
        'invalid-entry': json_reply(invalid_entry), 'later-invalid-entry': json_reply(invalid_entry),
        'later-mixed-entries': json_reply(mixed_entries),
    }
    if scenario == 'committed-empty':
        sentinel = (ROOT / 'incidents.json').read_bytes()
        if json.loads(sentinel) != {'updated_at': None, 'events': []}:
            pytest.fail('Committed feed is not the safe empty sentinel.', pytrace=False)
        unavailable[scenario] = 200, sentinel
    later = scenario.startswith('later-')
    later_malformed = scenario in ('later-no-events-key', 'later-non-array', 'later-invalid-entry',
                                   'later-mixed-entries')
    valid = json_reply(model(age=179 * 60 if later_malformed else 60, areas=['East Garnet']))
    frame = rendered(tmp_path, lambda count: valid if later and count == 1 else unavailable[scenario],
                     budget=REFRESH_BUDGET if later else 4000)
    if later:
        previous = next(state for state in frame['states'] if state['events'])
        assert previous['status'] == 'Latest scanner-reported calls.'
    final = frame['states'][-1]
    if later_malformed or scenario in ('later-http', 'later-json'):
        assert 'refresh' in final['status'].lower() and 'unavailable' not in final['status'].lower()
        assert final['events'] == previous['events'] and final['updated'] == previous['updated']
        assert final['updatedAt'] == previous['updatedAt']
        assert ('Updates paused' in final['status']) == later_malformed
    else:
        assert 'unavailable' in final['status'].lower() and final['events'] == [] and not final['updated']
        assert final['updatedAt'] is None
    assert frame['statusRole'] == 'status'


def test_empty_and_unsafe_feed(tmp_path):
    """Show a dated empty state and render markup-looking areas literally in all five displayed rows."""
    feed = model()
    empty = rendered(tmp_path, lambda _: json_reply(feed))['states'][-1]
    assert 'none were reported recently' in empty['status'].lower() and not empty['events']
    assert empty['updated'].startswith('Last update') and empty['updatedAt'] == feed['updated_at']
    area = '<b data-unsafe>Jasper Avenue</b>'
    frame = rendered(tmp_path, lambda _: json_reply(model(areas=[area] * 6)))
    assert len(frame['states'][-1]['events']) == 5
    assert [row['children'][-1] for row in frame['rows']] == [['span', '', area]] * 5
    assert frame['unsafeNodes'] == frame['eventLinks'] == 0


def test_times_and_notice(tmp_path):
    feed = model(areas=['East Garnet'])
    feed['events'][0]['occurred_at'] = '2026-01-05T02:12:00Z'
    feed['events'].append({'occurred_at': '2025-07-05T02:15:00Z', 'area': 'West Garnet'})
    frame = rendered(tmp_path, lambda _: json_reply(feed))
    times = dict(frame['times'])
    winter = times['2026-01-05T02:12:00Z']
    summer = times['2025-07-05T02:15:00Z']
    assert all(part in winter for part in ('Jan', '4', '2026', '8:12', 'PM', 'CST'))
    assert all(part in summer for part in ('Jul', '4', '2025', '9:15', 'PM', 'CDT'))
    assert re.search(r'\bC[DS]T\b', times[feed['updated_at']])
    assert frame['scannerDescription'] == 'These are structure fires reported on the scanner.'
    assert all(word in frame['notice'].lower() for word in ('scanner', 'information only', 'incomplete',
                                                           'unconfirmed', 'not for emergencies', '911'))


def test_layout_fits_widths(tmp_path):
    widths = (375, 390, 768, 1440)
    frames, _, _ = browse(tmp_path, lambda _: json_reply(model(areas=['East Garnet'])), widths=widths)
    for width in widths:
        frame = frames[str(width)]
        assert frame['width'] == width and frame['scrollWidth'] <= width, f'Layout overflows at {width}px'
        assert frame['contactVisible'], f'Contact CTA is not visible at {width}px'
        assert frame['contactType'] == ['19px', '800'] and frame['contactLabelFits']
        assert frame['heroRatio'] == pytest.approx(4 / 3 if width <= 390 else 3, abs=0.01)
    assert frames['390']['fireHeadingTop'] <= 690
    assert frames['1440']['fireHeadingTop'] <= 730


def test_page_is_self_contained(tmp_path):
    required = {'/styles.css', '/fires.js', '/hero.js', '/photos/hero.json', '/incidents.json', '/logo.png',
                '/fonts/plus-jakarta-sans-latin.woff2'}
    assert all((ROOT / path.lstrip('/')).is_file() for path in required), 'A homepage asset is missing'
    assert any(attrs.get('src') == 'hero.js' and attrs.get('type') == 'module' for attrs in Homepage().attrs('script'))
    frames, origin, _ = browse(tmp_path, lambda _: json_reply(model()))
    frame = frames['900']
    urls = {url for url, _ in frame['resources']}
    assert all(url.startswith(origin + '/') for url in urls)
    paths = {url.removeprefix(origin) for url in urls}
    assert required <= paths
    assert all((ROOT / path.lstrip('/')).is_file() for path in paths)
    assert frame['images'] and all(loaded for _, loaded in frame['images']) and frame['font']
    assert frame['panelNames'] == ['hero']


def test_existing_links_kept(tmp_path):
    assert {MAP, '/privacy'} <= {attrs.get('href') for attrs in Homepage().attrs('a')}
    assert (ROOT / 'privacy/index.html').is_file()
    frame = rendered(tmp_path, lambda _: json_reply(model()), follow_privacy=True)
    links = dict(frame['anchors'])
    assert links[MAP] == ADDRESS and links['/privacy'] == 'Privacy'
    assert frame['mapAttributes'] == [['_blank', 'noopener']]
    assert frame['privacy'] == {'path': '/privacy/', 'heading': 'Privacy Policy'}
