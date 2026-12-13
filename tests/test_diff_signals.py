from app.tools.diff_signals import analyze_patch, summarize

REGRESSION_PATCH = """--- app.py ---
@@ -1,6 +1,10 @@
 def get_orders_with_items(db, order_ids):
     orders = db.fetch_orders(order_ids)
-    items_by_order = db.fetch_items_for_orders(order_ids)
+
+    # Intentional regression: one database query per order.
     for order in orders:
-        order["items"] = items_by_order.get(order["id"], [])
+        order["items"] = db.fetch_items(order["id"])
+
     return orders
"""

DICT_LOOKUP_PATCH = """--- app.py ---
@@ -1,6 +1,7 @@
 def get_orders_with_items(db, order_ids):
     orders = db.fetch_orders(order_ids)
+    items_by_order = db.fetch_items_for_orders(order_ids)
     for order in orders:
-        order["items"] = []
+        order["items"] = items_by_order.get(order["id"], [])
     return orders
"""


def test_database_call_inside_loop_is_detected_with_a_line_number():
    signals = analyze_patch(REGRESSION_PATCH)
    kinds = [signal.kind for signal in signals]
    assert "db_call_in_loop" in kinds
    signal = next(s for s in signals if s.kind == "db_call_in_loop")
    assert signal.file == "app.py"
    assert signal.line == 6
    assert "fetch_items" in signal.snippet
    assert "one round trip per iteration" in signal.detail


def test_dict_lookup_inside_loop_is_not_flagged():
    signals = analyze_patch(DICT_LOOKUP_PATCH)
    assert "db_call_in_loop" not in [signal.kind for signal in signals]


def test_loop_header_may_be_unchanged_context():
    """The loop line is often untouched; the call inside it is what changed."""
    patch = """--- handler.py ---
@@ -10,4 +10,4 @@
     for row in rows:
-        value = cache_lookup(row)
+        value = session.execute(row)
     return value
"""
    kinds = [signal.kind for signal in analyze_patch(patch)]
    assert "db_call_in_loop" in kinds


def test_removed_timeout_is_flagged_and_added_timeout_is_not():
    removed = """--- client.py ---
@@ -3,2 +3,2 @@
-    response = http.get(url, timeout=5)
+    response = http.get(url)
"""
    added = """--- client.py ---
@@ -3,2 +3,2 @@
-    response = http.get(url)
+    response = http.get(url, timeout=5)
"""
    assert "timeout_weakened" in [signal.kind for signal in analyze_patch(removed)]
    assert "timeout_weakened" not in [signal.kind for signal in analyze_patch(added)]


def test_unbounded_retry_without_sleep_is_flagged():
    patch = """--- worker.py ---
@@ -1,2 +1,5 @@
+    while True:
+        result = client.send(payload)
+
     return result
"""
    assert "unbounded_retry" in [signal.kind for signal in analyze_patch(patch)]


def test_resource_limit_and_config_changes_are_flagged():
    pool = """--- db.py ---
@@ -1,1 +1,1 @@
-POOL_SIZE = 5
+POOL_SIZE = 1
"""
    config = """--- config/production.yaml ---
@@ -1,1 +1,1 @@
-timeout: 5
+timeout: 0
"""
    assert "resource_limit_change" in [signal.kind for signal in analyze_patch(pool)]
    assert "config_file_changed" in [signal.kind for signal in analyze_patch(config)]


def test_summary_is_empty_when_nothing_is_found():
    assert summarize(analyze_patch("--- a.py ---\n@@ -1 +1 @@\n-x = 1\n+x = 2\n")) == (
        "no known regression shape detected in the changed code"
    )


GROWING_CACHE_PATCH = """--- app.py ---
@@ -1,3 +1,8 @@
+CACHE = {}
+
+
 def handle(user_id, payload):
+    CACHE[user_id] = payload
     return payload
"""

EVICTING_CACHE_PATCH = """--- app.py ---
@@ -1,3 +1,10 @@
+CACHE = {}
+
+
 def handle(user_id, payload):
+    if len(CACHE) > 1000:
+        CACHE.pop(next(iter(CACHE)))
+    CACHE[user_id] = payload
     return payload
"""

LOCAL_DICT_PATCH = """--- app.py ---
@@ -1,3 +1,7 @@
 def handle(user_id, payload):
+    seen = {}
+    seen[user_id] = payload
     return payload
"""

INSTANCE_CACHE_WITH_BOUND_PATCH = """--- app.py ---
@@ -1,3 +1,9 @@
 class Handler:
     def __init__(self):
+        self.cache = {}
+
+    def handle(self, user_id, payload):
+        self.cache[user_id] = payload
+        del self.cache[user_id]
         return payload
"""


def test_growing_module_cache_is_detected():
    signals = analyze_patch(GROWING_CACHE_PATCH)
    growth = [signal for signal in signals if signal.kind == "unbounded_growth"]
    assert len(growth) == 1
    assert growth[0].file == "app.py"
    assert growth[0].line == 5
    assert "created at line 1" in growth[0].detail


def test_cache_with_an_eviction_is_not_flagged():
    kinds = [signal.kind for signal in analyze_patch(EVICTING_CACHE_PATCH)]
    assert "unbounded_growth" not in kinds


def test_dict_rebuilt_inside_a_function_is_not_flagged():
    kinds = [signal.kind for signal in analyze_patch(LOCAL_DICT_PATCH)]
    assert "unbounded_growth" not in kinds


def test_instance_cache_with_a_removal_is_not_flagged():
    kinds = [signal.kind for signal in analyze_patch(INSTANCE_CACHE_WITH_BOUND_PATCH)]
    assert "unbounded_growth" not in kinds


COMMENTED_SLEEP_PATCH = """--- app.py ---
@@ -1,3 +1,9 @@
 def charge(cart):
+    # retry with no sleep, the provider usually answers on the second try
+    while True:
+        try:
+            return attempt(cart)
+        except TimeoutError:
+            continue
"""


def test_a_comment_mentioning_sleep_does_not_disable_the_retry_check():
    kinds = [signal.kind for signal in analyze_patch(COMMENTED_SLEEP_PATCH)]
    assert "unbounded_retry" in kinds
