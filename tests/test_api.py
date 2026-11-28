# Copyright (c) 2026 Renaud Allard <renaud@allard.it>
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

"""The portal client, against a local stand-in for the portal."""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import date
import gzip

from aiohttp import ClientSession, CookieJar, web
from aiohttp.test_utils import TestServer
import pytest

from custom_components.inbw_water import api

from .test_portal import CONNECTIONS, INVOICES, reading_page

LOGIN_PAGE = '<form method="post"><input name="_password"><input name="_csrf_token" value="t1"></form>'


class Portal:
    """A portal with one account, whose session can be made to lapse."""

    def __init__(self) -> None:
        self.password = "secret"
        self.sessions: set[str] = set()
        self.logins = 0
        self.posted: list[dict[str, str]] = []
        self.waiting = True
        self.gzip = False
        self.reply_status = 302
        self.rename: tuple[str, str] | None = None
        self.refuse_in_place: int | None = None
        self.throttle: str | None = None
        self.after_post = "/client/releve-d-index/4242"
        self.post_encoding = ""

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/login", self.login_page)
        app.router.add_post("/login", self.login)
        app.router.add_get("/client/mes_raccordements", self.page(CONNECTIONS))
        app.router.add_get("/client/mes_factures/4242", self.page(INVOICES))
        app.router.add_get("/client/mes_factures/226000001/pdf", self.pdf)
        app.router.add_get("/client/releve-d-index/4242", self.reading)
        app.router.add_post("/client/releve-d-index/4242", self.post_reading)
        app.router.add_get("/elsewhere", self.page("<p>moved</p>"))
        return app

    def _signed_in(self, request: web.Request) -> bool:
        return request.cookies.get("PHPSESSID") in self.sessions

    async def login_page(self, request: web.Request) -> web.Response:
        return web.Response(text=LOGIN_PAGE, content_type="text/html")

    async def login(self, request: web.Request) -> web.Response:
        form = await request.post()
        self.logins += 1
        if self.throttle == "status":
            return web.Response(status=429, text="slow down")
        if self.throttle == "lost":
            return web.Response(body=b"x", headers={"Content-Encoding": "br"})
        if form.get("_csrf_token") != "t1" or form.get("_password") != self.password:
            if self.refuse_in_place is not None:
                return web.Response(
                    status=self.refuse_in_place,
                    text=LOGIN_PAGE,
                    content_type="text/html",
                )
            raise web.HTTPFound("/login")
        session = f"s{self.logins}"
        self.sessions.add(session)
        response = web.HTTPFound("/client")
        response.set_cookie("PHPSESSID", session)
        raise response

    def page(self, markup: str) -> Callable[[web.Request], Awaitable[web.Response]]:
        async def handler(request: web.Request) -> web.Response:
            if not self._signed_in(request):
                raise web.HTTPFound("/login")
            if self.gzip:
                return web.Response(
                    body=gzip.compress(markup.encode()),
                    headers={"Content-Encoding": "gzip", "Content-Type": "text/html"},
                )
            return web.Response(text=markup, content_type="text/html")

        return handler

    async def pdf(self, request: web.Request) -> web.Response:
        if not self._signed_in(request):
            raise web.HTTPFound("/login")
        return web.Response(body=b"%PDF-1.4 bill", content_type="application/pdf")

    async def reading(self, request: web.Request) -> web.Response:
        markup = reading_page(self.waiting)
        if self.rename:
            markup = markup.replace(*self.rename)
        return await self.page(markup)(request)

    async def post_reading(self, request: web.Request) -> web.Response:
        if not self._signed_in(request):
            raise web.HTTPFound("/login")
        self.posted.append(
            {key: str(value) for key, value in (await request.post()).items()}
        )
        if self.post_encoding:
            return web.Response(body=b"x", headers={"Content-Encoding": "br"})
        if self.reply_status == 302:
            raise web.HTTPFound(self.after_post)
        return web.Response(
            status=self.reply_status,
            text='<div class="invalid-feedback">Index refusé</div>',
            content_type="text/html",
        )


@pytest.fixture(autouse=True)
def no_sign_in_hold() -> Iterator[None]:
    """Start every test without a login held from another."""
    api._HOLDS.clear()
    yield
    api._HOLDS.clear()


