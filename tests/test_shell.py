"""Your own apps inside PrintFloor: PF_APPS, the /<key>/ pass-through, frames and headers."""
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.testclient import TestClient

from app import shell
from app.web import create_app


def dummy_app() -> FastAPI:
    d = FastAPI()

    @d.get("/")
    async def home(request: Request):
        return HTMLResponse(f"<h1>Dummy</h1><p>{request.query_params.get('shell', '')}</p>")

    @d.get("/echo")
    async def echo(request: Request):
        return {"path": request.url.path, "query": request.url.query, "host": request.headers.get("host"),
                "prefix": request.headers.get("x-forwarded-prefix"), "cookie": request.headers.get("cookie")}

    @d.post("/items")
    async def items(request: Request):
        return {"got": (await request.body()).decode()}

    @d.get("/login")
    async def login():
        r = RedirectResponse("/", status_code=303)
        r.set_cookie("sid", "abc", path="/", httponly=True)
        return r

    @d.get("/abs")
    async def absolute():
        return RedirectResponse("http://dummy.test/inner?x=1", status_code=302)

    @d.get("/framed")
    async def framed():
        return HTMLResponse("<p>x</p>", headers={"X-Frame-Options": "SAMEORIGIN",
                                                 "Content-Security-Policy": "default-src 'self'"})

    @d.get("/events")
    async def events():
        async def gen():
            for i in range(3):
                yield f"data: {i}\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")
    return d


def test_parse_apps_skips_bad_entries():
    apps = shell.parse_apps(" hub|PrintHub|http://10.0.0.5:8095/ ; api|Nope|http://x ; bad ; lib|Lib|ftp://x ;"
                            "hub|Again|http://y ; Library|PrintLibrary|https://lib.local")
    assert [(a.key, a.name, a.url) for a in apps] == [
        ("hub", "PrintHub", "http://10.0.0.5:8095"), ("library", "PrintLibrary", "https://lib.local")]
    assert shell.parse_apps("") == []


def test_switch_order(monkeypatch):
    monkeypatch.setenv("PF_APPS", "queue|PrintQueue|http://q.test;floor;hub|PrintHub|http://h.test")
    assert [a["key"] for a in shell.switch_from_env()] == ["queue", "floor", "hub"]
    monkeypatch.setenv("PF_APPS", "queue|PrintQueue|http://q.test;hub|PrintHub|http://h.test")
    assert [a["key"] for a in shell.switch_from_env()] == ["floor", "queue", "hub"]      # PrintFloor first
    monkeypatch.setenv("PF_APPS", "")
    assert shell.switch_from_env() == []
    assert [a.key for a in shell.parse_apps("floor;queue|Q|http://q.test")] == ["queue"]


def test_floor_entry_is_not_warned_about(caplog):
    with caplog.at_level("WARNING", logger="app.shell"):
        shell.parse_apps("queue|Q|http://q.test;floor;Floor")
    assert not caplog.records


def test_cookie_and_location_rewrites():
    app = shell.ShellApp("hub", "Hub", "http://dummy.test")
    assert shell._rewrite_cookie("sid=1; Path=/; HttpOnly", "/hub") == "sid=1; Path=/hub/; HttpOnly"
    assert shell._rewrite_cookie("sid=1; path=/api", "/hub") == "sid=1; path=/hub/api"
    assert shell._rewrite_cookie("sid=1", "/hub") == "sid=1; Path=/hub/"
    assert shell._rewrite_location("/login", app, "/hub") == "/hub/login"
    assert shell._rewrite_location("http://dummy.test/x", app, "/hub") == "/hub/x"
    assert shell._rewrite_location("#/calendar", app, "/hub") == "#/calendar"
    assert shell._rewrite_location("https://elsewhere.example/", app, "/hub") == "https://elsewhere.example/"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PF_APPS", "hub|PrintHub|http://dummy.test")
    d = dummy_app()
    a = create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=(),
                   app_transport=lambda _app: httpx.ASGITransport(app=d))
    with TestClient(a) as c:
        yield c


def test_no_apps_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("PF_APPS", raising=False)
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        assert c.get("/api/shell/apps").json() == []
        assert c.get("/hub/").status_code == 404


def test_apps_listed_without_addresses(client):
    assert client.get("/api/shell/apps").json() == [{"key": "floor", "name": "PrintFloor"},
                                                    {"key": "hub", "name": "PrintHub"}]


