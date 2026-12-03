from __future__ import annotations

import re

from lxml import html

from .base import CollectorResult, EmptyResponseError, Platform, SourceBlockedError, normalize_review
from .browser import collect_with_browser
from .http_client import HTTPClient


class ProdoctorovCollector:
    platform = Platform.PRODOCTOROV

    def __init__(self, http: HTTPClient):
        self.http = http

    async def collect(self, url: str, all_reviews: bool = False) -> CollectorResult:
        target = url.rstrip("/")
        if all_reviews and not target.endswith("/otzivi"):
            target += "/otzivi"
        # Prodoctorov blocks ordinary HTTP clients. Always use Camoufox so the
        # request has a real browser fingerprint, JavaScript and browser cookies.
        return await collect_with_browser(target, self.platform, all_reviews)


_RUSSIAN_MONTHS = {
    "января": "01", "февраля": "02", "марта": "03", "апреля": "04",
    "мая": "05", "июня": "06", "июля": "07", "августа": "08",
    "сентября": "09", "октября": "10", "ноября": "11", "декабря": "12",
}


def _itemprop_value(node) -> str:
    """Read a schema.org value regardless of whether it is meta, time or a text node."""
    for attribute in ("content", "datetime", "value", "data-value", "data-rating", "aria-label"):
        value = node.get(attribute)
        if value:
            return value
    return "".join(node.itertext()).strip()


def _first_itemprop(card, *names: str):
    for name in names:
        nodes = card.xpath(f'.//*[@itemprop="{name}"]')
        if nodes:
            return nodes[0]
    return None


def _extract_date(card, node) -> tuple[str, str]:
    if node is not None:
        value = _itemprop_value(node)
        visible = " ".join("".join(node.itertext()).split())
        if value:
            return value, visible
    # Current ProDoctorov cards often keep the date in a plain date element.
    candidates = card.xpath(
        './/*[contains(@class, "date") or contains(@class, "review-date") or '
        'contains(@class, "b-review-card__date")]'
    )
    for candidate in candidates:
        visible = " ".join("".join(candidate.itertext()).split())
        match = re.search(r"(\d{1,2})\s+([А-Яа-яёЁ]+)\s+(\d{4})", visible)
        if match and match.group(2).lower() in _RUSSIAN_MONTHS:
            day, month, year = match.groups()
            return f"{year}-{_RUSSIAN_MONTHS[month.lower()]}-{int(day):02d}", visible
        if visible:
            return visible, visible
    return "", ""


def parse_prodoctorov_page(content: str, all_reviews: bool = False) -> CollectorResult:
    document = html.fromstring(content)
    cards = document.xpath('//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card ")]')
    if not cards:
        raise EmptyResponseError("Prodoctorov review cards are missing")
    reviews = []
    for card in cards if all_reviews else cards[:20]:
        body = _first_itemprop(card, "reviewBody")
        author = card.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card__author-link ")]')
        # dateCreated is used by newer pages; datePublished is kept for older markup.
        created = _first_itemprop(card, "dateCreated", "datePublished")
        created_date, created_beauty = _extract_date(card, created)
        comment = card.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card__comment ")]')
        rating = _first_itemprop(card, "ratingValue")
        if rating is None:
            rating_nodes = card.xpath(
                './/*[@data-rating or @data-value or @aria-label or '
                'contains(@class, "rating") or contains(@class, "stars")]'
            )
            rating = rating_nodes[0] if rating_nodes else None
        if not comment or not "".join(comment[0].itertext()).strip():
            continue
        reviews.append(normalize_review({
            "id": (body.get("data") or body.get("id") or "") if body is not None else "",
            "name": "".join(author[0].itertext()) if author else "",
            "date": created_date,
            "date_beauty": created_beauty,
            "message": "".join(comment[0].itertext()),
            "rating": _itemprop_value(rating) if rating is not None else "0",
        }, Platform.PRODOCTOROV))
    if not reviews:
        raise EmptyResponseError("Prodoctorov review cards contain no reviews")
    title = " ".join("".join(document.xpath("//title/text()")).split())
    return CollectorResult(title=title, reviews=reviews)
