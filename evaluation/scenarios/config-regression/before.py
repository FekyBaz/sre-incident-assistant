"""Startup path, unchanged by the regression."""

from database import connect


def start(config):
    return connect(config["database"])
