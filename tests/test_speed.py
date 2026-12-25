"""app/speed.py: what gets compressed and what must be left alone (live updates, camera streams, pictures, ranges)."""
import gzip
import json

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.speed import Compress

BIG = {"a": ["the same words again"] * 500}


async def stream(_r):
    async def gen():
        for i in range(3):
            yield f"data: {i}{'x' * 2000}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


async def camera(_r):
    async def gen():
        yield b"--frame" + b"x" * 5000
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


ROUTES = {
    "/big": lambda r: JSONResponse(BIG, headers={"ETag": '"abc"'}),
    "/huge": lambda r: JSONResponse({"a": ["x" * 50] * 20000}),
    "/small": lambda r: JSONResponse({"ok": True}),
    "/png": lambda r: Response(b"x" * 5000, media_type="image/png"),
    "/file": lambda r: Response(b"x" * 5000, media_type="application/octet-stream"),
    "/done": lambda r: Response(gzip.compress(b"y" * 5000), media_type="application/json", headers={"Content-Encoding": "gzip"}),
    "/part": lambda r: Response("z" * 5000, status_code=206, media_type="text/plain", headers={"Content-Range": "bytes 0-4999/9000"}),
}


@pytest.fixture(scope="module")
def c():
    app = Starlette(routes=[Route(p, f) for p, f in ROUTES.items()] + [Route("/stream", stream), Route("/camera", camera)])
    return TestClient(Compress(app), headers={"Accept-Encoding": "gzip"})


@pytest.mark.parametrize("path", ["/big", "/huge"])
def test_json_goes_out_small(c, path):
    r = c.get(path)
    assert r.headers["content-encoding"] == "gzip" and "Accept-Encoding" in r.headers["vary"]
    assert int(r.headers["content-length"]) < len(r.content) / 10
    assert json.loads(r.content)
    if path == "/big":
        assert r.json() == BIG and r.headers["etag"] == 'W/"abc"'


@pytest.mark.parametrize("path", ["/small", "/png", "/file", "/part", "/stream", "/camera"])
def test_left_alone(c, path):
    r = c.get(path)
    assert "content-encoding" not in r.headers and r.content


def test_not_twice(c):
    r = c.get("/done")
    assert r.headers["content-encoding"] == "gzip" and r.content == b"y" * 5000


@pytest.mark.parametrize("accept", ["", "br", "gzip;q=0", "identity"])
def test_only_for_browsers_that_ask(c, accept):
    assert "content-encoding" not in c.get("/big", headers={"Accept-Encoding": accept}).headers
