import json
import datetime as dt
import os
from pathlib import Path
import re
import subprocess

import pytest

from conftest import cli


def publish(scanner, tmp_path):
    out = tmp_path / 'public feed #?.json'
    result = cli('--db', scanner.path, '--out', out)
    assert result.returncode == 0, result.stderr.decode()
    assert not result.stdout and not result.stderr
    return json.loads(out.read_bytes())


def test_selects_latest_five_structure_fires(scanner, tmp_path):
    scanner.recording('clip', 90)
    times = [scanner.call(f'fire-{index}', age=3600 + index * 60,
                          quiet=1800 if index == 1 else 2100, posted=index % 2 == 0)
             for index in reversed(range(7))]
    scanner.call('water', age=3550, kind='water')
    scanner.call('pending', age=3500, qualification='unclassified')
    scanner.call('cancelled', age=3450, qualification='disqualified', posted=True)
    scanner.call('ongoing', age=3400, quiet=1795)
    assert [event['occurred_at'] for event in publish(scanner, tmp_path)['events']] == times[::-1][:5]


def test_merges_repeat_addresses(scanner, tmp_path):
    scanner.recording('clip', 90)
    address = '4321 East Garnet Street'
    earliest = scanner.call('earliest', address, age=200000)
    scanner.call('boundary', '  4321 EAST   garnet   Street ', age=200000 - 86400)
    later = scanner.call('later', address, age=200000 - 86401)
    scanner.call('later-repeat', address, age=30000)
    scanner.call('cancelled-older', address, age=210000, qualification='disqualified')
    scanner.call('still-active', address, age=3800, quiet=30)
    unknown = scanner.call('missing', age=8000)
    blank = scanner.call('blank', '   ', age=7800)
    other_unknown = scanner.call('other-missing', age=7500)
    events = publish(scanner, tmp_path)['events']
    assert [event['occurred_at'] for event in events] == [other_unknown, blank, unknown, later, earliest]


@pytest.mark.parametrize(('address', 'area'), [
    ('8327 East 21st', '8300 block of East 21st'),
    ('12 West Pearl Lane', 'West Pearl Lane'),
    ('0 North 3', 'North 3'),
    ('12345 N Blue Heron Rd W', '12300 block of N Blue Heron Rd W'),
    ('  red   maple Avenue  ', 'red maple Avenue'),
    ('North Garnet', 'North Garnet'),
    ('42 South Blue Lark', 'South Blue Lark'),
    ('4302 East Amber Finch', '4300 block of East Amber Finch'),
    ('Cedar Street South', 'Cedar Street South'),
    ('23rd Avenue', '23rd Avenue'),
    ('101 Street', '101 Street'),
    *[(address, 'Location not reported') for address in (
        None, ' ', 'Garnet', '123456 East Pearl', '1234 5678 Ave', '1200 East 2333rd',
        '101-102 Pearl Street', '2200 Pearl Street, North', '1600 N W Pearl Ave',
        '9300 West Garnet Road West', '9300 East Garnet Road West', 'North Road',
        '1200 South Street', '1200 Pearl Rd St', '1200 Pearl Street left', '1200 Right Street',
        '1200 Pearl Avenue and Garnet Road', '1200 Pearl and Road', 'Pearl & Garnet Rd',
        '1200 Unit Road', 'Pearl Apt Street', '1200 Pearl St Apartment', 'Pearl Suite Rd',
        '1200 Lot Drive', 'Orchard Church Road', 'Orchard School Rd', 'Hill Park Street',
        'Pearl Hospital Avenue', 'Fire Station Rd', '2 1 4 Road', 'North 3th Street',
        'East Maple Apts', '4302 East Maple Apts', 'East Maple Aptmt', 'East Maple Aptmts',
        'East Maple Suites', 'East Maple Condos', 'East Maple Condominium', 'East Maple Duplex',
        'East Maple Duplexes', 'East Maple Townhome', 'East Maple Townhomes', 'East Maple Townhouses',
        'East Maple Elem', 'East Maple HS', 'East Maple Zoo', 'East Maple Rec', 'East Maple YMCA',
        'East Maple Bldgs', 'East Maple Ctr', 'East Maple Apts Road', '4302 East \u212aestrel Road',
    )],
])
def test_area_never_exact(scanner, tmp_path, address, area):
    scanner.call('call', address)
    assert publish(scanner, tmp_path)['events'][0]['area'] == area


