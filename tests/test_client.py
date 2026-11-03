import httpx
import pytest

from mymoodle.client import MoodleClient, flatten, login_with_password
from mymoodle.errors import MoodleError, NetworkOrSSOError

BASE = "https://moodle.test"


def make(handler) -> MoodleClient:
    return MoodleClient(BASE, "SECRETTOKEN", transport=httpx.MockTransport(handler))


def test_flatten_php_style():
    out = flatten({"events": {"courseids": [5, 6]}, "options": {"userevents": True}, "x": None})
    assert out == {"events[courseids][0]": "5", "events[courseids][1]": "6", "options[userevents]": "1"}


def test_call_sends_token_in_body_not_url():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = req.content.decode()
        return httpx.Response(200, json={"userid": 7})

    assert make(handler).site_info() == {"userid": 7}
    assert "SECRETTOKEN" not in seen["url"]
    assert "wstoken=SECRETTOKEN" in seen["body"]
    assert "wsfunction=core_webservice_get_site_info" in seen["body"]
    assert "moodlewsrestformat=json" in seen["body"]


@pytest.mark.parametrize(
    "code,needle",
    [
        ("invalidtoken", "auth login"),
        ("accessexception", "permissão"),
        ("invalidparameter", "parâmetros"),
        ("webservicesnotenabled", "desativado"),
    ],
)
def test_moodle_errors_are_explained(code, needle):
    c = make(lambda r: httpx.Response(200, json={"exception": "x", "errorcode": code, "message": "m"}))
    with pytest.raises(MoodleError, match=needle):
        c.site_info()


def test_html_response_is_sso_or_captcha_hint():
    c = make(lambda r: httpx.Response(200, text="<html>login</html>", headers={"content-type": "text/html"}))
    with pytest.raises(NetworkOrSSOError, match="SSO ou CAPTCHA"):
        c.site_info()


def test_redirect_is_sso():
    c = make(lambda r: httpx.Response(302, headers={"location": "https://sso.test/"}))
    with pytest.raises(NetworkOrSSOError, match="SSO"):
        c.site_info()


def test_network_down():
    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(NetworkOrSSOError, match="Sem ligação"):
        make(boom).site_info()


def test_events_falls_back_to_upcoming_view():
    def handler(req: httpx.Request) -> httpx.Response:
        if "core_calendar_get_calendar_events" in req.content.decode():
            return httpx.Response(200, json={"exception": "x", "errorcode": "accessexception", "message": ""})
        return httpx.Response(200, json={"events": [{"name": "TP1", "timestart": 150}, {"name": "velho", "timestart": 1}]})

    events = make(handler).events([1], 100, 200)
    assert [e["name"] for e in events] == ["TP1"]


def test_login_with_password_ok_and_invalid():
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"token": "abc"}))
    assert login_with_password(BASE, "u", "p", transport=ok) == "abc"
    bad = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"error": "Invalid login", "errorcode": "invalidlogin"})
    )
    with pytest.raises(MoodleError, match="invalidlogin"):
        login_with_password(BASE, "u", "p", transport=bad)


def test_download_writes_file_and_uses_webservice_path(tmp_path):
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["body"] = req.content.decode()
        return httpx.Response(200, content=b"PDFDATA", headers={"content-type": "application/pdf"})

    dest = tmp_path / "a" / "f.pdf"
    n = make(handler).download(f"{BASE}/pluginfile.php/1/mod/resource/0/f.pdf", dest, mtime=1_700_000_000)
    assert n == 7 and dest.read_bytes() == b"PDFDATA"
    assert "/webservice/pluginfile.php/" in seen["url"] and "SECRETTOKEN" not in seen["url"]
    assert int(dest.stat().st_mtime) == 1_700_000_000
    assert not list(dest.parent.glob("*.part"))


def test_download_json_error_leaves_no_file(tmp_path):
    c = make(
        lambda r: httpx.Response(
            200, json={"errorcode": "invalidtoken", "message": "x"}, headers={"content-type": "application/json"}
        )
    )
    with pytest.raises(MoodleError, match="invalidtoken"):
        c.download(f"{BASE}/pluginfile.php/x", tmp_path / "f.pdf")
    assert list(tmp_path.iterdir()) == []


def test_download_refuses_foreign_host(tmp_path):
    with pytest.raises(MoodleError, match="fora do Moodle"):
        make(lambda r: httpx.Response(200)).download("https://evil.test/pluginfile.php/x", tmp_path / "f")


def test_download_does_not_double_webservice_prefix(tmp_path):
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        return httpx.Response(200, content=b"ok")

    make(handler).download(f"{BASE}/webservice/pluginfile.php/1/a.pdf", tmp_path / "a.pdf")
    assert seen["url"] == f"{BASE}/webservice/pluginfile.php/1/a.pdf"
