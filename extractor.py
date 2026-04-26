"""
extractor.py
============
Privacy Policy Translator — Text Extraction Module

Responsible for taking a user-supplied URL or raw policy text and returning
clean, readable privacy-policy content.  No Selenium, no async, synchronous only.
"""

from __future__ import annotations

import logging
import re
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Module-level logger
# ---------------------------------------------------------------------------
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
REQUEST_TIMEOUT: int = 10
MAX_SITEMAP_DEPTH: int = 2
MIN_POLICY_LENGTH: int = 500

_POLICY_DISCRIMINATORS: list[str] = [
    "privacy",
    "personal data",
    "personal information",
    "data collection",
    "information we collect",
    "we collect",
    "we process",
    "third party",
    "third-party",
    "your rights",
    "opt out",
    "opt-out",
    "data retention",
    "cookie",
    "how we use",
    "how we process",
]

_REGULATORY_KEEP_TERMS: frozenset[str] = frozenset({
    "GDPR", "CCPA", "COPPA", "HIPAA", "PIPEDA",
    "FERPA", "GLBA", "LGPD", "PDPA", "APPI",
})

COMMON_PRIVACY_PATHS: list[str] = [
    "/privacy-policy",
    "/privacy",
    "/legal/privacy",
    "/en/privacy",
    "/policies/privacy",
    "/about/privacy",
    "/legal/privacy-policy",
    "/terms/privacy",
    "/page/privacy-policy",
]

NON_CONTENT_CLASSES: list[str] = [
    "cookie",
    "banner",
    "popup",
    "modal",
    "sidebar",
    "menu",
    "ad-",
    "advertisement",
    "newsletter",
    "subscribe",
    "chat",
    "widget",
]

_FETCH_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}


# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

_BARE_DOMAIN_RE = re.compile(
    r"^[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?"
    r"(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*"
    r"\.[a-zA-Z]{2,}$"
)


def is_url(text: str) -> bool:
    """Return True if *text* looks like a URL rather than pasted policy text."""
    stripped = text.strip()

    # Definitely looks like raw policy text if it's very long or multi-line
    if stripped.count("\n") > 3 or len(stripped) > 500:
        return False

    # Explicit scheme
    if stripped.startswith("http://") or stripped.startswith("https://"):
        return True

    # Bare domain heuristic: no spaces, short, has a dot, no newlines
    if (
        " " not in stripped
        and len(stripped) < 200
        and "\n" not in stripped
        and _BARE_DOMAIN_RE.match(stripped)
    ):
        return True

    return False


def normalize_url(url: str) -> str:
    """Ensure *url* has a scheme; strip trailing slashes."""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    elif not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url
    return url.rstrip("/")