@pytest.fixture
async def portal(
    monkeypatch: pytest.MonkeyPatch, socket_enabled: None
) -> AsyncIterator[tuple[Portal, ClientSession]]:
    """Serve the stand-in on the loopback address and point the client at it."""
    stand_in = Portal()
    server = TestServer(stand_in.app(), host="127.0.0.1")
    await server.start_server()
    monkeypatch.setattr(api, "BASE_URL", str(server.make_url("")).rstrip("/"))
    # The default jar keeps no cookie of an address, only of a host name.
    async with ClientSession(cookie_jar=CookieJar(unsafe=True)) as session:
        yield stand_in, session
    await server.close()


async def test_sign_in_and_read(portal: tuple[Portal, ClientSession]) -> None:
    """A signed in client reads the pages, compressed or not."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    await client.async_login()
    assert [c.id for c in await client.async_connections()] == ["4242"]
    stand_in.gzip = True
    assert len(await client.async_invoices("4242")) == 2
    assert (
        await client.async_pdf("/client/mes_factures/226000001/pdf") == b"%PDF-1.4 bill"
    )


async def test_a_refused_password_is_not_sent_again(
    portal: tuple[Portal, ClientSession],
) -> None:
    """Once refused, the password stays unsent until the client is made anew."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "wrong")
    with pytest.raises(api.InbwAuthError):
        await client.async_login()
    assert client.refused
    with pytest.raises(api.InbwAuthError):
        await client.async_connections()
    assert stand_in.logins == 1


@pytest.mark.parametrize("in_place", [None, 200, 422])
async def test_any_bounce_to_the_form_is_a_refusal(
    portal: tuple[Portal, ClientSession], in_place: int | None
) -> None:
    """The form coming back, by a redirect or in the reply, saying nothing of why."""
    stand_in, session = portal
    stand_in.refuse_in_place = in_place
    client = api.InbwClient(session, "a@b.c", "wrong")
    with pytest.raises(api.InbwAuthError):
        await client.async_login()
    assert client.refused
    with pytest.raises(api.InbwAuthError):
        await client.async_login()
    assert stand_in.logins == 1


@pytest.mark.parametrize("throttle", ["status", "lost"])
async def test_an_unexpected_sign_in_answer_holds_the_password(
    portal: tuple[Portal, ClientSession], throttle: str
) -> None:
    """Throttled, or its answer lost, the pages of the read do not post it again."""
    stand_in, session = portal
    stand_in.throttle = throttle
    client = api.InbwClient(session, "a@b.c", "secret")
    for read in (
        client.async_invoices,
        client.async_advances,
        client.async_reading_form,
    ):
        with pytest.raises(api.InbwSignInError):
            await read("4242")
    assert stand_in.logins == 1
    assert not client.refused
    # Nor does a new client of the same login, as setup makes at each retry.
    again = api.InbwClient(session, " A@B.c ", "secret")
    with pytest.raises(api.InbwSignInError, match="held"):
        await again.async_login()
    assert stand_in.logins == 1


async def test_a_lapsed_session_signs_in_again(
    portal: tuple[Portal, ClientSession],
) -> None:
    """The portal sending to its sign in form is a session gone, signed in again once."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    await client.async_login()
    stand_in.sessions.clear()
    assert len(await client.async_invoices("4242")) == 2
    assert stand_in.logins == 2


async def test_a_page_too_large_is_refused(
    portal: tuple[Portal, ClientSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Compressed or not, a reply past the limit is not read whole."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    await client.async_login()
    monkeypatch.setattr(api, "PAGE_LIMIT", 100)
    with pytest.raises(api.InbwConnectionError, match="too large"):
        await client.async_invoices("4242")
    # Small enough compressed, too large once unpacked.
    limit = len(gzip.compress(INVOICES.encode())) + 10
    assert len(INVOICES.encode()) > limit
    monkeypatch.setattr(api, "PAGE_LIMIT", limit)
    stand_in.gzip = True
    with pytest.raises(api.InbwConnectionError, match="too large"):
        await client.async_invoices("4242")


def test_inflate_bounds() -> None:
    """Members are capped, and so is what they unpack to."""
    with pytest.raises(api.InbwConnectionError, match="too large"):
        api._inflate(gzip.compress(b"a" * 1000), 999)
    with pytest.raises(api.InbwConnectionError, match="malformed"):
        api._inflate(gzip.compress(b"") * (api.MAX_MEMBERS + 1), 1000)
    with pytest.raises(api.InbwConnectionError, match="truncated"):
        api._inflate(gzip.compress(b"abc")[:-4], 1000)
    assert api._inflate(gzip.compress(b"ab") + gzip.compress(b"c"), 10) == b"abc"


def test_redirects_off_the_portal_are_not_followed() -> None:
    """Only a path on the portal itself is a place to go."""
    assert api._path("/login") == "/login"
    assert api._path("https://mon-eau.inbw.be/client") == "/client"
    assert api._path("https://elsewhere.example/login") is None
    assert api._path("http://mon-eau.inbw.be/login") is None
    assert api._path("https://user@mon-eau.inbw.be/login") is None
    assert api._path("@elsewhere.example/x") == "/@elsewhere.example/x"
    assert api._path("//elsewhere.example/login") is None
    assert api._path("https://mon-eau.inbw.be:8443/login") is None
    assert api._path("client/x") == "/client/x"


async def test_reading_sent_only_when_asked(
    portal: tuple[Portal, ClientSession],
) -> None:
    """Outside a request nothing is posted; inside one, the form goes as it came."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    stand_in.waiting = False
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert caught.value.reason == "not_requested"
    assert stand_in.posted == []

    stand_in.waiting = True
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1100)
    assert caught.value.reason == "below_last_index"
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 11, 18), 1200)
    assert caught.value.reason == "not_after_last_reading"
    assert stand_in.posted == []

    await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert stand_in.posted == [
        {
            "index_reading[date]": "01/12/2026",
            "index_reading[new_index]": "1200",
            "index_reading[new_index_part2]": "",
            "index_reading[subject]": "s1",
            "index_reading[comment]": "",
            "index_reading[seqrac]": "4242",
            "index_reading[submit]": "",
            "index_reading[_token]": "tok",
        }
    ]


