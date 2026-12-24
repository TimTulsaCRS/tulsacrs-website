#!/usr/bin/env python3
"""Publish the scanner's public structure-fire summary."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import ftplib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import tempfile
import time


UNKNOWN = 'Location not reported'
QUIET_SECONDS = 30 * 60
REPEAT_SECONDS = 24 * 60 * 60
UPLOAD_ERRORS = ftplib.all_errors + (ValueError,)
NORTH_SOUTH = frozenset('n north s south'.split())
EAST_WEST = frozenset('e east w west'.split())
DIAGONAL = frozenset('ne northeast nw northwest se southeast sw southwest'.split())
DIRECTIONS = NORTH_SOUTH | EAST_WEST | DIAGONAL
SUFFIXES = frozenset('''st street ave av avenue pl place rd road dr drive ln lane
    blvd boulevard ct court cir circle ter terrace way trl trail pkwy parkway
    hwy highway sq square loop aly alley'''.split())
PRIVATE_CUES = frozenset('''apt apts aptmt aptmts apartment apartments unit units ste suite suites lot lots
    condo condos condominium condominiums duplex duplexes townhome townhomes townhouse townhouses
    building buildings bldg bldgs floor fl room rm trailer trlr space spc church chapel school schools elem hs academy
    college university hospital clinic station fire center centre ctr plaza mall shop
    store market park playground hotel motel inn temple mosque synagogue club zoo rec ymca
    complex residence office offices garage warehouse library cemetery restaurant
    museum campus gym hall arena stadium shelter barn depot left right upper lower
    front rear side corner and or at near between across from behind beside opposite
    junction intersection block mile marker exit'''.split())


def street_name(words):
    if not 1 <= len(words) <= 2:
        return False
    if len(words) == 1:
        ordinal = re.fullmatch(r'([0-9]{1,3})(st|nd|rd|th)?', words[0])
        if ordinal:
            digits, ending = ordinal.groups()
            number = int(digits)
            suffix = 'th' if 11 <= number % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
            return ending is None or ending == suffix
    return all(re.fullmatch(r'[a-z]+', word) and word not in DIRECTIONS | SUFFIXES | PRIVATE_CUES
               for word in words)


def street_shape(words):
    leading = words[0] if words and words[0] in DIRECTIONS else None
    if leading:
        words = words[1:]
    trailing = words[-1] if words and words[-1] in DIRECTIONS else None
    if trailing:
        words = words[:-1]
    if leading and trailing and not (
        (leading in NORTH_SOUTH and trailing in EAST_WEST)
        or (leading in EAST_WEST and trailing in NORTH_SOUTH)
    ):
        return False
    if words and words[-1] in SUFFIXES:
        return street_name(words[:-1])
    return bool(leading and not trailing and street_name(words))


def public_area(address):
    tokens = (address or '').split()
    if any(not re.fullmatch(r'[A-Za-z0-9]+', token) for token in tokens):
        return UNKNOWN
    words = [token.lower() for token in tokens]
    if words and re.fullmatch(r'[0-9]{1,5}', words[0]) and street_shape(words[1:]):
        number = int(words[0])
        street = ' '.join(tokens[1:])
        return f'{number // 100 * 100} block of {street}' if number >= 100 else street
    if street_shape(words):
        return ' '.join(tokens)
    return UNKNOWN


def default_db():
    return Path.home() / 'Projects/sds200-recorder/pipeline-data/pipeline.sqlite3'


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace('+00:00', 'Z')


def select_calls(db, now):
    anchors = {}
    latest = []
    for occurred, address in db.execute('''
        SELECT first_observed_at, address FROM incident_history
        WHERE event_type = 'structure_fire' AND qualification_status = 'qualifying'
          AND last_observed_at <= ? AND first_observed_at IS NOT NULL
        ORDER BY first_observed_at, address
    ''', (now - QUIET_SECONDS,)):
        key = ' '.join((address or '').split()).casefold()
        if key:
            if key in anchors and occurred - anchors[key] <= REPEAT_SECONDS:
                continue
            anchors[key] = occurred
        latest.append((occurred, address))
        if len(latest) > 5:
            latest.pop(0)
    return reversed(latest)


def make_feed(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.execute('BEGIN')
        events = [{'occurred_at': utc(occurred), 'area': public_area(address)}
                  for occurred, address in select_calls(db, time.time())]
        newest, = db.execute('''
            SELECT MAX(recordings.source_start_epoch) FROM recordings
            WHERE EXISTS (SELECT 1 FROM analyses WHERE analyses.recording_id = recordings.id)
        ''').fetchone()
    return {'updated_at': utc(newest) if newest is not None else None, 'events': events}


def write_local(path, payload):
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False)
    temporary = Path(file.name)
    try:
        with file:
            file.write(payload)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def upload(payload, password):
    with ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=30) as ftp:
        ftp.connect('pixie-ss1-ftp.porkbun.com')
        ftp.login('tulsacrs.com', password)
        ftp.prot_p()
        ftp.cwd('/')
        ftp.storbinary('STOR incidents.json', io.BytesIO(payload))
        received = bytearray()
        ftp.retrbinary('RETR incidents.json', received.extend)
        return received == payload


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, 'Invalid arguments. See --help.\n')


def fail(message):
    print(message, file=sys.stderr)
    return 1


def main():
    parser = Parser(description=__doc__)
    parser.add_argument('--db', default=default_db(), type=Path)
    parser.add_argument('--out', type=Path, help='Write a local feed file')
    parser.add_argument('--upload', action='store_true', help='Upload the public feed (default without --out)')
    args = parser.parse_args()
    try:
        database = args.db.expanduser().resolve()
        feed = make_feed(database)
        payload = (json.dumps(feed) + '\n').encode()
    except (sqlite3.Error, OSError, RuntimeError, ValueError, OverflowError, TypeError):
        return fail('Could not read scanner database.')
    if args.out is not None:
        try:
            destination = args.out.expanduser()
            protected = {database, *(Path(f'{database}{suffix}') for suffix in ('-wal', '-shm', '-journal'))}
            if destination.resolve() in protected:
                return fail('Could not write feed file.')
            write_local(destination, payload)
        except (OSError, RuntimeError, ValueError):
            return fail('Could not write feed file.')
    if args.upload or args.out is None:
        password = os.environ.get('PORKBUN_FTP_PASSWORD')
        if not password:
            return fail('FTP password is not configured.')
        try:
            if upload(payload, password):
                return 0
        except UPLOAD_ERRORS:
            pass
        return fail('Could not upload or verify feed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