def get_base_url(url: str) -> str:
    """Return the scheme + netloc portion of *url* (e.g. https://example.com)."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


_MULTI_PART_TLDS: frozenset[str] = frozenset({
    # United Kingdom
    "co.uk", "org.uk", "net.uk", "me.uk", "ltd.uk",
    "plc.uk", "sch.uk", "gov.uk", "nhs.uk", "ac.uk",
    "police.uk",
    # Australia
    "com.au", "net.au", "org.au", "edu.au", "gov.au", "id.au",
    # Other common two-part TLDs
    "co.in", "co.nz", "co.za", "co.jp",
    "com.br", "com.mx", "com.sg", "com.hk",
    "org.nz", "net.nz", "govt.nz",
})


def _get_domain_root(netloc: str) -> str:
    """Return the registrable domain root from a host name."""
    parts = netloc.split(".")
    if len(parts) >= 3:
        two_part_tld = ".".join(parts[-2:])
        if two_part_tld in _MULTI_PART_TLDS:
            return parts[-3]
    return parts[-2] if len(parts) >= 2 else netloc


# ---------------------------------------------------------------------------
# Network helpers
# ---------------------------------------------------------------------------

def fetch_url(
    url: str,
    timeout: int = REQUEST_TIMEOUT,
    max_bytes: int = 5_000_000,
) -> bytes | None:
    """Fetch *url* via GET and return up to *max_bytes* of raw response bytes."""
    logger.info("fetch_url: starting GET %s", url)
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers=_FETCH_HEADERS,
            allow_redirects=True,
            stream=True,
        )
    except requests.RequestException as exc:
        logger.warning("fetch_url: request failed for %s: %s", url, exc)
        return None

    if response.status_code != 200:
        logger.warning(
            "fetch_url: non-200 status %d for %s", response.status_code, url
        )
        response.close()
        return None

    chunks: list[bytes] = []
    total = 0
    try:
        for chunk in response.iter_content(chunk_size=65_536):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                logger.warning(
                    "fetch_url: response truncated at %d bytes for %s",
                    max_bytes,
                    url,
                )
                break
    except requests.RequestException as exc:
        logger.warning("fetch_url: read error for %s: %s", url, exc)
        return None
    finally:
        response.close()

    content = b"".join(chunks)
    logger.info("fetch_url: completed GET %s (%d bytes)", url, len(content))
    return content


# ---------------------------------------------------------------------------
# Privacy URL discovery — robots.txt / sitemap
# ---------------------------------------------------------------------------

def find_privacy_url_from_robots(base_url: str) -> str | None:
    """Check robots.txt for sitemap links or privacy-related Disallow/Allow paths."""
    robots_url = f"{base_url}/robots.txt"
    logger.debug("find_privacy_url_from_robots: fetching %s", robots_url)
    content_bytes = fetch_url(robots_url)
    if content_bytes is None:
        logger.debug("find_privacy_url_from_robots: no robots.txt response")
        return None
    content = content_bytes.decode("utf-8", errors="replace")

    sitemap_urls: list[str] = []
    privacy_paths: list[str] = []

    for line in content.splitlines():
        line = line.strip()
        if line.lower().startswith("sitemap:"):
            sitemap_url = line.split(":", 1)[1].strip()
            if sitemap_url:
                sitemap_urls.append(sitemap_url)
        elif line.lower().startswith(("disallow:", "allow:")):
            path = line.split(":", 1)[1].strip()
            if "privacy" in path.lower():
                privacy_paths.append(path)

    # Strategy A: sitemap lookup
    for sitemap_url in sitemap_urls:
        logger.debug(
            "find_privacy_url_from_robots: checking sitemap %s", sitemap_url
        )
        result = find_privacy_url_from_sitemap(sitemap_url)
        if result:
            logger.debug(
                "find_privacy_url_from_robots: found via sitemap %s", result
            )
            return result

    # Strategy B: explicit privacy path in robots directives
    if privacy_paths:
        candidate = urljoin(base_url, privacy_paths[0])
        logger.debug(
            "find_privacy_url_from_robots: found path in robots %s", candidate
        )
        return candidate

    return None


def find_privacy_url_from_sitemap(
    sitemap_url: str, depth: int = 0
) -> str | None:
    """Parse a sitemap XML and return the URL most likely to be a privacy policy."""
    if depth >= MAX_SITEMAP_DEPTH:
        logger.debug(
            "find_privacy_url_from_sitemap: max depth reached at %s", sitemap_url
        )
        return None

    logger.debug(
        "find_privacy_url_from_sitemap: fetching depth=%d %s", depth, sitemap_url
    )
    content_bytes = fetch_url(sitemap_url)
    if content_bytes is None:
        logger.debug(
            "find_privacy_url_from_sitemap: no response for %s", sitemap_url
        )
        return None
    content = content_bytes.decode("utf-8", errors="replace")

    # Handle both single and double quoted xmlns declarations
    content_clean = re.sub(r"""\s+xmlns(?::\w+)?=['\"][^'\"]*['\"]""", "", content)
    # Strip namespace prefixes from tag names (e.g. <sm:url> → <url>, </sm:url> → </url>)
    content_clean = re.sub(r"<(/?)[\w]+:([\w]+)", r"<\1\2", content_clean)
    content_clean = re.sub(r"\s[\w]+:([\w]+)=", r" \1=", content_clean)

    try:
        root = ET.fromstring(content_clean)
    except ET.ParseError as exc:
        logger.debug(
            "find_privacy_url_from_sitemap: XML parse error for %s — %s",
            sitemap_url,
            exc,
        )
        return None

    tag = root.tag.lower()

    # Sitemap index file — recurse into child sitemaps
    if "sitemapindex" in tag:
        for sitemap_elem in root.findall(".//sitemap"):
            loc_elem = sitemap_elem.find("loc")
            if loc_elem is not None and loc_elem.text:
                child_url = loc_elem.text.strip()
                result = find_privacy_url_from_sitemap(child_url, depth + 1)
                if result:
                    return result
        return None

    # Regular sitemap — score each <loc>
    best_url: str | None = None
    best_score: int = 4  # minimum threshold

    for url_elem in root.findall(".//url"):
        loc_elem = url_elem.find("loc")
        if loc_elem is None or not loc_elem.text:
            continue
        loc = loc_elem.text.strip()
        score = _score_privacy_url(loc)
        if score > best_score:
            best_score = score
            best_url = loc

    if best_url:
        logger.debug(
            "find_privacy_url_from_sitemap: best match score=%d %s",
            best_score,
            best_url,
        )
    return best_url


