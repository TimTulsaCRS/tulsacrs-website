from contextlib import contextmanager
import errno
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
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
REFRESH_BUDGET = 305_000

HARNESS = '''<!doctype html><meta charset="utf-8"><title>Homepage test</title>
<style>body{margin:0}iframe{display:block;border:0;height:950px}</style>
<script type="application/json" id="report"></script>
<body>
<script>
const frames = {};
for (const width of WIDTHS) {
  const frame = document.createElement('iframe');
  frame.style.width = `${width}px`;
  const states = [];
  let loads = 0;
  frame.addEventListener('load', () => {
    loads++;
    const page = frame.contentDocument;
    const view = frame.contentWindow;
    const text = (selector) => page.querySelector(selector)?.textContent.trim() ?? '';
    const snapshot = () => {
      const events = [...page.querySelectorAll('#fire-events li')].map((item) => item.textContent.trim());
      const state = {status: text('#fire-status'), updated: text('#fire-updated'), events};
      if (!states.length || JSON.stringify(states.at(-1)) !== JSON.stringify(state)) states.push(state);
      const phone = page.querySelector('header a[href="tel:9182009222"]');
      const rect = phone?.getBoundingClientRect();
      frames[width] = {
        states, loads, width: view.innerWidth, scrollWidth: page.documentElement.scrollWidth,
        phone: !!rect && rect.width > 0 && rect.height > 0 && rect.left >= 0 && rect.right <= width &&
          rect.bottom <= 160 && view.getComputedStyle(phone).visibility === 'visible' &&
          phone.textContent.includes('(918) 200-9222'),
        statusRole: page.querySelector('#fire-status')?.getAttribute('role'),
        notice: text('#fire-notice'), eventLinks: page.querySelectorAll('#fire-events a').length,
        unsafeNodes: page.querySelectorAll('#fire-events [data-unsafe]').length,
        times: [...page.querySelectorAll('#fires time')].map((node) => [node.dateTime, node.textContent.trim()]),
        resources: view.performance.getEntriesByType('resource').map((entry) => [entry.name, entry.startTime]),
        images: [...page.images].map((image) => [image.currentSrc, image.complete && image.naturalWidth > 0]),
        font: [...page.fonts].some((font) => font.family.includes('Plus Jakarta Sans') && font.status === 'loaded'),
        panelNames: [...page.querySelectorAll('[data-photo]')].map((panel) => panel.dataset.photo),
        anchors: [...page.querySelectorAll('a[href]')].map((link) => [link.getAttribute('href'), link.innerText]),
      };
      document.querySelector('#report').textContent = JSON.stringify(frames);
    };
    new view.MutationObserver(snapshot).observe(page.body, {subtree:true, childList:true, characterData:true});
    new view.PerformanceObserver(snapshot).observe({type:'resource', buffered:true});
    page.fonts.ready.then(snapshot);
    snapshot();
    view.setTimeout(snapshot, 1500);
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
def site(feed, widths):
    requests = []
    errors = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == '/harness':
                return self.reply(200, 'text/html', HARNESS.replace('WIDTHS', json.dumps(widths)).encode())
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


def browse(tmp_path, feed, widths=(900,), budget=4000):
    if not CHROME.is_file():
        pytest.skip('Installed Google Chrome not found.')
    with site(feed, widths) as (origin, requests):
        profile = tmp_path / f'chrome-{time.monotonic_ns()}'
        result = subprocess.run([str(CHROME), '--headless=new', '--disable-background-networking',
                                 '--no-first-run', '--no-default-browser-check', '--disable-sync',
                                 '--window-size=1500,1000', f'--user-data-dir={profile}',
                                 f'--virtual-time-budget={budget}', '--dump-dom', origin + '/harness'],
                                capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, TZ='Pacific/Honolulu'))
        assert result.returncode == 0, result.stderr[-2000:]
        report = re.search(r'<script type="application/json" id="report">(.*?)</script>', result.stdout, re.S)
        assert report and report[1], 'Chrome did not render the test iframe.'
        return json.loads(report[1]), origin, requests[:]


def rendered(tmp_path, feed, budget=4000):
    return browse(tmp_path, feed, budget=budget)[0]['900']


def test_new_fire_reaches_open_page(scanner, tmp_path):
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
    assert len(requests) == 2 and all('no-cache' in header for header in requests)
    starts = [started for url, started in frame['resources'] if url == origin + '/incidents.json']
    assert len(starts) == 2 and 299_000 <= starts[1] - starts[0] <= 301_000


@pytest.mark.parametrize('age_on_open', [True, False], ids=['old-on-load', 'ages-after-failure'])
def test_old_feed_says_paused(tmp_path, age_on_open):
    feed = model(age=(181 if age_on_open else 179) * 60, areas=['East Garnet'])
    frame = rendered(tmp_path, lambda count: json_reply(feed) if count == 1 else (503, b''),
                     budget=4000 if age_on_open else REFRESH_BUDGET)
    first = next(state for state in frame['states'] if state['events'])
    last = frame['states'][-1]
    assert ('Updates paused' in first['status']) == age_on_open
    assert 'Updates paused' in last['status'] and last['events'] == first['events']
    assert 'Last update' in last['updated'] and last['updated'] == first['updated']
    assert any(value == feed['updated_at'] for value, _ in frame['times'])
    if not age_on_open:
        assert 'refresh' in last['status'].lower()


@pytest.mark.parametrize('scenario', ['http', 'network', 'broken-json', 'committed-empty', 'future',
                                     'missing', 'rollover', 'later-http', 'later-json', 'later-invalid',
                                     'later-missing-time', 'later-future',
                                     'no-events-key', 'non-array', 'invalid-entry',
                                     'later-no-events-key', 'later-non-array', 'later-invalid-entry',
                                     'later-mixed-entries'])
def test_feed_failures_are_honest(tmp_path, scenario):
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
    final = frame['states'][-1]
    if later_malformed or scenario in ('later-http', 'later-json'):
        previous = next(state for state in frame['states'] if state['events'])
        assert 'refresh' in final['status'].lower() and 'unavailable' not in final['status'].lower()
        assert final['events'] == previous['events'] and final['updated'] == previous['updated']
        assert 'Updates paused' not in previous['status']
        assert ('Updates paused' in final['status']) == later_malformed
    else:
        assert 'unavailable' in final['status'].lower() and final['events'] == [] and not final['updated']
    assert frame['statusRole'] == 'status'


def test_empty_and_unsafe_feed(tmp_path):
    empty = rendered(tmp_path, lambda _: json_reply(model()))['states'][-1]
    assert 'none were reported recently' in empty['status'].lower() and not empty['events']
    area = '<b data-unsafe>Jasper Avenue</b>'
    frame = rendered(tmp_path, lambda _: json_reply(model(areas=[area] * 6)))
    assert len(frame['states'][-1]['events']) == 5
    assert area in frame['states'][-1]['events'][0]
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
    assert all('Structure fire call' in event for event in frame['states'][-1]['events'])
    assert all(word in frame['notice'].lower() for word in ('scanner', 'information only', 'incomplete',
                                                           'unconfirmed', 'not for emergencies', '911'))


def test_layout_fits_widths(tmp_path):
    widths = (375, 768, 1440)
    frames, _, _ = browse(tmp_path, lambda _: json_reply(model(areas=['East Garnet'])), widths=widths)
    for width in widths:
        frame = frames[str(width)]
        assert frame['width'] == width and frame['scrollWidth'] <= width, f'Layout overflows at {width}px'
        assert frame['phone'], f'Header phone is not visible at {width}px'


def test_page_is_self_contained(tmp_path):
    required = {'/styles.css', '/fires.js', '/incidents.json', '/logo.png', '/fonts/plus-jakarta-sans-latin.woff2'}
    assert all((ROOT / path.lstrip('/')).is_file() for path in required), 'A homepage asset is missing'
    frames, origin, _ = browse(tmp_path, lambda _: json_reply(model()))
    frame = frames['900']
    urls = {url for url, _ in frame['resources']}
    assert all(url.startswith(origin + '/') for url in urls)
    paths = {url.removeprefix(origin) for url in urls}
    assert required <= paths
    assert all((ROOT / path.lstrip('/')).is_file() for path in paths)
    assert frame['images'] and all(loaded for _, loaded in frame['images']) and frame['font']
    assert frame['panelNames'] == ['hero', 'about', 'packout', 'cleaning', 'storage', 'packback']


def test_existing_links_kept(tmp_path):
    required = {
        'tel:9182009222', 'https://maps.app.goo.gl/B7iq4xRLAgbKBYXF7', '/privacy',
        'https://crspackout.com/tulsa', 'https://crspackout.com/packout/',
        'https://crspackout.com/cleaning-and-restoration/', 'https://crspackout.com/services/',
        'https://crspackout.com/storage/', 'https://crspackout.com/packback/',
        'https://crspackout.com/digital-inventory/',
    }

    class Anchors(HTMLParser):
        hrefs = set()

        def handle_starttag(self, tag, attrs):
            if tag == 'a':
                self.hrefs.add(dict(attrs).get('href'))

    parser = Anchors()
    parser.feed((ROOT / 'index.html').read_text())
    assert required <= parser.hrefs
    frame = rendered(tmp_path, lambda _: json_reply(model()))
    links = dict(frame['anchors'])
    assert required <= links.keys()
    office = links['https://maps.app.goo.gl/B7iq4xRLAgbKBYXF7']
    assert '2640 N Darlington Avenue' in office and 'Tulsa, OK 74115' in office
    assert 'More Information' in links['https://crspackout.com/tulsa']
    assert links['tel:9182009222'] == '(918) 200-9222' and links['/privacy'] == 'Privacy'
