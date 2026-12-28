"""Profile endpoint, before the regression."""


def handle(user_id, payload, db):
    profile = db.fetch_profile(user_id)
    return {**profile, **payload}
