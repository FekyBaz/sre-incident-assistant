"""Database pool, before the regression."""

from db.pool import Pool

POOL_SIZE = 20


def make_pool():
    return Pool(size=POOL_SIZE)
