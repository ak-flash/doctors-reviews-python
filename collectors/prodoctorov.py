from __future__ import annotations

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
        try:
            response = await self.http.get(target)
        except SourceBlockedError:
            return await collect_with_browser(target, self.platform, all_reviews)
        try:
            return parse_prodoctorov_page(response.text, all_reviews)
        except EmptyResponseError:
            return await collect_with_browser(target, self.platform, all_reviews)


def _itemprop_value(node) -> str:
    """Read a schema.org value regardless of whether it is meta, time or a text node."""
    for attribute in ("content", "datetime", "value", "data-value"):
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
        comment = card.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card__comment ")]')
        rating = _first_itemprop(card, "ratingValue")
        if not comment or not "".join(comment[0].itertext()).strip():
            continue
        reviews.append(normalize_review({
            "id": (body.get("data") or body.get("id") or "") if body is not None else "",
            "name": "".join(author[0].itertext()) if author else "",
            "date": _itemprop_value(created) if created is not None else "",
            "date_beauty": (
                "".join(created.itertext()).strip() or _itemprop_value(created)
                if created is not None else ""
            ),
            "message": "".join(comment[0].itertext()),
            "rating": _itemprop_value(rating) if rating is not None else "0",
        }, Platform.PRODOCTOROV))
    if not reviews:
        raise EmptyResponseError("Prodoctorov review cards contain no reviews")
    title = " ".join("".join(document.xpath("//title/text()")).split())
    return CollectorResult(title=title, reviews=reviews)
