from __future__ import annotations

import re

from lxml import html

from .base import CollectorResult, EmptyResponseError, Platform, SourceBlockedError, normalize_review
from .browser import collect_with_browser
from .http_client import HTTPClient

_CARD_XPATH = (
    '//*[@data-qa="doctor_review_card"'
    ' or contains(concat(" ", normalize-space(@class), " "), " b-review-card ")'
    ' or contains(concat(" ", normalize-space(@class), " "), " doctor-review-card ")]'
)
_RATING_RE = re.compile(r"\d+(?:[.,]\d+)?")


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


def _text(node: html.HtmlElement | None) -> str:
    return "".join(node.itertext()) if node is not None else ""


def _first(nodes: list[html.HtmlElement]) -> html.HtmlElement | None:
    return nodes[0] if nodes else None


def parse_prodoctorov_page(content: str, all_reviews: bool = False) -> CollectorResult:
    document = html.fromstring(content)
    cards = document.xpath(_CARD_XPATH)
    if not cards:
        raise EmptyResponseError("Prodoctorov review cards are missing")
    reviews = []
    for card in cards if all_reviews else cards[:20]:
        body = card.xpath('.//div[@itemprop="reviewBody"]')
        author = _first(
            card.xpath('.//*[@data-qa="doctor_review_author_profile"]')
            or card.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card__author-link ")]')
        )
        published = _first(card.xpath(".//header//time") or card.xpath('.//div[@itemprop="datePublished"]'))
        parts = card.xpath('.//*[@data-qa="doctor_review_part"]//p[contains(@class, "doctor-review-card__text")]')
        if not parts:
            parts = card.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " b-review-card__comment ")]')
        message = " ".join(_text(part) for part in parts).strip()
        rating = _first(card.xpath('.//*[@data-qa="doctor_review_rating"]') or card.xpath('.//meta[@itemprop="ratingValue"]'))
        rating_value = "0"
        if rating is not None:
            if rating.tag == "meta":
                rating_value = rating.get("content", "0")
            else:
                match = _RATING_RE.search(rating.get("aria-label", "") or _text(rating))
                if match:
                    rating_value = match.group(0)
        if not message:
            continue
        reviews.append(normalize_review({
            "id": body[0].get("data", "") if body else card.get("data-id", ""),
            "name": _text(author),
            "date": (published.get("datetime") or published.get("content", "")) if published is not None else "",
            "date_beauty": _text(published),
            "message": message,
            "rating": rating_value,
        }, Platform.PRODOCTOROV))
    if not reviews:
        raise EmptyResponseError("Prodoctorov review cards contain no reviews")
    title = " ".join("".join(document.xpath("//title/text()")).split())
    return CollectorResult(title=title, reviews=reviews)
