"""Less work for phones and the server: the live feed only speaks up when what it shows
changed, pictures come at the size they are drawn, feeds are read off the radio's loop,
and Basic auth has the same limit on wrong passwords as the log-in page."""

import asyncio
import base64
import io

import httpx
from PIL import Image

from app import art, sources
from app.config import Podcast


def _picture(side: int, fmt: str = "JPEG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (side, side), (200, 80, 20)).save(out, fmt)
    return out.getvalue()


def test_saving_counts_as_a_change_for_the_live_feed(app_main):
    eng = app_main.engine
    eng.store.add_history("video", "Chan", "A clip", "played", channel="kid",
                          replay={"media": "https://example.org/a.mp3"})
    entry_id = eng.store.history(1, "kid")[0]["id"]
    eng.note_changes()
    before = eng.version
    eng.store.set_saved(entry_id, True)
    eng.note_changes()
    assert eng.version == before + 1
    eng.store.set_saved(entry_id, False)
    eng.note_changes()
    assert eng.version == before + 2


def test_a_routine_source_check_is_no_change(app_main):
    eng = app_main.engine
    eng.source_state["some-source"] = {"last_check": 1.0, "error": ""}
    eng.note_changes()
    before = eng.version
    eng.source_state["some-source"]["last_check"] = 2.0
    eng.note_changes()
    assert eng.version == before
    eng.source_state["some-source"]["error"] = "feed down"
    eng.note_changes()
    assert eng.version == before + 1
    eng.source_state.pop("some-source")


def test_big_pictures_are_kept_small():
    big = (_picture(3000), "image/jpeg")
    small, ctype = art.shrink(big)
    with Image.open(io.BytesIO(small)) as im:
        assert max(im.size) == art.KEEP_SIDE
    assert ctype == "image/jpeg" and len(small) < len(big[0])
    # A small one, an SVG and something that isn't a picture stay as they are.
    tiny = (_picture(100), "image/jpeg")
    assert art.shrink(tiny) is tiny
    svg = (b"<svg/>", "image/svg+xml")
    assert art.shrink(svg) is svg
    junk = (b"not a picture" * 30000, "image/png")
    assert art.shrink(junk) is junk


def test_transparent_pictures_stay_png():
    out = io.BytesIO()
    Image.new("RGBA", (1200, 1200), (0, 0, 0, 0)).save(out, "PNG")
    data, ctype = art.shrink((out.getvalue(), "image/png"))
    assert ctype == "image/png"
    with Image.open(io.BytesIO(data)) as im:
        assert im.mode == "RGBA" and max(im.size) == art.KEEP_SIDE


def test_uploaded_pictures_come_in_the_size_asked_for(admin):
    r = admin.post("/api/images", files={"file": ("cover.png", _picture(1000, "PNG"), "image/png")})
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    full = admin.get(url)
    small = admin.get(url + "?w=100")
    assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(small.content)) as im:
        assert max(im.size) == 120  # rounded up to a size that is kept
    assert len(small.content) < len(full.content)
    assert admin.get(url + "?w=5000").content == full.content  # bigger than kept: the picture itself


def test_unchanged_feeds_are_not_read_again(monkeypatch):
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>News</title>
      <item><title>Ep 1</title><guid>1</guid><enclosure url="https://example.org/1.mp3" type="audio/mpeg"/></item>
    </channel></rss>"""
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers.get("if-none-match"))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=rss, headers={"ETag": '"v1"'})

    parsed = []
    real = sources._parse_podcast
    monkeypatch.setattr(sources, "_parse_podcast", lambda p, c: parsed.append(1) or real(p, c))
    feed = Podcast(name="News", url="https://example.org/feed-304.xml", max_minutes=0)

    async def run():
        monkeypatch.setattr(sources, "shared", lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
        first = await sources.podcast_latest(feed)
        again = await sources.podcast_latest(feed)
        return first, again

    first, again = asyncio.run(run())
    assert [i.title for i in first] == [i.title for i in again] == ["Ep 1"]
    assert asked == [None, '"v1"'] and parsed == [1]
    assert first[0] is not again[0]  # each caller gets its own copies


def test_basic_auth_has_the_password_limit(anon, app_main):
    wrong = {"Authorization": "Basic " + base64.b64encode(b"admin:nope").decode()}
    app_main.sessions._failures.clear()  # wrong passwords other tests tried
    try:
        codes = [anon.get("/api/widget", headers=wrong).status_code for _ in range(11)]
        assert codes[:10] == [401] * 10 and codes[10] == 429
    finally:
        app_main.sessions._failures.clear()


def test_the_feed_stays_quiet_when_a_change_leaves_its_view_as_it_was(app_main, monkeypatch):
    eng = app_main.engine
    monkeypatch.setattr(app_main, "EVENTS_PING", 0.3)

    class Req:
        headers, cookies, query_params = {}, {}, {}
        url = httpx.URL("http://radio.test/api/events")
        base_url = httpx.URL("http://radio.test/")
        client = None
        scope = {"type": "http", "headers": [], "scheme": "http", "server": ("radio.test", 80)}

        async def is_disconnected(self):
            return False

    monkeypatch.setattr(app_main, "build_status", lambda request, channel, a, shared=False: {"same": 1, "time": str(eng.version)})

    async def run():
        from app import access
        token = access.current.set(access.ADMIN)
        try:
            resp = await app_main.events(Req(), channel="kid")
        finally:
            access.current.reset(token)
        gen = resp.body_iterator
        out = [await gen.__anext__(), await gen.__anext__()]  # retry line, first status
        eng.version += 1  # something changed elsewhere
        eng._changed.set()
        out.append(await asyncio.wait_for(gen.__anext__(), 2))
        await gen.aclose()
        return out

    out = asyncio.run(run())
    assert out[0].startswith("retry") and out[1].startswith("data:")
    assert out[2] == ": ping\n\n"  # no second status, only the keep-alive