def test_feed_has_no_private_fields(scanner, tmp_path):
    updated_at = scanner.recording('clip', 90)
    happened = scanner.call('call', '5399 West Jasper Street', message='SYNTHETIC-MESSAGE-ID')
    scanner.write('insert into incident_folders values (?, ?, ?)', 'call', '/synthetic/private', scanner.now)
    scanner.write('''insert into sections (id, analysis_id, recording_id, transcript_id, idx,
        segment_ids_json, quote, incident_related, proposed_decision, link_status, created_at)
        values ('section', 'clip', 'clip', 'clip', 0, '[0]', 'Synthetic dispatch', 1,
        'attach', 'linked', ?)''', scanner.now)
    scanner.write('''insert into facts (id, section_id, field, value_json, status,
        segment_ids_json, quote, created_at) values ('fact', 'section', 'unit', '"TEST-ENGINE"',
        'reported', '[0]', 'Synthetic dispatch', ?)''', scanner.now)
    scanner.write('''insert into observations (id, incident_id, section_id, fact_id, field,
        value_json, status, link_status, quote, segment_ids_json, material, created_at)
        values ('obs', 'call', 'section', 'fact', 'unit', '"TEST-ENGINE"', 'reported', 'linked',
        'Synthetic dispatch', '[0]', 1, ?)''', scanner.now)
    assert publish(scanner, tmp_path) == {'updated_at': updated_at, 'events': [
        {'occurred_at': happened, 'area': '5300 block of West Jasper Street'}]}


def test_updated_at_tracks_scanner(scanner, tmp_path):
    scanner.recording('new-but-unprocessed', 10, analyzed=False)
    assert publish(scanner, tmp_path)['updated_at'] is None
    newest_analyzed = scanner.recording('newest-analyzed', 900)
    scanner.recording('older-analyzed-inserted-last', 1800)
    assert publish(scanner, tmp_path)['updated_at'] == newest_analyzed


def test_database_opened_read_only(scanner, tmp_path):
    scanner.call('call', '1234 East 21st')
    before = scanner.path.read_bytes()
    result = cli('--db', scanner.path, '--out', tmp_path / 'feed.json', wrapper='''
import runpy, sqlite3, sys
checked = False
connection = None
publisher = sys.argv[1]
def audit(event, args):
    global connection
    if event == 'sqlite3.connect/handle':
        connection = args[0]
def probe(frame, event, arg):
    global checked
    if frame.f_code.co_filename != publisher:
        return None
    if event == 'line' and connection is not None and not checked:
        try:
            connection.execute('delete from incidents')
        except sqlite3.OperationalError as error:
            assert error.sqlite_errorcode == sqlite3.SQLITE_READONLY
            connection.rollback()
            checked = True
        else:
            raise AssertionError('SQLite permitted a write')
    return probe
sys.addaudithook(audit)
sys.settrace(probe)
sys.argv.pop(0)
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit as error:
    assert error.code == 0
assert checked, 'No real SQLite connection verified'
''')
    assert result.returncode == 0, result.stderr.decode()
    assert scanner.path.read_bytes() == before
    result = cli('--db', scanner.path, '--out', scanner.path)
    assert result.returncode != 0 and result.stderr.strip() == b'Could not write feed file.'
    assert scanner.path.read_bytes() == before


FAKE_FTP = '''
import ftplib, json, os, runpy, ssl, sys
from pathlib import Path
mode = os.environ['FAKE_FTP_MODE']
trace = []

class FakeFTP:
    def __init__(self, *, context, timeout):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        assert 0 < timeout <= 60
        trace.append('tls')
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return False
    def connect(self, host):
        assert host == 'pixie-ss1-ftp.porkbun.com'
        trace.append('connect')
    def login(self, user, password):
        assert user == 'tulsacrs.com' and password == 'SYNTHETIC-FTP-SECRET'
        trace.append('login')
        if mode == 'login':
            raise ftplib.error_perm('SYNTHETIC-FTP-SECRET at 6942 Garnet Road')
    def prot_p(self):
        trace.append('prot_p')
    def cwd(self, path):
        assert path == '/'
        trace.append('root')
    def storbinary(self, command, stream):
        assert command == 'STOR incidents.json'
        self.payload = stream.read()
        Path(os.environ['FAKE_FTP_PAYLOAD']).write_bytes(self.payload)
        trace.append('store')
    def retrbinary(self, command, callback):
        assert command == 'RETR incidents.json'
        trace.append('retrieve')
        callback(self.payload[:8]); callback(self.payload[8:])
        if mode == 'mismatch':
            callback(b' ')

ftplib.FTP_TLS = FakeFTP
sys.argv.pop(0)
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
finally:
    Path(os.environ['FAKE_FTP_TRACE']).write_text(json.dumps(trace))
'''


