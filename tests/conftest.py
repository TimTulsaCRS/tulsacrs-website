import datetime as dt
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]
PUBLISHER = ROOT / 'tools/publish_fires.py'


def utc(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat().replace('+00:00', 'Z')


def cli(*args, wrapper=None, timeout=10, env=None):
    command = [str(PUBLISHER)] if wrapper is None else ['-c', wrapper, str(PUBLISHER)]
    return subprocess.run([sys.executable, *command, *map(str, args)], cwd=ROOT,
                          capture_output=True, timeout=timeout, env=env)


class Scanner:
    def __init__(self, path):
        self.path = path
        self.now = int(time.time())
        with sqlite3.connect(path) as db:
            db.executescript(Path(__file__).with_name('scanner-schema.sql').read_text())

    def write(self, query, *params):
        with sqlite3.connect(self.path) as db:
            db.execute('pragma foreign_keys=on')
            db.execute(query, params)

    def call(self, key, address=None, age=7200, quiet=3600, kind='structure_fire',
             qualification='qualifying', posted=False, message=None):
        first = self.now - age
        self.write('''insert into incidents (
            id, address, event_type, qualification_status, first_observed_at,
            last_observed_at, first_report_sent_at, report_message_id, created_at, updated_at
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', key, address, kind, qualification,
                   first, self.now - quiet, first if posted else None, message, first, self.now)
        return utc(first)

    def recording(self, key, age, analyzed=True):
        epoch = self.now - age
        self.write('''insert into recordings (
            id, path, sidecar_path, source_version, wav_sha256, sidecar_sha256, wav_size,
            wav_mtime_ns, sidecar_size, sidecar_mtime_ns, source_start_epoch, raw_metadata_json,
            created_at, updated_at) values (?, ?, ?, 'synthetic', 'wav', 'sidecar', 64000,
            123, 100, 123, ?, '{}', ?, ?)''', key, f'{key}.wav', f'{key}.json', epoch, epoch, epoch)
        if analyzed:
            self.write('''insert into transcripts (id, recording_id, text, adapter, model,
                settings_json, original_sha256, status, created_at)
                values (?, ?, 'Synthetic dispatch', 'synthetic', 'test', '{}', 'wav', 'complete', ?)''',
                       key, key, epoch)
            self.write('''insert into analyses (id, recording_id, transcript_id, model,
                status, output_json, created_at) values (?, ?, ?, 'test', 'complete', '{}', ?)''',
                       key, key, key, epoch)
        return utc(epoch)


@pytest.fixture
def scanner(tmp_path):
    return Scanner(tmp_path / 'scanner & space #?%.sqlite3')
