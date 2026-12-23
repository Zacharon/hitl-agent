"""Test package setup.

Tests in this process open SQLite without waiting for the disk after each commit. That wait only
matters if the computer loses power, which no test here checks. It was most of the suite's run
time. The product code is unchanged, and tests that start a real process, including every kill
test, use its normal setting.
"""

import functools
import sqlite3

_connect = sqlite3.connect


@functools.wraps(_connect)
def _connect_without_disk_wait(*args, **kwargs):
    connection = _connect(*args, **kwargs)
    connection.execute("PRAGMA synchronous = OFF")
    return connection


sqlite3.connect = _connect_without_disk_wait
