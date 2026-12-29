#!/usr/bin/env python3
"""Login-code tests: format, hash-only storage, single redemption."""
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bort_engine import BortEngine, BortError  # noqa: E402

failures = []


def check(label, cond, extra=""):
    print(f"{'PASS' if cond else 'FAIL'}  {label} {extra if not cond else ''}")
    if not cond:
        failures.append(label)


engine = BortEngine()
with tempfile.TemporaryDirectory() as tmp:
    store = Path(tmp) / "login_codes.json"
    codes = engine.generate_login_codes(3, store_path=store)
    check("codes are exactly 10 digits",
          all(re.fullmatch(r"\d{10}", c) for c in codes), codes)
    check("codes are unique", len(set(codes)) == 3, codes)

    raw = store.read_text(encoding="utf-8")
    check("plaintext codes NOT in store file",
          all(c not in raw for c in codes))
    check("store holds only hashes", '"hash"' in raw and '"salt"' in raw)

    account = engine.redeem_login_code(codes[0], store_path=store, save_account=False)
    check("redeem returns pre-seeded uuid", bool(account.get("uuid")), account)
    check("username masks the code", account["username"] == f"code:{codes[0][-4:]}",
          account["username"])

    try:
        engine.redeem_login_code(codes[0], store_path=store, save_account=False)
        check("second redemption rejected", False)
    except BortError as exc:
        check("second redemption rejected", "already-used" in str(exc), str(exc))

    try:
        engine.redeem_login_code("0000000000", store_path=store, save_account=False)
        check("wrong code rejected", False)
    except BortError:
        check("wrong code rejected", True)

    try:
        engine.redeem_login_code("12345", store_path=store, save_account=False)
        check("short code rejected with format hint", False)
    except BortError as exc:
        check("short code rejected with format hint", "10 digits" in str(exc), str(exc))

    more = engine.generate_login_codes(2, store_path=store)
    check("regeneration appends, never reissues", not (set(more) & set(codes)), more)

    # --- the one login number: no username, reusable, replaces everything --
    number = engine.generate_login_number(store_path=store)
    check("login number is 10 digits", bool(re.fullmatch(r"\d{10}", number)), number)
    check("store now holds exactly one entry",
          len(engine._load_codes(store)) == 1)
    check("login number plaintext not in store", number not in store.read_text(encoding="utf-8"))

    acc = engine.login_with_number(number, store_path=store, save_account=False)
    check("login by number needs no username", acc["username"] == "" and bool(acc["uuid"]), acc)
    acc2 = engine.login_with_number(number, store_path=store, save_account=False)
    check("login number is reusable", acc2["uuid"] == acc["uuid"])

    try:
        engine.login_with_number(codes[0], store_path=store, save_account=False)
        check("retired codes no longer log in", False)
    except BortError:
        check("retired codes no longer log in", True)

    try:
        engine.login_with_number("0000000000", store_path=store, save_account=False)
        check("wrong number rejected", False)
    except BortError as exc:
        check("wrong number rejected", "Wrong login number" in str(exc), str(exc))

print()
print("FAILURES:", failures if failures else "none — all green")
sys.exit(1 if failures else 0)
