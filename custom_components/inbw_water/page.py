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

"""A small element tree of a portal page, built with the standard library.

The portal renders every page on the server, so what is needed is in the
markup: a few tables, lists and forms. Its pages are well formed enough for
html.parser, and nothing here needs more than finding elements by tag and
attributes and reading their text.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
import re
from typing import override

# Elements that never hold anything, so no end tag closes them.
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "wbr",
    }
)
# Their text is not the page's.
_SKIP = frozenset({"script", "style", "svg"})
# Deeper than this is not a portal page.
MAX_DEPTH = 200

_SPACES = re.compile(r"\s+")


@dataclass(slots=True)
class Element:
    """One element, with its attributes and what it holds in order."""

    tag: str
    attrs: dict[str, str]
    children: list[Element | str] = field(default_factory=list)

    def text(self) -> str:
        """Return the text inside, blanks folded to one space."""
        return _SPACES.sub(" ", "".join(self.texts())).strip()

    def texts(self) -> Iterator[str]:
        """Yield the strings inside, an element's set apart by blanks."""
        for child in self.children:
            if isinstance(child, str):
                yield child
            else:
                yield " "
                yield from child.texts()
                yield " "

    def iter(self, tag: str | None = None) -> Iterator[Element]:
        """Yield every element below this one, in document order."""
        for child in self.children:
            if isinstance(child, Element):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.iter(tag)

    def find_all(self, tag: str | None = None, **attrs: str) -> list[Element]:
        """Return the elements below with that tag, each attribute matching.

        ``class_`` matches one class among those the element has.
        """
        wanted = {key.rstrip("_"): value for key, value in attrs.items()}
        return [element for element in self.iter(tag) if element.matches(wanted)]

    def find(self, tag: str | None = None, **attrs: str) -> Element | None:
        """Return the first element below with that tag and attributes."""
        wanted = {key.rstrip("_"): value for key, value in attrs.items()}
        return next(
            (element for element in self.iter(tag) if element.matches(wanted)), None
        )

    def matches(self, wanted: dict[str, str]) -> bool:
        """Tell whether every wanted attribute has that value."""
        for key, value in wanted.items():
            have = self.attrs.get(key)
            if have is None:
                return False
            if key == "class":
                if value not in have.split():
                    return False
            elif have != value:
                return False
        return True


class _Builder(HTMLParser):
    """Build the tree, closing what the markup leaves open."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#root", {})
        self._open: list[Element] = [self.root]
        self._skipping = 0

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping:
            if tag in _SKIP:
                self._skipping += 1
            return
        if tag in _SKIP:
            self._skipping = 1
            return
        element = Element(tag, {key: value or "" for key, value in attrs})
        self._open[-1].children.append(element)
        if tag not in _VOID and len(self._open) < MAX_DEPTH:
            self._open.append(element)

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping or tag in _SKIP:
            return
        self._open[-1].children.append(
            Element(tag, {key: value or "" for key, value in attrs})
        )

    @override
    def handle_endtag(self, tag: str) -> None:
        if self._skipping:
            if tag in _SKIP:
                self._skipping -= 1
            return
        # Close up to the nearest open element of that tag, if there is one.
        for depth in range(len(self._open) - 1, 0, -1):
            if self._open[depth].tag == tag:
                del self._open[depth:]
                return

    @override
    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self._open[-1].children.append(data)


def parse(markup: str) -> Element:
    """Return the root of a page's tree. Blocking on a large page."""
    builder = _Builder()
    builder.feed(markup)
    builder.close()
    return builder.root