def _score_privacy_url(url: str) -> int:
    """Return an integer relevance score for *url* being a privacy policy."""
    lower = url.lower()
    if "/legal/privacy" in lower:
        return 9
    if "/privacy-policy" in lower:
        return 10
    if "/privacy" in lower:
        return 8
    if "privacy" in lower:
        return 5
    if "/terms" in lower:
        return 1
    return 0


# ---------------------------------------------------------------------------
# Privacy URL discovery — homepage link scan
# ---------------------------------------------------------------------------

def find_privacy_url_from_homepage(base_url: str) -> str | None:
    """Scan the homepage for anchor tags that point to a privacy policy."""
    logger.debug("find_privacy_url_from_homepage: fetching %s", base_url)
    html_bytes = fetch_url(base_url, max_bytes=10_000_000)
    if html_bytes is None:
        logger.debug("find_privacy_url_from_homepage: no homepage response")
        return None

    soup = BeautifulSoup(html_bytes, "lxml")
    base_netloc = urlparse(base_url).netloc

    best_url: str | None = None
    best_score: int = 0

    for anchor in soup.find_all("a", href=True):
        href: str = anchor.get("href", "").strip()
        if not href or href.startswith("mailto:") or href.startswith("javascript:"):
            continue

        text: str = anchor.get_text(separator=" ", strip=True).lower()
        score: int = 0

        # Score by link text
        if "privacy policy" in text:
            score += 10
        elif "privacy" in text:
            score += 8
        elif "data" in text and "policy" in text:
            score += 6

        # Score by href
        href_lower = href.lower()
        if re.search(r"/privacy-policy(?:/|$|\?|#)", href_lower):
            score += 9
        elif re.search(r"/privacy(?:/|$|\?|#|-policy)", href_lower):
            score += 7

        if score == 0:
            continue

        # Resolve to absolute URL
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)

        # Domain check — allow relative, same domain, or common policy sub-domains
        anchor_netloc = parsed.netloc
        if anchor_netloc and anchor_netloc != base_netloc:
            if _get_domain_root(base_netloc) != _get_domain_root(anchor_netloc):
                logger.debug(
                    "find_privacy_url_from_homepage: skipping external link %s",
                    absolute,
                )
                continue

        if score > best_score:
            best_score = score
            best_url = absolute

    if best_url:
        logger.debug(
            "find_privacy_url_from_homepage: best match score=%d %s",
            best_score,
            best_url,
        )
    return best_url


# ---------------------------------------------------------------------------
# Master discovery orchestrator
# ---------------------------------------------------------------------------

