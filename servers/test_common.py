import os

os.environ.setdefault("MCP_DSN", "postgres://x")
os.environ.setdefault("DEMO_RO_DSN", "postgres://x")
os.environ.setdefault("DEMO_RW_DSN", "postgres://x")

from common import _args_hash, redact  # noqa: E402
from ops_db import is_readonly_sql  # noqa: E402


def test_redact_email_phone_card():
    text, counts = redact("alice.k@futurnex.io called from +91 98765 43210, card 4111 1111 1111 1234, PAN ABCDE1234F")
    assert "alice.k@" not in text and "a***@futurnex.io" in text
    assert "43210" not in text.split("card")[0] or "+91 ***** 3210" in text
    assert "4111 1111 1111" not in text and "**** **** **** 1234" in text
    assert "ABXXXXXXXF" in text
    assert counts == {"email": 1, "card": 1, "pan": 1, "phone": 1}


def test_redact_leaves_ordinary_text():
    text, counts = redact("order 12345 shipped 2026-11-29 to Pune, total 4299.00")
    assert counts == {} and "4299.00" in text


def test_args_hash_is_order_independent():
    assert _args_hash("t", {"a": 1, "b": "x"}) == _args_hash("t", {"b": "x", "a": 1})
    assert _args_hash("t", {"a": 1}) != _args_hash("t", {"a": 2})


def test_readonly_guard_accepts_selects():
    assert is_readonly_sql("SELECT city, count(*) FROM customers GROUP BY 1")
    assert is_readonly_sql("with t as (select 1) select * from t;")
    assert is_readonly_sql("-- comment\nselect 1")


def test_readonly_guard_rejects_writes_and_stacking():
    assert not is_readonly_sql("DELETE FROM customers")
    assert not is_readonly_sql("select 1; drop table customers")
    assert not is_readonly_sql("select * from customers where 1=1 /* */ union select * from pg_shadow; update t set a=1")
    assert not is_readonly_sql("")
    assert not is_readonly_sql("CREATE TABLE x(a int)")
