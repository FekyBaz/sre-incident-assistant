"""Profile endpoint, after the regression.

The response cache was added to save a query per request. Nothing ever removes
an entry, so the process grows with every distinct user it sees.
"""

RESPONSE_CACHE = {}


def handle(user_id, payload, db):
    if user_id in RESPONSE_CACHE:
        return RESPONSE_CACHE[user_id]
    profile = db.fetch_profile(user_id)
    response = {**profile, **payload}
    RESPONSE_CACHE[user_id] = response
    return response