def find_privacy_url(base_url: str) -> tuple[str | None, str]:
    """
    Try multiple strategies to locate a site's privacy policy URL.

    Returns a (url, source) tuple where *source* is one of:
    ``"sitemap"``, ``"homepage"``, ``"common_path"``, or an empty string
    when all strategies fail (url will be None).
    """
    # Strategy 1: robots.txt → sitemap
    logger.debug("find_privacy_url: trying robots/sitemap strategy for %s", base_url)
    url = find_privacy_url_from_robots(base_url)
    if url:
        logger.info("find_privacy_url: found via sitemap/robots for %s", base_url)
        return url, "sitemap"

    # Strategy 2: homepage link scan
    logger.debug("find_privacy_url: trying homepage strategy for %s", base_url)
    url = find_privacy_url_from_homepage(base_url)
    if url:
        logger.info("find_privacy_url: found via homepage for %s", base_url)
        return url, "homepage"

    # Strategy 3: common path probing (HEAD requests)
    logger.debug("find_privacy_url: trying common paths for %s", base_url)
    for path in COMMON_PRIVACY_PATHS:
        candidate = base_url + path
        logger.debug("find_privacy_url: HEAD %s", candidate)
        try:
            resp = requests.head(
                candidate,
                timeout=REQUEST_TIMEOUT,
                headers=_FETCH_HEADERS,
                allow_redirects=True,
            )
            if resp.status_code == 200:
                final_url = resp.url.lower()
                if not any(kw in final_url for kw in ("privacy", "legal", "policy", "data")):
                    logger.debug(
                        "find_privacy_url: common path %s redirected to unrelated URL %s — skipping",
                        candidate,
                        resp.url,
                    )
                    continue
                logger.debug(
                    "find_privacy_url: common path hit %s", candidate
                )
                return candidate, "common_path"
        except requests.RequestException as exc:
            logger.debug(
                "find_privacy_url: HEAD failed for %s: %s", candidate, exc
            )
            continue

    logger.warning("find_privacy_url: no privacy URL found for %s", base_url)
    return None, ""


# ---------------------------------------------------------------------------
# HTML text extraction
# ---------------------------------------------------------------------------

def extract_text_from_html(html: bytes | str, url: str = "") -> str:
    """Parse *html* and return clean, readable privacy-policy text."""
    logger.debug("extract_text_from_html: parsing html from %s", url or "<inline>")

    # Detect PDF magic bytes — BS4 cannot extract text from PDFs
    if isinstance(html, bytes) and html[:4] == b"%PDF":
        logger.debug(
            "extract_text_from_html: PDF detected at %s — cannot extract text",
            url or "<inline>",
        )
        return ""

    soup = BeautifulSoup(html, "lxml")

    # Remove non-content structural tags
    for tag_name in [
        "script", "style", "nav", "header", "footer",
        "aside", "iframe", "noscript",
    ]:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    def _is_noisy(element) -> bool:
        classes = " ".join(element.get("class") or []).lower()
        eid = (element.get("id") or "").lower()
        combined = f"{classes} {eid}"
        for noise in NON_CONTENT_CLASSES:
            if noise == "ad-":
                # Only match class/id segments that start with "ad-" as a word boundary
                if re.search(r"(?:^|\s)ad-", combined):
                    return True
            else:
                if noise in combined:
                    return True
        return False

    noisy_elements = [
        element
        for element in soup.find_all(True)
        if element.parent is not None and _is_noisy(element)
    ]
    for element in noisy_elements:
        if element.parent is not None:
            element.decompose()

    def _find_content_element(soup):
        """Return the most specific element that contains substantial policy text."""
        candidates = [
            soup.find("main"),
            soup.find(id=re.compile(r"privacy|policy|legal", re.I)),
            soup.find(class_=re.compile(r"privacy|policy|legal", re.I)),
            soup.find("article"),
            soup.find(id=re.compile(r"content|main", re.I)),
            soup.find(class_=re.compile(r"content|main", re.I)),
            soup.find("body"),
        ]
        for candidate in candidates:
            if candidate is None:
                continue
            if len(candidate.get_text(strip=True)) > 500:
                return candidate
        return None

    content_element = _find_content_element(soup)
    target = content_element if content_element is not None else soup
    raw_text = target.get_text(separator="\n", strip=True)

    # Clean up the extracted text
    cleaned = _clean_text(raw_text)
    logger.debug(
        "extract_text_from_html: extracted %d chars from %s",
        len(cleaned),
        url or "<inline>",
    )
    return cleaned


