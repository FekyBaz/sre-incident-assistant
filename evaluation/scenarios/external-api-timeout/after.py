"""Checkout handler, after the regression.

The retry was added to ride out the provider's bad afternoons. It has no attempt
cap and nothing between attempts, so a slow provider holds every request thread.
"""

import requests
from requests import Timeout


def _attempt(cart):
    response = requests.post("https://payments.internal/charge", json=cart, timeout=5)
    return response.json()


def charge(cart):
    while True:
        try:
            return _attempt(cart)
        except Timeout:
            continue
