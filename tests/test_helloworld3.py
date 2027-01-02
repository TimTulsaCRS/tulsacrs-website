from hashlib import sha256
from html.parser import HTMLParser
import os
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

import pytest

from test_browser import CHROME, json_reply, model, real_time_chrome, site


PAGE = '/helloworld3/'
LOGO = PAGE + 'primaryregistered.png'
LOGO_ALT = 'Content Recovery Specialists, Your Trusted Packout Partner'
RESOURCES = {PAGE + 'styles.css', LOGO, '/fonts/plus-jakarta-sans-latin.woff2'}


@pytest.fixture
def hello_origin():
    if 'HELLOWORLD3_ORIGIN' in os.environ:
        yield os.environ['HELLOWORLD3_ORIGIN'].rstrip('/')
    else:
        with site(lambda _: json_reply(model()), ()) as (origin, _):
            yield origin


def get(url):
    redirects = []

    class Redirects(HTTPRedirectHandler):
        def redirect_request(self, request, response, code, message, headers, new_url):
            redirects.append((request.full_url, new_url, headers))
            return super().redirect_request(request, response, code, message, headers, new_url)

    with build_opener(Redirects()).open(url, timeout=10) as response:
        return response.status, response.url, response.headers, response.read(), redirects


@pytest.fixture
def chrome_page(tmp_path, hello_origin):
    if not CHROME.is_file():
        pytest.skip('Installed Google Chrome not found.')
    with real_time_chrome(tmp_path) as cdp:
        target = cdp('Target.createTarget', {'url': 'about:blank'})['targetId']
        session = cdp('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']

        def command(method, params=None):
            return cdp(method, params, session=session)

        def evaluate(expression):
            result = command('Runtime.evaluate', {
                'expression': expression, 'returnByValue': True, 'awaitPromise': True,
            })
            assert 'exceptionDetails' not in result, result
            return result['result']['value']

        url = hello_origin + PAGE
        navigation = command('Page.navigate', {'url': url})
        assert 'errorText' not in navigation, navigation
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            frame = command('Page.getFrameTree')['frameTree']['frame']
            if (frame['loaderId'] == navigation['loaderId']
                    and evaluate('[location.href, document.readyState]') == [url, 'complete']):
                break
            time.sleep(0.05)
        else:
            pytest.fail(f'Chrome did not finish loading {url}')
        assert evaluate('document.fonts.ready.then(() => document.fonts.status)') == 'loaded'
        yield command, evaluate


def test_address_and_content(hello_origin, chrome_page):
    unslashed = hello_origin + PAGE.rstrip('/')
    canonical = hello_origin + PAGE
    status, url, _, _, redirects = get(unslashed)
    assert [(source, destination) for source, destination, _ in redirects] == [(unslashed, canonical)]
    assert (status, url) == (200, canonical)

    _, evaluate = chrome_page
    frame = evaluate('''(() => {
      const heading = document.querySelector('main h1');
      const header = document.querySelector('header');
      const logo = header.querySelector('img');
      return {
        title: document.title, heading: heading.innerText, text: document.body.innerText.trim(),
        foreground: getComputedStyle(heading).color, body: getComputedStyle(document.body).backgroundColor,
        header: getComputedStyle(header).backgroundColor, logo: logo.currentSrc, alt: logo.alt,
        logoLoaded: logo.complete && logo.naturalWidth > 0 && logo.naturalHeight > 0,
      };
    })()''')
    assert frame == {
        'title': 'Hello World', 'heading': 'Hello World', 'text': 'Hello World',
        'foreground': 'rgb(207, 83, 34)', 'body': 'rgb(255, 247, 242)', 'header': 'rgb(255, 255, 255)',
        'logo': hello_origin + LOGO, 'alt': LOGO_ALT, 'logoLoaded': True,
    }
    status, url, _, data, _ = get(frame['logo'])
    assert (status, url) == (200, hello_origin + LOGO)
    assert sha256(data).hexdigest() == '91b604839ba1c3cd8cca3cd7c9800e0f088605234490dffa891a097e8394899b'


def test_layout_fits_widths(chrome_page):
    command, evaluate = chrome_page
    for width in (1440, 768, 390, 320):
        command('Emulation.setDeviceMetricsOverride', {'width': width, 'height': 900,
                                                       'deviceScaleFactor': 1, 'mobile': False})
        frame = evaluate('''(async () => {
          const header = document.querySelector('header');
          const logo = header.querySelector('img');
          const main = document.querySelector('main');
          const heading = main.querySelector('h1');
          await document.fonts.ready;
          const bounds = node => node.getBoundingClientRect();
          const center = rect => [rect.x + rect.width / 2, rect.y + rect.height / 2];
          const text = document.createRange();
          text.selectNodeContents(heading);
          const style = getComputedStyle(heading);
          return {
            width: innerWidth, scrollWidth: document.scrollingElement.scrollWidth,
            logoWidth: bounds(logo).width, logo: center(bounds(logo)), header: center(bounds(header)),
            heading: center(bounds(heading)), text: center(bounds(text)), main: center(bounds(main)),
            weight: style.fontWeight, size: parseFloat(style.fontSize),
          };
        })()''')
        assert frame['width'] == width and frame['scrollWidth'] <= width, (width, frame)
        assert frame['logoWidth'] == 180, (width, frame)
        assert frame['logo'] == pytest.approx(frame['header'], abs=2), (width, frame)
        assert frame['heading'] == pytest.approx(frame['main'], abs=2), (width, frame)
        assert frame['text'][0] == pytest.approx(frame['main'][0], abs=2), (width, frame)
        assert frame['weight'] == '700' and frame['size'] >= 40, (width, frame)
        if width == 1440 or width <= 390:
            assert frame['size'] == (72 if width == 1440 else 40), (width, frame)


