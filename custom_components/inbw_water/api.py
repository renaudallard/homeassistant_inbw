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

"""Client for the inBW customer portal, mon-eau.inbw.be.

The portal is a server rendered site behind a plain sign in form: a CSRF
token, the email and the password, then a session cookie. Every page is
HTML and every bill a PDF, so the client fetches pages and hands their
markup to :mod:`portal` to read.

Redirects are never followed blindly. The only one expected is the portal
sending to its sign in form when the session has lapsed, which signs in
again once and asks for the page again.
"""

import asyncio
from datetime import date
import logging
import time
from typing import Final
import zlib

import aiohttp
from yarl import URL

from . import portal
from .const import BASE_URL, HOST

_LOGGER = logging.getLogger(__name__)

TIMEOUT: Final = aiohttp.ClientTimeout(total=60)
# The largest page is under 70 kB and a bill under 300 kB.
PAGE_LIMIT: Final = 2 * 1024 * 1024
PDF_LIMIT: Final = 4 * 1024 * 1024
# Gzip members in one reply. zlib copies what follows each member, so an
# unbounded count over many tiny members is quadratic.
MAX_MEMBERS: Final = 16
LOGIN: Final = "/login"
# After the portal answered a sign in with neither the client nor the form,
# throttling or an outage, the password is not posted again for this long.
SIGN_IN_HOLD: Final = 15 * 60
# When each login's hold ends, by lowercased email. Kept here, not on a
# client: setup builds a new client at every retry.
_HOLDS: dict[str, float] = {}


class InbwError(Exception):
    """Something went wrong talking to the portal."""


class InbwConnectionError(InbwError):
    """The portal could not be reached, or did not answer as it should."""


class InbwSignInError(InbwConnectionError):
    """The portal did not complete a sign in, nor refused it: try later."""


class InbwUnansweredError(InbwConnectionError):
    """A form was sent, and its answer lost: it may have been taken."""


class InbwAuthError(InbwError):
    """The portal did not sign the login in."""


class InbwReadingError(InbwError):
    """The portal did not take a meter reading."""

    def __init__(self, reason: str, detail: str = "") -> None:
        """Keep the reason as a key the caller can translate."""
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def _inflate(data: bytes, limit: int) -> bytes:
    """Unpack a gzip body without letting it grow past ``limit``."""
    out = bytearray()
    members = 0
    while data:
        members += 1
        if members > MAX_MEMBERS or not data.startswith(b"\x1f\x8b"):
            raise InbwConnectionError("malformed compressed reply")
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            out += inflater.decompress(data, limit - len(out) + 1)
        except zlib.error:
            raise InbwConnectionError("malformed compressed reply") from None
        if len(out) > limit:
            raise InbwConnectionError("reply too large")
        if not inflater.eof:
            raise InbwConnectionError("truncated compressed reply")
        data = inflater.unused_data
    return bytes(out)


def _path(location: str) -> str | None:
    """Return the path a redirect points to on the portal, None if elsewhere.

    The location is resolved against the portal first, so a relative one
    such as "@host/x" cannot name another host once joined to the base.
    """
    try:
        url = URL(f"https://{HOST}/").join(URL(location))
    except ValueError:
        return None
    if url.scheme != "https" or url.raw_host != HOST or url.user or url.port != 443:
        return None
    return url.raw_path