def _clean_text(text: str) -> str:
    """Normalise whitespace and remove junk lines from extracted text."""
    # Collapse 3+ consecutive newlines → 2
    text = re.sub(r"\n{3,}", "\n\n", text)

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()

        # Preserve blank lines so paragraph structure survives for chunk_text
        if not stripped:
            cleaned_lines.append("")
            continue

        # Drop very short lines
        if len(stripped) < 3:
            continue

        # Drop lines that are purely numeric
        if re.fullmatch(r"\d+", stripped):
            continue

        # Drop lines that are only punctuation/symbols
        if re.fullmatch(r"[^a-zA-Z0-9]+", stripped):
            continue

        # Drop short all-caps single-word nav artifacts (MENU, HOME, BACK, etc.)
        # but preserve longer headings (COOKIES, SECURITY, CHILDREN, TRACKING, etc.)
        # and regulatory acronyms
        if re.fullmatch(r"[A-Z]{2,6}", stripped) and stripped not in _REGULATORY_KEEP_TERMS:
            continue

        cleaned_lines.append(stripped)

    result = "\n".join(cleaned_lines)
    # Re-collapse any new runs of 3+ blank lines introduced by filtering
    return re.sub(r"\n{3,}", "\n\n", result)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_policy_text(text: str) -> tuple[bool, str]:
    """
    Check that *text* is plausibly a privacy policy and not a 404/login wall.

    Returns ``(True, "OK")`` on success, or ``(False, reason)`` on failure.
    """
    # Length guard
    if len(text) < MIN_POLICY_LENGTH:
        return (
            False,
            "Extracted text too short — may be a login wall or 404 page",
        )

    text_lower = text.lower()

    # Authentication / JS wall detection
    auth_phrases = [
        "enable javascript",
        "please sign in",
        "access denied",
        "sign in to continue",
        "login required",
        "checking your browser",
        "just a moment",
        "verifying you are human",
        "ray id:",
        "please complete the security check",
        "ddos protection by",
        "cloudflare",
    ]
    for phrase in auth_phrases:
        if phrase in text_lower:
            return (
                False,
                (
                    "Page requires JavaScript or authentication — "
                    "please paste the policy text directly"
                ),
            )

    found_keywords = [kw for kw in _POLICY_DISCRIMINATORS if kw in text_lower]
    if len(found_keywords) < 2:
        return (
            False,
            "Content doesn't appear to be a privacy policy",
        )

    return True, "OK"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def get_policy_text(user_input: str) -> dict:
    """
    Extract and return privacy policy text from a URL or raw pasted text.

    Always returns a dict — never raises.  See module docstring for the
    exact shape of the success and failure return values.
    """
    try:
        logger.info("get_policy_text: starting extraction")
        return _get_policy_text_inner(user_input)
    except Exception as exc:  # noqa: BLE001
        logger.exception("get_policy_text: unexpected error — %s", exc)
        return _failure(
            f"An unexpected error occurred: {exc}. "
            "Please try pasting the policy text directly."
        )