def test_resources_load(hello_origin, chrome_page):
    command, evaluate = chrome_page
    frame = evaluate('''(() => {
      const logo = document.querySelector('header img');
      return {
        resources: Object.fromEntries(performance.getEntriesByType('resource')
          .map(entry => [entry.name, entry.responseStatus ?? null])),
        stylesheets: [...document.styleSheets].map(sheet => sheet.href),
        logoLoaded: logo.complete && logo.naturalWidth > 0 && logo.naturalHeight > 0,
        fontLoaded: [...document.fonts].some(font =>
          font.family.replace(/['"]/g, '') === 'Plus Jakarta Sans' && font.status === 'loaded'),
      };
    })()''')
    for path in sorted(RESOURCES):
        url = hello_origin + path
        assert url in frame['resources'], (url, frame['resources'])
        assert frame['resources'][url] in (None, 0, 200), (url, frame['resources'])
        status, final_url, _, _, redirects = get(url)
        assert (status, final_url, redirects) == (200, url, []), url
    assert hello_origin + PAGE + 'styles.css' in frame['stylesheets'], frame['stylesheets']
    assert frame['logoLoaded'], 'Chrome did not decode the logo'
    assert frame['fontLoaded'], 'Chrome did not load the Plus Jakarta Sans font face'

    command('DOM.enable')
    command('CSS.enable')
    root = command('DOM.getDocument')['root']['nodeId']
    heading = command('DOM.querySelector', {'nodeId': root, 'selector': 'main h1'})['nodeId']
    fonts = command('CSS.getPlatformFontsForNode', {'nodeId': heading})['fonts']
    rendered_fonts = {(font['familyName'], font['isCustomFont']) for font in fonts if font['glyphCount']}
    assert rendered_fonts == {('Plus Jakarta Sans', True)}, fonts


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.base = None
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get('href')
        if href is not None:
            if tag == 'base' and self.base is None:
                self.base = href
            elif tag in ('a', 'area'):
                self.hrefs.append(href)


def test_noindex_no_scripts_or_tracking(hello_origin, chrome_page):
    command, evaluate = chrome_page
    frame = evaluate(r'''(() => ({
      robots: [...document.querySelectorAll('meta[name]')]
        .filter(meta => meta.name.toLowerCase() === 'robots')
        .flatMap(meta => meta.content.toLowerCase().split(/[\s,]+/)),
      scripts: document.querySelectorAll('script').length,
      executable: [...document.querySelectorAll('*')].flatMap(node =>
        [...node.attributes].filter(attr => /^on/i.test(attr.name) || attr.name === 'srcdoc' ||
          /^javascript:/i.test(attr.value.trim().replace(/[\t\n\r]/g, ''))).map(attr => attr.name)),
      resources: performance.getEntriesByType('resource').map(entry => entry.name),
      cookies: document.cookie,
    }))()''')
    assert 'noindex' in frame['robots']
    assert not frame['scripts'] and not frame['executable'], frame
    external = {url for url in frame['resources'] if url != 'data:,' and not url.startswith(hello_origin + '/')}
    assert not external, external
    assert not frame['cookies']
    assert not command('Storage.getCookies')['cookies']

    urls = {hello_origin + path for path in {*RESOURCES, PAGE, PAGE.rstrip('/')}} | set(frame['resources'])
    for url in sorted(urls - {'data:,'}):
        _, final_url, headers, _, redirects = get(url)
        responses = [(source, response_headers) for source, _, response_headers in redirects]
        for target, response_headers in [*responses, (final_url, headers)]:
            assert target.startswith(hello_origin + '/'), target
            assert not response_headers.get_all('Set-Cookie'), target

    origin = urlsplit(hello_origin)
    for path in ('/', '/privacy/'):
        status, url, headers, markup, _ = get(hello_origin + path)
        assert status == 200, url
        links = Links()
        links.feed(markup.decode(headers.get_content_charset() or 'utf-8'))
        base = urljoin(url, links.base or '')
        for href in links.hrefs:
            target = urlsplit(urljoin(base, href))
            same_site = (target.hostname, target.port) == (origin.hostname, origin.port)
            if target.scheme in ('http', 'https') and (same_site or target.hostname == 'tulsacrs.com'):
                assert target.path not in (PAGE, PAGE.rstrip('/')), (url, href)
