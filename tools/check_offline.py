#!/usr/bin/env python3
"""Run the repository test suite with live network and secret uploads disabled."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


SITE_CUSTOMIZE = r'''
import ipaddress
import socket

_real_connect = socket.socket.connect
_real_create_connection = socket.create_connection

def _allowed(host):
    if host in {'localhost', ''}:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback

def _check(address):
    host = address[0] if isinstance(address, tuple) else address
    if not _allowed(host):
        raise OSError(f'non-loopback network access blocked: {host}')

def _connect(self, address):
    _check(address)
    return _real_connect(self, address)

def _create_connection(address, *args, **kwargs):
    _check(address)
    return _real_create_connection(address, *args, **kwargs)

socket.socket.connect = _connect
socket.create_connection = _create_connection
'''


def main():
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.pop('PORKBUN_FTP_PASSWORD', None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    with tempfile.TemporaryDirectory(prefix='tulsacrs-offline-') as temporary:
        guard = Path(temporary) / 'sitecustomize.py'
        guard.write_text(SITE_CUSTOMIZE)
        existing = env.get('PYTHONPATH')
        env['PYTHONPATH'] = str(guard.parent) if not existing else str(guard.parent) + os.pathsep + existing
        command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *sys.argv[1:]]
        return subprocess.run(command, cwd=root, env=env).returncode


if __name__ == '__main__':
    raise SystemExit(main())