async def test_a_form_without_the_index_is_not_posted(
    portal: tuple[Portal, ClientSession],
) -> None:
    """A field renamed on the portal stops the reading before anything is sent."""
    stand_in, session = portal
    stand_in.rename = ("[new_index]", "[index]")
    client = api.InbwClient(session, "a@b.c", "secret")
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert caught.value.reason == "form_changed"
    assert stand_in.posted == []


async def test_a_reading_sent_then_lost_says_so(
    portal: tuple[Portal, ClientSession],
) -> None:
    """The page after the post failing is not reported as nothing sent."""
    stand_in, session = portal
    stand_in.after_post = "/client/gone"
    client = api.InbwClient(session, "a@b.c", "secret")
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert caught.value.reason == "unexpected_answer"
    assert caught.value.detail == "sent, then HTTP 404"
    assert len(stand_in.posted) == 1


async def test_a_reading_whose_answer_is_lost_says_so(
    portal: tuple[Portal, ClientSession],
) -> None:
    """A post whose own answer cannot be read is not reported as nothing sent."""
    stand_in, session = portal
    stand_in.post_encoding = "br"
    client = api.InbwClient(session, "a@b.c", "secret")
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert caught.value.reason == "unexpected_answer"
    assert len(stand_in.posted) == 1


async def test_a_reading_whose_sign_in_fails_is_not_said_sent(
    portal: tuple[Portal, ClientSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sign in failing right before the post says so, not "check the portal"."""
    stand_in, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    form = await client.async_reading_form("4242")

    async def read_form(connection: str) -> object:
        # The session lapses and a read holds the login between form and post.
        client._signed_in = False
        api._HOLDS["a@b.c"] = float("inf")
        return form

    monkeypatch.setattr(client, "async_reading_form", read_form)
    with pytest.raises(api.InbwSignInError):
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert stand_in.posted == []


@pytest.mark.parametrize("status", [200, 422])
async def test_a_refused_reading_says_why(
    portal: tuple[Portal, ClientSession], status: int
) -> None:
    """The form coming back with an error is a refusal, with the portal's words."""
    stand_in, session = portal
    stand_in.reply_status = status
    client = api.InbwClient(session, "a@b.c", "secret")
    with pytest.raises(api.InbwReadingError) as caught:
        await client.async_submit_reading("4242", date(2026, 12, 1), 1200)
    assert caught.value.reason == "refused"
    assert "Index refusé" in caught.value.detail


async def test_only_bill_addresses_are_fetched_as_bills(
    portal: tuple[Portal, ClientSession],
) -> None:
    """A PDF path read off a page has to be a bill's."""
    _, session = portal
    client = api.InbwClient(session, "a@b.c", "secret")
    with pytest.raises(api.InbwConnectionError, match="not a bill"):
        await client.async_pdf("/elsewhere")
