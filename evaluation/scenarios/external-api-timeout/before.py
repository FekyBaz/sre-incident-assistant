"""Checkout handler, before the regression."""

import requests


def charge(cart):
    response = requests.post("https://payments.internal/charge", json=cart, timeout=5)
    return response.json()
