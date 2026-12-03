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

# Current cards show only day and month ("2 декабря в 17:20"); the year lives in
# data-year on the card, so the full date has to be assembled from both.
_DATE_TEXT_RE = re.compile(
    r"^(\d{1,2})\s+([А-Яа-яЁё]+)(?:\s+(\d{4}))?(?:\s+в\s+\d{1,2}:\d{2})?$"
)
_RATING_RE = re.compile(r"(\d+(?:[.,]\d+)?)")


def _class_contains(name: str) -> str:
    return f'contains(concat(" ", normalize-space(@class), " "), " {name} ")'


def _text(node) -> str:
    return " ".join("".join(node.itertext()).split())


def _itemprop_value(node) -> str:
    """Read a schema.org value regardless of whether it is meta, time or a text node."""
    for attribute in ("content", "datetime", "value", "data-value", "data-rating", "aria-label"):
        value = node.get(attribute)
        if value:
            return value
    return _text(node)


def _first_itemprop(card, *names: str):
    for name in names:
        nodes = card.xpath(f'.//*[@itemprop="{name}"]')
        if nodes:
            return nodes[0]
    return None


def _card_year(card) -> str:
    year = (card.get("data-year") or "").strip()
    if year.isdigit():
        return year
    footer = card.xpath(f".//*[{_class_contains('b-review-card__footer')}]")
    if footer:
        match = re.search(r"(20\d{2})", _text(footer[0]))
        if match:
            return match.group(1)
    return ""


def _extract_date(card, node) -> tuple[str, str]:
    if node is not None:
        value = _itemprop_value(node)
        visible = _text(node)
        if value:
            return value, visible
    aside = card.xpath(f".//*[{_class_contains('b-review-card__aside')}]")
    scope = aside[0] if aside else card
    for candidate in scope.xpath(".//*[self::div or self::span or self::time]"):
        classes = candidate.get("class") or ""
        # Reply dates also use b-review-card__datetime and must not be picked.
        if "b-review-card__datetime" in classes:
            continue
        visible = _text(candidate)
        if not visible or len(visible) > 40:
            continue
        match = _DATE_TEXT_RE.match(visible)
        if not match:
            continue
        month = match.group(2).lower()
        if month not in _RUSSIAN_MONTHS:
            continue
        year = match.group(3) or _card_year(card)
        if year:
            return f"{int(year):04d}-{_RUSSIAN_MONTHS[month]}-{int(match.group(1)):02d}", visible
        return visible, visible
    # Older markup kept the date in an element with "date" in its class.
    for candidate in card.xpath('.//*[contains(@class, "date") or contains(@class, "b-review-card__date")]'):
        visible = _text(candidate)
        match = re.search(r"(\d{1,2})\s+([А-Яа-яЁё]+)\s+(\d{4})", visible)
        if match and match.group(2).lower() in _RUSSIAN_MONTHS:
            day, month, year = match.groups()
            return f"{year}-{_RUSSIAN_MONTHS[month.lower()]}-{int(day):02d}", visible
    return "", ""


def _extract_rating(card) -> str:
    node = _first_itemprop(card, "ratingValue")
    if node is not None:
        return _itemprop_value(node)
    stars = card.xpath(f".//*[{_class_contains('review-card-tooltips__stars')}]")
    for container in stars:
        match = _RATING_RE.search(_text(container))
        if match:
            return match.group(1)
    for node in card.xpath(".//*[@data-rating or @data-value or @aria-label]"):
        match = _RATING_RE.search(_itemprop_value(node))
        if match:
            return match.group(1)
    return "0"


def _extract_message(card) -> str:
    wrappers = card.xpath(f".//*[{_class_contains('b-review-card__comment-wrapper')}]")
    parts = []
    for wrapper in wrappers:
        title = wrapper.xpath(f".//*[{_class_contains('b-review-card__comment-title')}]")
        body = wrapper.xpath(f".//*[{_class_contains('b-review-card__comment')}]")
        text = _text(body[0]) if body else ""
        if not text:
            continue
        label = _text(title[0]) if title else ""
        parts.append(f"{label}: {text}" if label else text)
    if parts:
        return "\n\n".join(parts)
    return "\n\n".join(_text(node) for node in card.xpath(f".//*[{_class_contains('b-review-card__comment')}]") if _text(node))


def _extract_id(card, body) -> str:
    review_id = (card.get("data-review-id") or "").strip()
    if review_id:
        return review_id
    if body is not None:
        return body.get("data") or body.get("id") or ""
    return ""


def parse_prodoctorov_page(content: str, all_reviews: bool = False) -> CollectorResult:
    document = html.fromstring(content)
    cards = document.xpath(f'//*[{_class_contains("b-review-card")}]')
    if not cards:
        raise EmptyResponseError("Prodoctorov review cards are missing")
    reviews = []
    for card in cards if all_reviews else cards[:20]:
        body = _first_itemprop(card, "reviewBody")
        author = card.xpath(f".//*[{_class_contains('b-review-card__author-link')}]")
        created = _first_itemprop(card, "dateCreated", "datePublished")
        created_date, created_beauty = _extract_date(card, created)
        message = _extract_message(card)
        if not message:
            continue
        reviews.append(normalize_review({
            "id": _extract_id(card, body),
            "name": _text(author[0]) if author else "",
            "date": created_date,
            "date_beauty": created_beauty,
            "message": message,
            "rating": _extract_rating(card),
        }, Platform.PRODOCTOROV))
    if not reviews:
        raise EmptyResponseError("Prodoctorov review cards contain no reviews")
    title = " ".join("".join(document.xpath("//title/text()")).split())
    return CollectorResult(title=title, reviews=reviews)
