"""Database pool, after the regression.

The pool was raised to fix "slow queries". The database allows 100 connections
in total, so four replicas now try to hold 800.
"""

from db.pool import Pool

POOL_SIZE = 200


def make_pool():
    return Pool(size=POOL_SIZE)