def ftp_cli(scanner, tmp_path, mode, *args):
    trace = tmp_path / 'ftp-trace.json'
    payload = tmp_path / 'uploaded.json'
    env = dict(os.environ, HOME=str(tmp_path), FAKE_FTP_TRACE=str(trace),
               FAKE_FTP_PAYLOAD=str(payload), FAKE_FTP_MODE=mode,
               PORKBUN_FTP_PASSWORD='SYNTHETIC-FTP-SECRET')
    if mode == 'no-password':
        env.pop('PORKBUN_FTP_PASSWORD')
    result = cli(*args, wrapper=FAKE_FTP, env=env)
    return result, json.loads(trace.read_text()), payload


def test_upload_sends_only_feed(scanner, tmp_path):
    default = tmp_path / 'Projects/sds200-recorder/pipeline-data/pipeline.sqlite3'
    default.parent.mkdir(parents=True)
    scanner.call('call', '4321 East Garnet Street')
    scanner.recording('clip', 120)
    local = tmp_path / 'public feed.json'
    result, trace, uploaded = ftp_cli(scanner, tmp_path, 'success', '--db', scanner.path, '--out', local)
    assert result.returncode == 0 and trace == [] and not uploaded.exists()
    default.write_bytes(scanner.path.read_bytes())
    result, trace, uploaded = ftp_cli(scanner, tmp_path, 'success')
    assert result.returncode == 0 and not result.stdout and not result.stderr
    assert trace == ['tls', 'connect', 'login', 'prot_p', 'root', 'store', 'retrieve']
    assert uploaded.read_bytes() == local.read_bytes()


@pytest.mark.parametrize(('mode', 'reason', 'trace'), [
    ('no-db', b'Could not read scanner database.', []),
    ('no-password', b'FTP password is not configured.', []),
    ('login', b'Could not upload or verify feed.', ['tls', 'connect', 'login']),
    ('mismatch', b'Could not upload or verify feed.',
     ['tls', 'connect', 'login', 'prot_p', 'root', 'store', 'retrieve']),
])
def test_failures_are_safe(scanner, tmp_path, mode, reason, trace):
    scanner.call('call', '6942 Garnet Road')
    path = tmp_path / 'nonexistent.sqlite3' if mode == 'no-db' else scanner.path
    result, actions, _ = ftp_cli(scanner, tmp_path, mode, '--db', path, '--upload')
    assert result.returncode != 0 and not result.stdout and result.stderr.strip() == reason
    assert actions == trace and (mode != 'no-db' or not path.exists())


@pytest.mark.parametrize('live', [False, True], ids=['synthetic', 'live'])
def test_live_database_feed(live, tmp_path):
    if live:
        database = Path.home() / 'Projects/sds200-recorder/pipeline-data/pipeline.sqlite3'
        if not database.is_file():
            pytest.skip('Live scanner database is not present.')
    else:
        from conftest import Scanner
        scanner = Scanner(tmp_path / 'synthetic.sqlite3')
        scanner.recording('clip', 120)
        scanner.call('call', '6942 Garnet Road')
        database = scanner.path

    out = tmp_path / 'feed.json'
    try:
        result = cli('--db', database, '--out', out, timeout=30)
    except (OSError, TimeoutError, subprocess.TimeoutExpired):
        pytest.fail('Read-only publisher could not complete.', pytrace=False)
    if result.returncode or result.stdout or result.stderr:
        pytest.fail('Read-only publisher failed.', pytrace=False)

    def is_utc(value):
        return isinstance(value, str) and value.endswith('Z') and dt.datetime.fromisoformat(value)

    def is_public_area(area):
        if area == 'Location not reported':
            return True
        block = re.fullmatch(r'([1-9][0-9]{0,2}00) block of (.+)', area)
        street = block[2] if block else area
        tokens = street.split()
        digits = [token for token in tokens if any(char.isdigit() for char in token)]
        return (bool(re.fullmatch(r'[A-Za-z0-9 ]+', street)) and 2 <= len(tokens) <= 5
                and len(digits) <= 1
                and (not digits or bool(re.fullmatch(r'[0-9]{1,3}(?:st|nd|rd|th)?', digits[0]))
                     and (digits[0] != tokens[0] or len(tokens) == 2)))

    try:
        model = json.loads(out.read_bytes())
        valid = (set(model) == {'updated_at', 'events'}
                 and (model['updated_at'] is None or is_utc(model['updated_at']))
                 and isinstance(model['events'], list) and len(model['events']) <= 5
                 and all(set(event) == {'occurred_at', 'area'} and is_utc(event['occurred_at'])
                         and is_public_area(event['area']) for event in model['events']))
        if valid:
            times = [is_utc(event['occurred_at']) for event in model['events']]
            valid = times == sorted(times, reverse=True)
    except (OSError, TypeError, ValueError, AttributeError, KeyError):
        valid = False
    finally:
        out.unlink(missing_ok=True)
    if not valid:
        pytest.fail('Public feed failed schema or area validation.', pytrace=False)