def test_pass_through(client):
    r = client.get("/hub", follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/hub/"
    assert client.get("/hub?shell=1", follow_redirects=False).headers["location"] == "/hub/?shell=1"
    r = client.get("/hub/?shell=1")
    assert r.status_code == 200 and "<h1>Dummy</h1><p>1</p>" in r.text
    j = client.get("/hub/echo?a=1&b=two").json()
    assert j["path"] == "/echo" and j["query"] == "a=1&b=two" and j["host"] == "testserver"
    assert j["prefix"] == "/hub"
    assert client.post("/hub/items", content=b"hello").json() == {"got": "hello"}
    # PrintFloor's own pages are untouched
    assert client.get("/api/about").json()["name"] == "PF PrintFloor"


def test_an_apps_own_address_opens_inside_printfloor(client):
    page = {"Sec-Fetch-Dest": "document"}
    r = client.get("/hub/", headers=page, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/?app=hub" and r.headers["cache-control"] == "no-store"
    # in the frame, with something asked of it, other pages and files, and browsers that don't say: the app itself
    for path, headers in (("/hub/", {"Sec-Fetch-Dest": "iframe"}), ("/hub/?shell=1", page), ("/hub/echo", page), ("/hub/", {})):
        assert client.get(path, headers=headers, follow_redirects=False).status_code == 200, (path, headers)


def test_cookies_kept_under_the_app_and_redirects_prefixed(client):
    r = client.get("/hub/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/hub/"
    assert "Path=/hub/" in r.headers["set-cookie"]
    r = client.get("/hub/abs", follow_redirects=False)
    assert r.headers["location"] == "/hub/inner?x=1"
    assert client.get("/hub/echo", headers={"Cookie": "sid=abc"}).json()["cookie"] == "sid=abc"


def test_frame_headers(client):
    # PrintFloor itself can't be framed; apps can, by the same address only
    assert client.get("/").headers["x-frame-options"] == "DENY"
    r = client.get("/hub/")
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'none'" not in r.headers.get("content-security-policy", "")
    r = client.get("/hub/framed")
    assert r.headers["content-security-policy"] == "default-src 'self'"


def test_guard_still_applies(client):
    r = client.post("/hub/items", content=b"x", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert client.get("/hub/", headers={"Host": "evil.example"}).status_code == 421


def test_app_not_answering(tmp_path, monkeypatch):
    monkeypatch.setenv("PF_APPS", "hub|PrintHub|http://127.0.0.1:9")
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        r = c.get("/hub/")
        assert r.status_code == 502 and "PrintHub isn't answering" in r.text


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_streams_live_updates(tmp_path, monkeypatch):
    """SSE comes through chunk by chunk over a real connection."""
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(dummy_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        monkeypatch.setenv("PF_APPS", f"hub|PrintHub|http://127.0.0.1:{port}")
        with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
            r = c.get("/hub/events")
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.text == "data: 0\n\ndata: 1\n\ndata: 2\n\n"
    finally:
        server.should_exit = True
        t.join(5)


def test_page_loads_shell_script(client):
    assert "/static/shell.js?v=" in client.get("/").text


def test_apps_file_in_the_data_folder_adds_apps(monkeypatch, tmp_path):
    """An installer on the same computer (PrintQueue for Windows) adds itself through apps.txt."""
    from app import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("PF_APPS", "hub|PrintHub|http://h.test")
    (tmp_path / "apps.txt").write_text("\ufeff# added by the PrintQueue installer\nqueue|PrintQueue|http://127.0.0.1:8775\n"
                                       "hub|Other hub|http://other.test\n\nbad line\n", encoding="utf-8")
    apps = {a.key: a for a in shell.apps_from_env()}
    assert set(apps) == {"hub", "queue"}
    assert apps["hub"].url == "http://h.test", "PF_APPS wins over the file"
    assert apps["queue"].url == "http://127.0.0.1:8775"
    assert [x["key"] for x in shell.switch_from_env()] == ["floor", "hub", "queue"]
    monkeypatch.delenv("PF_APPS")
    (tmp_path / "apps.txt").unlink()
    assert shell.apps_from_env() == [] and shell.switch_from_env() == []


def test_one_persons_login_never_reaches_the_next(client):
    """Requests to an app share one client: it must not remember a cookie the app sets (somebody's login)."""
    r = client.get("/hub/login", follow_redirects=False)
    assert "sid=abc" in r.headers["set-cookie"]
    client.cookies.clear()                                      # somebody else, who never logged in
    assert client.get("/hub/echo").json()["cookie"] is None
    assert client.get("/hub/echo", headers={"Cookie": "sid=mine"}).json()["cookie"] == "sid=mine"


def test_the_apps_connection_is_used_again(tmp_path, monkeypatch):
    seen = []
    d = FastAPI()

    @d.get("/who")
    async def who(request: Request):
        seen.append(request.client.port)
        return {}

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(d, port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.02)
    monkeypatch.setenv("PF_APPS", f"hub|PrintHub|http://127.0.0.1:{port}")
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        for _ in range(5):
            assert c.get("/hub/who").status_code == 200
    srv.should_exit = True
    assert len(set(seen)) == 1



def test_an_address_opens_on_the_app_chosen_for_it(client):
    def at(host):
        got = client.get("/api/shell/switch", headers={"host": host}).json()
        return {"address": got["address"], "app": got["opens"]}
    assert at("testserver") == {"address": "testserver", "app": "floor"}
    assert client.put("/api/shell/switch", json={"opens": "notes"}, headers={"host": "192.168.1.2:8765"}).json()["opens"] == "notes"
    assert at("192.168.1.2:8765") == {"address": "192.168.1.2", "app": "notes"} and at("testserver")["app"] == "floor"      # each its own
    for bad in ("../x", "", "A B"):
        assert client.put("/api/shell/switch", json={"opens": bad}).status_code == 400
    client.put("/api/shell/switch", json={"opens": "floor"}, headers={"host": "192.168.1.2"})
    assert at("192.168.1.2")["app"] == "floor"


def test_the_order_of_the_switch_is_kept(client):
    assert client.get("/api/shell/switch").json()["order"] == []
    assert client.put("/api/shell/switch", json={"order": ["notes", "floor"]}).json()["order"] == ["notes", "floor"]
    assert client.get("/api/shell/switch", headers={"host": "192.168.1.2"}).json()["order"] == ["notes", "floor"]      # the same everywhere
    for bad in (["notes", "notes"], ["../x"], ["a"] * 70):
        assert client.put("/api/shell/switch", json={"order": bad}).status_code == 400
