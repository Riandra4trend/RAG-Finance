import html
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse


class DuckDuckGoSearchParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._capture: str | None = None
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {key: value or "" for key, value in attrs}
        classes = set(attr_map.get("class", "").split())

        if tag == "a" and "result__a" in classes:
            self._current = {"url": self._decode_duckduckgo_url(attr_map.get("href", ""))}
            self._capture = "title"
            self._chunks = []
            return

        if tag == "a" and "result__snippet" in classes and self._current is not None:
            self._capture = "snippet"
            self._chunks = []

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._capture is None or self._current is None:
            return

        value = html.unescape(" ".join(self._chunks)).strip()
        if value:
            self._current[self._capture] = value

        if self._capture == "title":
            self.results.append(self._current)

        self._capture = None
        self._chunks = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._chunks.append(data.strip())

    def _decode_duckduckgo_url(self, href: str) -> str:
        if href.startswith("//"):
            href = f"https:{href}"

        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        uddg = query.get("uddg", [""])[0]
        if uddg:
            return unquote(uddg)
        return href


def parse_duckduckgo_results(raw_html: str) -> list[dict[str, str]]:
    parser = DuckDuckGoSearchParser()
    parser.feed(raw_html)
    parser.close()
    return parser.results

