"""Cliente REST do Moodle. Só chama funções de leitura; o token vai no corpo do POST, nunca no URL."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from .errors import MoodleError, NetworkOrSSOError, explain

TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def flatten(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """{'a': [1, 2], 'b': {'c': 3}} -> {'a[0]': '1', 'a[1]': '2', 'b[c]': '3'} (formato PHP do Moodle)."""
    out: dict[str, str] = {}
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, dict):
            out.update(flatten(value, name))
        elif isinstance(value, (list, tuple)):
            out.update(flatten({str(i): v for i, v in enumerate(value)}, name))
        elif isinstance(value, bool):
            out[name] = "1" if value else "0"
        elif value is not None:
            out[name] = str(value)
    return out


def _json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        pass
    ctype = resp.headers.get("content-type", "")
    raise NetworkOrSSOError(
        f"Resposta não é JSON do Moodle (HTTP {resp.status_code}, {ctype or 'sem content-type'}). "
        "Causas prováveis: rede/VPN, SSO ou CAPTCHA à frente do site, ou manutenção. "
        "Abre o Moodle no browser para ver."
    )


def login_with_password(
    base_url: str, username: str, password: str, *, transport: httpx.BaseTransport | None = None
) -> str:
    """Mesmo pedido que a app oficial Moodle Mobile faz. Devolve o token; a password não é guardada."""
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False) as c:
            r = c.post(
                f"{base_url}/login/token.php",
                data={"username": username, "password": password, "service": "moodle_mobile_app"},
            )
    except httpx.HTTPError as e:
        raise NetworkOrSSOError(f"Sem ligação ao Moodle: {e}") from e
    if r.is_redirect:
        raise NetworkOrSSOError("O Moodle redirecionou o login (SSO). Esta via não serve nesta conta.")
    data = _json(r)
    if isinstance(data, dict) and data.get("token"):
        return str(data["token"])
    if isinstance(data, dict):
        raise explain(str(data.get("errorcode") or "desconhecido"), str(data.get("error", "")))
    raise explain("desconhecido")


class MoodleClient:
    def __init__(
        self, base_url: str, token: str, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._http = httpx.Client(timeout=TIMEOUT, transport=transport, follow_redirects=False)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> MoodleClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- núcleo -------------------------------------------------------
    def call(self, function: str, **params: Any) -> Any:
        body = {
            "wstoken": self._token,
            "wsfunction": function,
            "moodlewsrestformat": "json",
            **flatten(params),
        }
        try:
            r = self._http.post(f"{self.base_url}/webservice/rest/server.php", data=body)
        except httpx.HTTPError as e:
            raise NetworkOrSSOError(f"Sem ligação ao Moodle: {type(e).__name__}") from e
        if r.is_redirect:
            raise NetworkOrSSOError("O Moodle redirecionou o pedido (SSO ou login exigido).")
        data = _json(r)
        if isinstance(data, dict) and ("exception" in data or "errorcode" in data):
            raise explain(str(data.get("errorcode", "")), str(data.get("message", "")))
        return data

    # --- funções oficiais --------------------------------------------
    def site_info(self) -> dict:
        return self.call("core_webservice_get_site_info")

    def courses(self, userid: int) -> list[dict]:
        return self.call("core_enrol_get_users_courses", userid=userid)

    def contents(self, courseid: int) -> list[dict]:
        return self.call("core_course_get_contents", courseid=courseid)

    def events(self, courseids: list[int], start: int, end: int) -> list[dict]:
        """core_calendar_get_calendar_events; se o servidor recusar, cai para a vista de próximos."""
        try:
            data = self.call(
                "core_calendar_get_calendar_events",
                events={"courseids": courseids},
                options={"userevents": 1, "siteevents": 0, "timestart": start, "timeend": end},
            )
            return data.get("events", [])
        except MoodleError as first:
            try:
                data = self.call("core_calendar_get_calendar_upcoming_view")
                return [e for e in data.get("events", []) if start <= e.get("timestart", 0) <= end]
            except MoodleError:
                raise first from None

    def notifications(self, userid: int, limit: int = 20) -> list[dict]:
        data = self.call(
            "message_popup_get_popup_notifications", useridto=userid, limit=limit, offset=0
        )
        return data.get("notifications", [])

    # --- download -----------------------------------------------------
    def download(self, fileurl: str, dest: Path, *, mtime: int | None = None) -> int:
        """Descarrega para `dest` via /webservice/pluginfile.php. Devolve bytes escritos."""
        url = fileurl
        if "/webservice/pluginfile.php" not in url:
            url = url.replace("/pluginfile.php", "/webservice/pluginfile.php", 1)
        if not url.startswith(self.base_url):
            raise MoodleError("URL de ficheiro fora do Moodle configurado; recusado.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        written = 0
        try:
            with self._http.stream("POST", url, data={"token": self._token}) as r:
                if r.is_redirect or r.status_code >= 400:
                    raise MoodleError(f"Download recusado (HTTP {r.status_code}).")
                if "json" in r.headers.get("content-type", ""):
                    body = r.read()
                    try:
                        err = httpx.Response(200, content=body).json()
                        raise explain(str(err.get("errorcode", "")), str(err.get("message", "")))
                    except ValueError:
                        raise MoodleError("Resposta inesperada no download.") from None
                with tmp.open("wb") as f:
                    for chunk in r.iter_bytes(64 * 1024):
                        f.write(chunk)
                        written += len(chunk)
        except httpx.HTTPError as e:
            tmp.unlink(missing_ok=True)
            raise NetworkOrSSOError(f"Falha de rede no download: {type(e).__name__}") from e
        except MoodleError:
            tmp.unlink(missing_ok=True)
            raise
        tmp.replace(dest)
        if mtime:
            import os

            os.utime(dest, (time.time(), mtime))
        return written


def iter_files(contents: list[dict]) -> Iterator[tuple[dict, dict, dict]]:
    """(secção, módulo, ficheiro) para cada ficheiro de um curso."""
    for section in contents:
        for module in section.get("modules", []):
            for item in module.get("contents", []) or []:
                if item.get("type") == "file":
                    yield section, module, item
