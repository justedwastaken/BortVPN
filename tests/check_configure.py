import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bort_engine import BortEngine  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    e = BortEngine()
    e.dir = Path(tmp)
    e.account_path = e.dir / "account.json"
    e.codes_path = e.dir / "login_codes.json"
    from bort_engine import BortError

    good_pw = "AAECAwQFBgcICQoLDA0ODw=="  # base64 of 16 bytes (SS2022 key format)
    e._account = {"username": "", "uuid": "test-uuid-1234", "server": {}}

    try:  # the exact bug the user hit: empty server block -> friendly error, not sing-box-speak
        e._current_config()
        raise AssertionError("should have raised")
    except BortError as exc:
        assert "No BortVPN server attached" in str(exc), exc
        print("PASS missing server -> friendly 'No BortVPN server attached' error")

    try:
        e.configure_server("PUBKEY")
        raise AssertionError("should have raised")
    except BortError as exc:
        assert "24-character base64" in str(exc), exc
        print("PASS malformed server password rejected at configure time")

    a = e.configure_server(good_pw, "de.bortmc.de")
    assert a["uuid"] == "test-uuid-1234", a
    assert a["server"]["password"] == good_pw, a
    assert a["server"]["host"] == "de.bortmc.de", a
    print("PASS configure_server: uuid preserved, server block saved")