class InbwClient:
    """One signed in session on the portal."""

    def __init__(
        self, session: aiohttp.ClientSession, email: str, password: str
    ) -> None:
        """Hold the credentials; nothing is sent until asked."""
        self._session = session
        self._email = email
        self._password = password
        self._lock = asyncio.Lock()
        self._signed_in = False
        # Set once the portal refused the password: it is not sent again
        # until the entry is set up again, so a wrong one cannot lock the
        # account by trying every few hours.
        self.refused = False

    async def _send(
        self, method: str, path: str, data: list[tuple[str, str]] | None, limit: int
    ) -> tuple[int, str | None, str, bytes]:
        """Send one request and return its status, redirect, type and body."""
        try:
            async with self._session.request(
                method,
                BASE_URL + path,
                data=data,
                allow_redirects=False,
                auto_decompress=False,
                headers={"Accept-Encoding": "gzip"},
                timeout=TIMEOUT,
            ) as response:
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > limit:
                        raise InbwConnectionError("reply too large")
                encoding = response.headers.get("Content-Encoding", "").strip().lower()
                if encoding == "gzip":
                    raw = _inflate(bytes(body), limit)
                elif encoding in ("", "identity"):
                    raw = bytes(body)
                else:
                    raise InbwConnectionError("reply in an unknown encoding")
                return (
                    response.status,
                    response.headers.get("Location"),
                    response.headers.get("Content-Type", ""),
                    raw,
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            # Never the error's text: it can hold the address asked.
            raise InbwConnectionError(
                f"portal unreachable ({type(err).__name__})"
            ) from None

    async def _sign_in(self) -> None:
        """Sign in with the stored credentials. The lock must be held.

        The portal answering the password with its sign in form again, by a
        redirect or in the reply itself, is taken as a refusal whatever it
        says: a wording it changes must not have the password sent again.
        """
        if self.refused:
            raise InbwAuthError("the portal refused the password")
        if time.monotonic() < _HOLDS.get(self._email.strip().lower(), 0.0):
            raise InbwSignInError("sign in held after an unexpected answer")
        status, _, _, body = await self._send("GET", LOGIN, None, PAGE_LIMIT)
        if status != 200:
            raise InbwConnectionError(f"sign in page answered HTTP {status}")
        token = await self._read(portal.csrf_token, body.decode("utf-8", "replace"))
        try:
            status, location, kind, body = await self._send(
                "POST",
                LOGIN,
                [
                    ("_username", self._email),
                    ("_password", self._password),
                    ("_csrf_token", token),
                ],
                PAGE_LIMIT,
            )
        except InbwConnectionError as err:
            # The password may have been checked with only its answer lost.
            self._hold()
            raise InbwSignInError(f"sign in unanswered: {err}") from None
        target = _path(location or "") if status in (302, 303) else None
        if target is not None and target.startswith("/client"):
            self._signed_in = True
            return
        if target == LOGIN or (
            kind.startswith("text/html")
            and portal.is_login_page(body.decode("utf-8", "replace"))
        ):
            self.refused = True
            raise InbwAuthError("the portal refused the password")
        self._hold()
        raise InbwSignInError(f"sign in answered HTTP {status}")

    def _hold(self) -> None:
        """Post the password no more for a while, from any client of the login."""
        _HOLDS[self._email.strip().lower()] = time.monotonic() + SIGN_IN_HOLD

    async def async_login(self) -> None:
        """Sign in, raising :class:`InbwAuthError` when it is refused."""
        async with self._lock:
            await self._sign_in()

    async def _fetch(
        self,
        method: str,
        path: str,
        data: list[tuple[str, str]] | None = None,
        limit: int | None = None,
    ) -> tuple[int, str | None, str, bytes]:
        """Ask the signed in portal, signing in again once if the session lapsed."""
        limit = PAGE_LIMIT if limit is None else limit
        async with self._lock:
            if not self._signed_in:
                await self._sign_in()
            for attempt in range(2):
                try:
                    status, location, kind, body = await self._send(
                        method, path, data, limit
                    )
                except InbwConnectionError as err:
                    if method == "GET":
                        raise
                    raise InbwUnansweredError(str(err)) from None
                lapsed = (status in (302, 303) and _path(location or "") == LOGIN) or (
                    status == 200
                    and kind.startswith("text/html")
                    and portal.is_login_page(body.decode("utf-8", "replace"))
                )
                if not lapsed:
                    return status, location, kind, body
                self._signed_in = False
                if attempt or method != "GET":
                    # A form posted on a lapsed session is not posted again:
                    # its token belonged to the session gone.
                    break
                await self._sign_in()
            raise InbwAuthError("the portal keeps asking to sign in")

    async def _page(self, path: str) -> str:
        status, _, _, body = await self._fetch("GET", path)
        if status != 200:
            raise InbwConnectionError(f"page answered HTTP {status}")
        return body.decode("utf-8", "replace")

    @staticmethod
    async def _read[T](reader: portal.Reader[T], markup: str) -> T:
        """Read a page off the event loop, as a portal error if it fails."""
        try:
            return await asyncio.to_thread(reader, markup)
        except portal.PortalFormatError as err:
            raise InbwConnectionError(f"unexpected page: {err}") from None

    async def async_connections(self) -> list[portal.Connection]:
        """Return the water connections of the account."""
        return await self._read(
            portal.connections, await self._page("/client/mes_raccordements")
        )

    async def async_invoices(self, connection: str) -> list[portal.Invoice]:
        """Return the invoices of a connection."""
        return await self._read(
            portal.invoices, await self._page(f"/client/mes_factures/{connection}")
        )

    async def async_advances(self, connection: str) -> portal.Advances:
        """Return the advances of a connection."""
        return await self._read(
            portal.advances, await self._page(f"/client/mes-acomptes/{connection}")
        )

    async def async_reading_form(self, connection: str) -> portal.ReadingForm:
        """Return the index form of a connection."""
        return await self._read(
            portal.reading_form,
            await self._page(f"/client/releve-d-index/{connection}"),
        )

    async def async_pdf(self, path: str) -> bytes:
        """Return the PDF of a bill."""
        if portal.PDF_PATH.fullmatch(path) is None:
            raise InbwConnectionError("not a bill address")
        status, _, kind, body = await self._fetch("GET", path, limit=PDF_LIMIT)
        if status != 200 or "pdf" not in kind.lower() or not body.startswith(b"%PDF-"):
            raise InbwConnectionError(f"bill answered HTTP {status} without a PDF")
        return body

    async def async_submit_reading(
        self, connection: str, day: date, index: int
    ) -> None:
        """Post a meter reading, only while the portal asks for one.

        Outside a reading request the portal takes the form as a request to
        change the advances, and says a reading sent then is not used.
        """
        form = await self.async_reading_form(connection)
        if not form.requested:
            raise InbwReadingError("not_requested")
        if form.last_index is not None and index < form.last_index:
            raise InbwReadingError("below_last_index", str(form.last_index))
        if form.last_date is not None and day <= form.last_date:
            raise InbwReadingError("not_after_last_reading", form.last_date.isoformat())
        given = {
            "index_reading[date]": day.strftime("%d/%m/%Y"),
            "index_reading[new_index]": str(index),
        }
        fields = [(name, given.get(name, value)) for name, value in form.fields]
        if not set(given) <= {name for name, _ in fields}:
            raise InbwReadingError("form_changed")
        path = f"/client/releve-d-index/{connection}"
        try:
            status, location, _, body = await self._fetch("POST", path, fields)
        except InbwUnansweredError as err:
            # The form may have gone with only its answer lost: said so, the
            # reading is checked on the portal rather than sent again. A sign
            # in failing before it is not caught here: nothing went.
            raise InbwReadingError("unexpected_answer", f"no answer, {err}") from None
        if status in (302, 303):
            target = _path(location or "")
            if target is None:
                raise InbwReadingError("unexpected_answer", f"redirect, HTTP {status}")
            # The form went: a failure from here on must not read as nothing
            # sent, or the reading would be sent again.
            try:
                status, _, _, body = await self._fetch("GET", target)
            except InbwError as err:
                raise InbwReadingError(
                    "unexpected_answer", f"sent, then {type(err).__name__}"
                ) from None
            if status != 200:
                raise InbwReadingError("unexpected_answer", f"sent, then HTTP {status}")
        elif status not in (200, 422):
            raise InbwReadingError("unexpected_answer", f"HTTP {status}")
        errors = await asyncio.to_thread(
            portal.form_errors, body.decode("utf-8", "replace")
        )
        if errors or status == 422:
            raise InbwReadingError("refused", "; ".join(errors)[:300])
        _LOGGER.info("Meter reading sent for a connection")
