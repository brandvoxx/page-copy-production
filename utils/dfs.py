import requests
from urllib.parse import urlparse


BASE = "https://api.dataforseo.com/v3"


def _post(endpoint: str, payload: list, login: str, password: str) -> dict:
    resp = requests.post(
        f"{BASE}/{endpoint}",
        json=payload,
        auth=(login, password),
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("status_code") != 20000:
        raise RuntimeError(f"DFS error {data.get('status_code')}: {data.get('status_message')}")
    return data


def get_search_volume(keywords: list, login: str, password: str, location_code: int = 2840) -> dict:
    """Returns {keyword: volume} for a list of keywords."""
    payload = [{"keywords": keywords, "location_code": location_code, "language_code": "en"}]
    data = _post("keywords_data/google_ads/search_volume/live", payload, login, password)
    result = {}
    for task in data.get("tasks", []):
        for item in (task.get("result") or []):
            kw = item.get("keyword", "")
            vol = item.get("search_volume") or 0
            result[kw] = vol
    return result


def get_keyword_difficulty(keywords: list, login: str, password: str, location_code: int = 2840) -> dict:
    """Returns {keyword: difficulty} for a list of keywords."""
    payload = [{"keywords": keywords, "location_code": location_code, "language_code": "en"}]
    data = _post("dataforseo_labs/google/bulk_keyword_difficulty/live", payload, login, password)
    result = {}
    for task in data.get("tasks", []):
        for item in (task.get("result") or []):
            kw = item.get("keyword", "")
            diff = item.get("keyword_difficulty") or 1
            result[kw] = max(diff, 1)
    return result


def get_ranked_keywords_for_url(url: str, login: str, password: str, location_code: int = 2840, limit: int = 100) -> list:
    """
    Returns ranked keywords for a specific URL using DFS ranked_keywords endpoint.
    Filters to the exact URL path via relative_url.
    Each item: { keyword, volume, difficulty, position }
    """
    parsed = urlparse(url)
    domain = parsed.netloc.lstrip("www.")
    relative_url = parsed.path

    payload = [{
        "target": domain,
        "location_code": location_code,
        "language_code": "en",
        "limit": limit,
        "filters": [
            "ranked_serp_element.serp_item.relative_url",
            "=",
            relative_url
        ]
    }]
    try:
        data = _post("dataforseo_labs/google/ranked_keywords/live", payload, login, password)
    except Exception:
        return []

    results = []
    for task in data.get("tasks", []):
        for item in (task.get("result") or []):
            for ranked in (item.get("items") or []):
                kw_data = ranked.get("keyword_data", {})
                kw_info = kw_data.get("keyword_info", {})
                kw = kw_data.get("keyword", "")
                vol = kw_info.get("search_volume") or 0
                diff = ranked.get("keyword_difficulty") or 1
                pos_data = ranked.get("ranked_serp_element", {}).get("serp_item", {})
                pos = pos_data.get("rank_absolute") or 100
                if kw:
                    results.append({
                        "keyword": kw,
                        "volume": vol,
                        "difficulty": max(diff, 1),
                        "position": pos,
                    })
    return results


def get_keyword_ideas(seed_keyword: str, login: str, password: str, location_code: int = 2840, limit: int = 20) -> list:
    """
    Returns related/LSI keywords for a seed keyword.
    Each item: { keyword, volume, difficulty }
    Used to enrich section prompts with semantic coverage signals.
    """
    payload = [{
        "keyword": seed_keyword,
        "location_code": location_code,
        "language_code": "en",
        "limit": limit,
    }]
    try:
        data = _post("dataforseo_labs/google/keyword_ideas/live", payload, login, password)
    except Exception:
        return []

    results = []
    for task in data.get("tasks", []):
        for item in (task.get("result") or []):
            for kw_item in (item.get("items") or []):
                kw = kw_item.get("keyword", "")
                vol = (kw_item.get("keyword_info") or {}).get("search_volume") or 0
                diff = kw_item.get("keyword_difficulty") or 1
                if kw and kw != seed_keyword:
                    results.append({
                        "keyword": kw,
                        "volume": vol,
                        "difficulty": max(diff, 1),
                    })
    return results


def get_serp_content(keyword: str, login: str, password: str, location_code: int = 2840) -> dict:
    """
    Single SERP call that returns:
    - organic results (for competitor identification)
    - PAA questions
    - AI Overview content (when available)

    Uses asynchronous_ai_overview: true to request AI Overview in the same call.
    Returns: { organic: [...], paa: [...], ai_overview: str }
    """
    payload = [{
        "keyword": keyword,
        "location_code": location_code,
        "language_code": "en",
        "device": "desktop",
        "os": "windows",
        "depth": 10,
        "people_also_ask_click_depth": 2,
        "asynchronous_ai_overview": True,
    }]

    try:
        data = _post("serp/google/organic/live/advanced", payload, login, password)
    except Exception as e:
        return {"organic": [], "paa": [], "ai_overview": ""}

    organic = []
    paa = []
    ai_overview_text = ""

    for task in data.get("tasks", []):
        for result_item in (task.get("result") or []):
            for item in (result_item.get("items") or []):
                item_type = item.get("type", "")

                if item_type == "organic":
                    organic.append({
                        "url": item.get("url", ""),
                        "title": item.get("title", ""),
                        "description": item.get("description", ""),
                        "rank": item.get("rank_absolute", 99),
                    })

                elif item_type == "people_also_ask":
                    for paa_item in (item.get("items") or []):
                        q = paa_item.get("title") or paa_item.get("question", "")
                        expanded = (paa_item.get("expanded_element") or [{}])
                        a = expanded[0].get("description", "") if expanded else ""
                        if q:
                            paa.append({"question": q, "answer_excerpt": a})

                elif item_type in ("ai_overview", "ai_answer"):
                    # Extract text from AI Overview blocks
                    for block in (item.get("items") or []):
                        if block.get("type") == "paragraph":
                            ai_overview_text += block.get("text", "") + "\n"
                        elif block.get("type") == "list":
                            for li in (block.get("items") or []):
                                ai_overview_text += "- " + li.get("description", li.get("title", "")) + "\n"

    return {
        "organic": organic,
        "paa": paa,
        "ai_overview": ai_overview_text.strip(),
    }

