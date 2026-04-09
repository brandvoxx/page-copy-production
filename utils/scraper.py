import requests
import re
from math import log


JINA_BASE = "https://r.jina.ai/"


def scrape_url(url: str, timeout: int = 20) -> dict:
    """
    Scrapes a URL using Jina Reader. Returns:
    {
        url: str,
        title: str,
        headings: [{ level: int, text: str }],
        body_text: str,
        word_count: int,
        success: bool,
        error: str
    }
    X-Target-Selector header is intentionally omitted - it causes 422 errors
    when selectors don't match page structure.
    """
    try:
        resp = requests.get(
            f"{JINA_BASE}{url}",
            headers={
                "Accept": "text/plain",
                "X-Return-Format": "markdown",
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        text = resp.text
    except Exception as e:
        return {
            "url": url, "title": "", "headings": [],
            "body_text": "", "word_count": 0,
            "success": False, "error": str(e)
        }

    headings = _extract_headings(text)
    title = headings[0]["text"] if headings and headings[0]["level"] == 1 else _extract_title(text)
    body = _strip_headings(text)
    word_count = len(body.split())

    return {
        "url": url,
        "title": title,
        "headings": headings,
        "body_text": body,
        "word_count": word_count,
        "success": True,
        "error": "",
    }


def _extract_headings(markdown: str) -> list:
    headings = []
    for line in markdown.splitlines():
        m = re.match(r"^(#{1,6})\s+(.+)", line)
        if m:
            headings.append({"level": len(m.group(1)), "text": m.group(2).strip()})
    return headings


def _extract_title(markdown: str) -> str:
    for line in markdown.splitlines():
        line = line.strip()
        if line:
            return re.sub(r"^#+\s*", "", line)
    return ""


def _strip_headings(markdown: str) -> str:
    lines = [l for l in markdown.splitlines() if not re.match(r"^#{1,6}\s", l)]
    return " ".join(lines)


def infer_template_from_scrape(scraped: dict) -> list:
    """
    Given a scraped page, infer a section structure from its H2s.
    Returns a list of section dicts compatible with the template format.
    Used in Auto-detect template mode.
    """
    h2s = [h for h in scraped.get("headings", []) if h["level"] == 2]
    if not h2s:
        return []

    sections = []
    body_text = scraped.get("body_text", "")
    total_words = scraped.get("word_count", 1000)
    per_section = max(100, total_words // max(len(h2s), 1))
    wc_min = max(80, int(per_section * 0.7))
    wc_max = int(per_section * 1.3)

    for i, h in enumerate(h2s):
        name_slug = re.sub(r"[^a-z0-9]+", "_", h["text"].lower()).strip("_")
        is_faq = any(x in h["text"].lower() for x in ["faq", "question", "asked"])
        is_cta = any(x in h["text"].lower() for x in ["contact", "get started", "next step", "cta", "ready"])

        sections.append({
            "name": name_slug,
            "label": h["text"],
            "purpose": f"Cover the topic: {h['text']}",
            "word_count": [wc_min, wc_max],
            "keyword_slot": "primary" if i == 0 else ("lsi" if is_faq else "supporting"),
            "heading_level": "h2",
            "prompt_rules": (
                "Answer reader questions using PAA data provided. 2 to 4 sentences each." if is_faq
                else "Short closing with a natural next action. Business-type-aware. No em dashes." if is_cta
                else f"Write this section covering: {h['text']}. Be specific. No em dashes."
            ),
        })

    return sections


def map_competitor_sections(competitor_scrapes: list, template_sections: list) -> dict:
    """
    Maps competitor scraped content to the closest template section using keyword overlap.
    Returns: { section_name: [excerpt_1, excerpt_2, ...] }
    Each excerpt is a short relevant snippet from a competitor.
    """
    def tokens(text):
        words = re.findall(r"[a-z]+", text.lower())
        return set(w for w in words if len(w) > 3)

    section_context = {s["name"]: [] for s in template_sections}

    for scrape in competitor_scrapes:
        if not scrape.get("success"):
            continue

        competitor_h2s = [h for h in scrape.get("headings", []) if h["level"] == 2]
        body = scrape.get("body_text", "")

        for comp_h2 in competitor_h2s:
            comp_tokens = tokens(comp_h2["text"])
            best_section = None
            best_score = 0

            for section in template_sections:
                sec_tokens = tokens(section["label"] + " " + section["purpose"])
                overlap = len(comp_tokens & sec_tokens)
                if overlap > best_score:
                    best_score = overlap
                    best_section = section["name"]

            if best_section and best_score > 0:
                excerpt = _extract_excerpt_after_heading(body, comp_h2["text"], max_words=80)
                if excerpt:
                    section_context[best_section].append(excerpt)

    return section_context


def _extract_excerpt_after_heading(body: str, heading: str, max_words: int = 80) -> str:
    """Extract a short excerpt from body text near a given heading."""
    heading_pattern = re.escape(heading[:30])
    match = re.search(heading_pattern, body, re.IGNORECASE)
    if not match:
        return ""
    start = match.end()
    excerpt_words = body[start:start + max_words * 6].split()[:max_words]
    return " ".join(excerpt_words)


def classify_competitor_relevance(scrape: dict, business_type: str, page_type: str) -> float:
    """
    Score a scraped competitor page for relevance to the target business type and page type.
    Returns a float 0.0 to 1.0. Used to filter competitors before using them as context.
    """
    score = 0.0
    body = (scrape.get("body_text", "") + " " + scrape.get("title", "")).lower()
    url = scrape.get("url", "").lower()
    headings = [h["text"].lower() for h in scrape.get("headings", [])]
    all_text = body + " " + " ".join(headings)

    # Page type signals
    page_type_signals = {
        "blog": ["author", "published", "min read", "posted", "updated"],
        "case_study": ["case study", "client", "results", "challenge", "solution", "outcome"],
        "glossary": ["definition", "what is", "refers to", "meaning", "glossary"],
    }
    for signal in page_type_signals.get(page_type, []):
        if signal in all_text:
            score += 0.15

    # Business type signals
    business_signals = {
        "b2b": ["enterprise", "business", "company", "organisation", "vendor", "solution", "roi"],
        "b2c": ["buy", "shop", "order", "customer", "delivery", "price", "discount"],
        "ecommerce": ["add to cart", "product", "shop", "buy now", "in stock", "shipping"],
        "service": ["service", "hire", "contractor", "agency", "consultation"],
        "local": ["near me", "location", "city", "area", "local", "directions"],
        "general": [],
    }
    for signal in business_signals.get(business_type, []):
        if signal in all_text:
            score += 0.1

    # URL structure signals
    url_page_signals = {
        "blog": ["/blog/", "/post/", "/article/", "/news/"],
        "case_study": ["/case-study", "/case-studies", "/customer-stories", "/success-stories"],
        "glossary": ["/glossary/", "/define/", "/what-is/"],
    }
    for signal in url_page_signals.get(page_type, []):
        if signal in url:
            score += 0.2

    return min(score, 1.0)