def _get_policy_text_inner(user_input: str) -> dict:
    """Internal implementation of get_policy_text — may raise."""
    stripped = user_input.strip()

    # ------------------------------------------------------------------
    # Branch A: raw pasted text (not a URL)
    # ------------------------------------------------------------------
    if not is_url(stripped):
        logger.info(
            "get_policy_text: treating input as raw text (%d chars)",
            len(stripped),
        )
        valid, reason = validate_policy_text(stripped)
        if not valid:
            logger.warning("get_policy_text: raw text validation failed: %s", reason)
            return _failure(
                f"The pasted text doesn't look like a privacy policy: {reason}"
            )
        return _success(
            text=stripped,
            source="raw_text",
            url=None,
            warning=None,
        )

    # ------------------------------------------------------------------
    # Branch B: URL input
    # ------------------------------------------------------------------
    normalized = normalize_url(stripped)
    base_url = get_base_url(normalized)
    logger.debug(
        "get_policy_text: URL=%s  base=%s", normalized, base_url
    )

    # Check whether the user supplied a direct policy URL (not just a homepage)
    input_path = urlparse(normalized).path.lower()
    looks_like_direct_policy = (
        "privacy" in input_path
        or "data-protection" in input_path
        or "datenschutz" in input_path
        or ("legal" in input_path and "privacy" in input_path)
        or ("policy" in input_path and "privacy" in input_path)
    )

    privacy_url: str | None
    source: str

    if looks_like_direct_policy:
        # User gave us the policy page directly — use it as-is
        privacy_url = normalized
        source = "direct_url"
        logger.debug(
            "get_policy_text: user supplied direct policy URL %s", privacy_url
        )
    else:
        # Discover the policy URL from the base domain
        privacy_url, source = find_privacy_url(base_url)

        if privacy_url is None:
            domain = urlparse(base_url).netloc
            logger.error("get_policy_text: privacy URL discovery failed for %s", domain)
            return _failure(
                f"Could not find a privacy policy link on {domain}. "
                "Try pasting the policy text directly into the input box."
            )

    logger.debug("get_policy_text: policy URL=%s source=%s", privacy_url, source)

    # Fetch the policy page
    html = fetch_url(privacy_url)
    if html is None:
        domain = urlparse(privacy_url).netloc
        logger.error("get_policy_text: failed to fetch policy URL %s", privacy_url)
        return _failure(
            f"Could not fetch the page at {privacy_url}. "
            f"The site ({domain}) may be blocking automated requests. "
            "Please visit the page in your browser, copy all text, and paste it here."
        )

    # Extract readable text
    text = extract_text_from_html(html, url=privacy_url)

    # Validate — non-fatal; surface as warning so the analyser can still try
    valid, reason = validate_policy_text(text)
    warning: str | None = None
    if not valid:
        logger.debug(
            "get_policy_text: validation failed (%s) for %s — returning with warning",
            reason,
            privacy_url,
        )
        warning = reason

        # Hard-fail only for auth/JS walls where the text is truly useless
        if "javascript" in reason.lower() or "authentication" in reason.lower():
            return _failure(
                f"The page at {privacy_url} requires JavaScript to render. "
                "Please visit it in your browser, select all text (Ctrl+A), "
                "copy, and paste it here."
            )

    return _success(text=text, source=source, url=privacy_url, warning=warning)


# ---------------------------------------------------------------------------
# Result builders
# ---------------------------------------------------------------------------

def _success(
    text: str,
    source: str,
    url: str | None,
    warning: str | None,
) -> dict:
    """Build a success result dict."""
    words = len(text.split())
    logger.info(
        "get_policy_text: extraction succeeded source=%s chars=%d words=%d",
        source,
        len(text),
        words,
    )
    return {
        "success": True,
        "text": text,
        "source": source,
        "url": url,
        "char_count": len(text),
        "word_count": words,
        "warning": warning,
    }


def _failure(error: str) -> dict:
    """Build a failure result dict."""
    logger.error("get_policy_text: extraction failed: %s", error)
    return {
        "success": False,
        "text": None,
        "source": None,
        "url": None,
        "char_count": 0,
        "word_count": 0,
        "error": error,
    }


# ---------------------------------------------------------------------------
# Standalone CLI for quick testing
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import json
    from logging_config import setup_logging

    setup_logging()

    if len(sys.argv) < 2:
        print("Usage: python extractor.py <url-or-policy-text>", file=sys.stderr)
        sys.exit(1)

    user_input = sys.argv[1]
    result = get_policy_text(user_input)

    # Truncate the text field for readability in the CLI
    if result.get("text") and len(result["text"]) > 500:
        result = dict(result)
        result["text"] = result["text"][:500] + f"\n... [{result['char_count']} chars total]"

    print(json.dumps(result, indent=2, ensure_ascii=False))
