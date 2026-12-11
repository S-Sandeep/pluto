"""Pluto's disclosed topic-news bot and optional simulated bot reactions."""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import os
import random
import re
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from xml.etree import ElementTree as ET

import requests

# Optional language detection — used so the frontend can offer translation.
try:
    from langdetect import detect as _lang_detect, DetectorFactory
    DetectorFactory.seed = 0
except Exception:  # pragma: no cover
    _lang_detect = None


def _bot_detect_lang(text: str) -> str:
    if not text or len(text.strip()) < 8 or _lang_detect is None:
        return "en"
    try:
        return (_lang_detect(text) or "en").split("-", 1)[0].lower()
    except Exception:
        return "en"

logger = logging.getLogger("pluto.bots")

REDDIT_UA = "Mozilla/5.0 (compatible; PlutoBot/1.0; +https://pluto.app)"
BOT_INTERVAL = int(os.environ.get("BOT_INTERVAL_SECONDS", "1800"))
BOTS_ENABLED = os.environ.get("BOTS_ENABLED", "true").lower() == "true"

ATOM_NS = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/"}

TOPIC_SOURCES = {
    "crypto": ["CryptoCurrency", "Bitcoin", "ethereum", "CryptoMarkets"],
    "sports": ["sports", "soccer", "nba", "nfl"],
    "memes": ["memes", "wholesomememes", "MemeEconomy"],
    "mental-health": ["mentalhealth", "Anxiety", "decidingtobebetter"],
    "rant": ["rant", "TrueOffMyChest", "offmychest"],
    "stories": ["humansbeingbros", "MadeMeSmile", "UpliftingNews"],
    "confession": ["confession", "confessions", "TrueOffMyChest"],
    "music": ["Music", "popheads", "hiphopheads", "indieheads", "letstalkmusic"],
}
MUSIC_SOURCES = ["listentothis", "Music", "spotify", "indieheads"]
LIVE_TOPIC_FEEDS = {
    "sports": ("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
    "music": ("NPR Music", "https://feeds.npr.org/1039/rss.xml"),
}

def _seed_reactions() -> tuple[int, int]:
    """Return small simulated reaction counts for clearly labeled bot posts."""
    return random.randint(0, 20), random.randint(0, 3)


TOPIC_FACTS = {
    "crypto": [
        {
            "content": (
                "Bitcoin isn't anonymous: transactions are recorded on a public "
                "blockchain, and Bitcoin.org notes that its use leaves public records."
            ),
            "source_label": "Bitcoin.org FAQ",
            "source_url": "https://bitcoin.org/en/faq#is-bitcoin-anonymous",
        },
        {
            "content": (
                "Bitcoin.org explains that no single person or organization owns "
                "the Bitcoin network; participants choose which software rules to use."
            ),
            "source_label": "Bitcoin.org FAQ",
            "source_url": "https://bitcoin.org/en/faq#who-controls-the-bitcoin-network",
        },
    ],
    "sports": [
        {
            "content": (
                "IFAB Law 7 sets a standard football match at two 45-minute halves. "
                "The referee can add time for stoppages."
            ),
            "source_label": "IFAB Law 7",
            "source_url": "https://www.theifab.com/laws/latest/the-duration-of-the-match/",
        },
        {
            "content": (
                "In cricket, an over is made up of six valid balls; wides and "
                "no-balls do not count toward those six."
            ),
            "source_label": "MCC Laws of Cricket, Law 17",
            "source_url": "https://www.lords.org/mcc/the-laws-of-cricket/the-over",
        },
    ],
    "memes": [
        {
            "content": (
                "The word “meme” was coined by biologist Richard Dawkins in 1976 "
                "for an idea or cultural element that spreads through imitation."
            ),
            "source_label": "Encyclopaedia Britannica",
            "source_url": "https://www.britannica.com/topic/meme",
        },
    ],
    "mental-health": [
        {
            "content": (
                "The WHO reports that regular physical activity is associated "
                "with reduced symptoms of depression and anxiety in adults."
            ),
            "source_label": "World Health Organization",
            "source_url": "https://www.who.int/news-room/fact-sheets/detail/physical-activity",
        },
        {
            "content": (
                "The WHO defines physical activity broadly: it includes movement "
                "during transport, work, household tasks, sport, and leisure."
            ),
            "source_label": "World Health Organization",
            "source_url": "https://www.who.int/news-room/fact-sheets/detail/physical-activity",
        },
    ],
    "rant": [
        {
            "content": (
                "A “rant” is an extended, emphatic speech or complaint; the word "
                "can describe both the speech and the act of delivering it."
            ),
            "source_label": "Wiktionary",
            "source_url": "https://en.wiktionary.org/wiki/rant",
        },
    ],
    "stories": [
        {
            "content": (
                "The U.S. National Archives' transcription of the Declaration "
                "of Independence is headed “In Congress, July 4, 1776.”"
            ),
            "source_label": "U.S. National Archives",
            "source_url": "https://www.archives.gov/founding-docs/declaration-transcript",
        },
    ],
    "confession": [
        {
            "content": (
                "A confession is a statement in which someone acknowledges "
                "something they did or believe."
            ),
            "source_label": "Wiktionary",
            "source_url": "https://en.wiktionary.org/wiki/confession",
        },
    ],
    "music": [
        {
            "content": (
                "The NIH's NIDCD explains that sound waves vibrate the eardrum; "
                "three tiny middle-ear bones then pass those vibrations along."
            ),
            "source_label": "NIH / NIDCD",
            "source_url": "https://www.nidcd.nih.gov/health/how-do-we-hear",
        },
        {
            "content": (
                "In the cochlea, hair cells near its wider end detect higher-pitched "
                "sounds, while cells closer to the center detect lower pitches."
            ),
            "source_label": "NIH / NIDCD",
            "source_url": "https://www.nidcd.nih.gov/health/how-do-we-hear",
        },
    ],
}


async def _post_topic_fact(db, topic: str) -> bool:
    facts = list(TOPIC_FACTS.get(topic, []))
    random.shuffle(facts)
    cycle_seconds = max(1, BOT_INTERVAL) * len(TOPIC_FACTS)
    cycle = int(_now_utc().timestamp() // cycle_seconds)
    for fact in facts:
        key = _hash_key("topic-fact", topic, fact["content"], str(cycle))
        if await db.bot_posted.find_one({"key": key}):
            continue

        now = _now_utc()
        hugs, fugs = _seed_reactions()
        await db.posts.insert_one({
            "id": str(uuid.uuid4()),
            "content": fact["content"],
            "topic": topic,
            "image": None,
            "sudo_name": None,
            "bot_name": None,
            "device_id": f"bot_{topic}",
            "hugs": hugs,
            "fugs": fugs,
            "created_at": _iso(now),
            "expires_at": _iso(now + timedelta(hours=24)),
            "report_count": 0,
            "hidden": False,
            "is_bot": True,
            "reactions": True,
            "source": "pluto-topic-fact",
            "source_label": fact["source_label"],
            "source_url": fact["source_url"],
            "lang": "en",
        })
        await db.bot_posted.insert_one({
            "key": key,
            "kind": "topic-fact",
            "topic": topic,
            "ts": _iso(now),
        })
        logger.info("source-linked fact posted to #%s", topic)
        return True
    return False


def _now_utc():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _hash_key(*parts: str) -> str:
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()


def _strip_html_to_text(s: str) -> str:
    if not s:
        return ""
    # Drop "submitted by ..." footer added by Reddit
    s = re.sub(r"<table>.*?</table>", " ", s, flags=re.S)
    # Replace <br>, <p> with newlines
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</p>", "\n\n", s, flags=re.I)
    # Drop all other tags
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s*\n\s*\n\s*", "\n\n", s)
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def _extract_image(html_str: str) -> Optional[str]:
    if not html_str:
        return None
    m = re.search(r'<img[^>]+src="([^"]+)"', html_str)
    if not m:
        return None
    url = html.unescape(m.group(1))
    if any(url.lower().split("?", 1)[0].endswith(ext)
           for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif")):
        return url
    return None


def _extract_external_link(html_str: str) -> Optional[str]:
    """Return the FIRST external (non-reddit) URL found in HTML body."""
    if not html_str:
        return None
    for url in re.findall(r'href="([^"]+)"', html_str):
        u = html.unescape(url)
        ul = u.lower()
        if ul.startswith("http") and ("reddit.com" not in ul and "redd.it" not in ul):
            return u
    return None


# Plain-text URL detector for bot post bodies. We refuse any item whose
# body (after HTML stripping) contains a URL — bots must never post links.
_PLAINTEXT_URL_RE = re.compile(
    r"(?ix)\b(?:https?://[^\s<>]+|www\.[^\s<>]+|"
    r"(?:[a-z0-9-]+\.)+(?:com|net|org|io|co|gg|app|dev|xyz|me|info|biz|ai|"
    r"so|us|uk|de|fr|in|tv|cn|ru|jp|tech|live|stream|link|store|onion)"
    r"(?:/[^\s<>]*)?)"
)


def _contains_plaintext_url(s: str) -> bool:
    return bool(s) and bool(_PLAINTEXT_URL_RE.search(s))


def _detect_provider(url: str) -> Optional[str]:
    if not url:
        return None
    u = url.lower()
    if "spotify.com" in u or "spotify:" in u:
        return "spotify"
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    return None


def _fetch_rss_sync(sub: str, limit: int = 25) -> List[dict]:
    """Fetch RSS atom feed for a subreddit and parse into list of dicts."""
    try:
        url = f"https://www.reddit.com/r/{sub}/hot/.rss?limit={limit}"
        r = requests.get(
            url,
            headers={"User-Agent": REDDIT_UA, "Accept": "application/atom+xml"},
            timeout=12,
        )
        if r.status_code != 200:
            logger.warning("reddit RSS %s -> %s", sub, r.status_code)
            return []
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as e:
            logger.warning("xml parse %s: %s", sub, e)
            return []
        out = []
        for entry in root.findall("a:entry", ATOM_NS):
            title_el = entry.find("a:title", ATOM_NS)
            content_el = entry.find("a:content", ATOM_NS)
            id_el = entry.find("a:id", ATOM_NS)
            link_el = entry.find("a:link", ATOM_NS)
            thumb_el = entry.find("m:thumbnail", ATOM_NS)
            out.append({
                "title": (title_el.text or "").strip() if title_el is not None else "",
                "content_html": content_el.text or "" if content_el is not None else "",
                "id": (id_el.text or "") if id_el is not None else "",
                "comments_url": link_el.get("href") if link_el is not None else "",
                "thumbnail": thumb_el.get("url") if thumb_el is not None else None,
                "sub": sub,
            })
        return out
    except Exception as e:
        logger.warning("rss fetch failed %s: %s", sub, e)
        return []


async def fetch_subreddit(sub: str, limit: int = 25):
    return await asyncio.to_thread(_fetch_rss_sync, sub, limit)


# ---------------------------------------------------------------------------
# Billboard Hot 100 — global trending songs, refreshed weekly by Billboard.
# Scraping the public HTML page (no key required). If it is unavailable, the
# bot skips posting a chart track rather than presenting stale songs as current.
# ---------------------------------------------------------------------------
BILLBOARD_URL = "https://www.billboard.com/charts/hot-100/"
BILLBOARD_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36"
)

def _fetch_billboard_sync(limit: int = 50) -> List[Tuple[str, str]]:
    """Scrape Billboard Hot 100 with BeautifulSoup for stable extraction.

    Billboard layout (as of 2025): each chart row is an
    ``<li class="o-chart-results-list__item">``. The row containing the song
    has an ``<h3 id="title-of-a-story">SONG</h3>`` followed by a sibling
    ``<span>ARTIST</span>``. Other rows in the same parent ``<ul>`` contain
    chart metadata (peak position, weeks on chart) — those have no h3.
    """
    try:
        from bs4 import BeautifulSoup

        r = requests.get(
            BILLBOARD_URL,
            headers={"User-Agent": BILLBOARD_UA, "Accept": "text/html"},
            timeout=15,
        )
        if r.status_code != 200:
            logger.warning("billboard %s", r.status_code)
            return []
        soup = BeautifulSoup(r.text, "lxml")
        results: List[Tuple[str, str]] = []
        seen = set()
        # Each chart entry is grouped in a top-level <ul>. The first <li>
        # inside it carries the rank, the second <li> carries song+artist.
        for h3 in soup.select('h3#title-of-a-story'):
            title = h3.get_text(strip=True)
            if not title:
                continue
            # The artist <span> immediately follows the title h3 inside the
            # same parent <li>.
            parent = h3.find_parent("li")
            if not parent:
                continue
            artist_span = h3.find_next("span")
            if not artist_span:
                continue
            artist = artist_span.get_text(strip=True)
            if not artist or artist == title:
                continue
            # Reject obvious metadata: artist field shouldn't be a pure number,
            # shouldn't be "—", and title shouldn't equal known label text.
            if re.fullmatch(r"[\d\-—\s]+", artist):
                continue
            if title.lower() in {"hot 100", "billboard hot 100", "this week",
                                 "last week", "peak position", "weeks on chart",
                                 "wks on chart", "songwriter(s)", "imprint/promotion label",
                                 "producer(s)", "gains in weekly performance", "share"}:
                continue
            if len(title) > 120 or len(artist) > 160:
                continue
            key = (title.lower(), artist.lower())
            if key in seen:
                continue
            seen.add(key)
            results.append((title, artist))
            if len(results) >= limit:
                break
        return results
    except Exception as e:
        logger.warning("billboard fetch failed: %s", e)
        return []


async def fetch_billboard_hot100(limit: int = 50) -> List[Tuple[str, str]]:
    scraped = await asyncio.to_thread(_fetch_billboard_sync, limit)
    if not scraped:
        logger.warning("Billboard chart unavailable; skipping music track post")
    return scraped


# ---------------------------------------------------------------------------
# YouTube search — returns first watchable video URL for a query, scraped
# from the public search results page (no API key needed).
# ---------------------------------------------------------------------------
_YT_SEARCH = "https://www.youtube.com/results?search_query={}"
_YT_VIDEO_ID_RE = re.compile(r'"videoId":"([a-zA-Z0-9_-]{11})"')
_YT_THUMB = "https://i.ytimg.com/vi/{vid}/hqdefault.jpg"


def _yt_search_sync(query: str) -> Optional[Tuple[str, str]]:
    """Return (url, thumbnail) for the first video result, or None."""
    try:
        from urllib.parse import quote_plus

        q = quote_plus(f"{query} official audio")
        r = requests.get(
            _YT_SEARCH.format(q),
            headers={"User-Agent": BILLBOARD_UA, "Accept-Language": "en-US,en"},
            timeout=12,
        )
        if r.status_code != 200:
            return None
        m = _YT_VIDEO_ID_RE.search(r.text)
        if not m:
            return None
        vid = m.group(1)
        return (
            f"https://www.youtube.com/watch?v={vid}",
            _YT_THUMB.format(vid=vid),
        )
    except Exception as e:
        logger.warning("yt search failed for %r: %s", query, e)
        return None


async def yt_search_first(query: str) -> Optional[Tuple[str, str]]:
    return await asyncio.to_thread(_yt_search_sync, query)


def _clean(s: Optional[str], limit: int = 1000) -> str:
    if not s:
        return ""
    return s.replace("\u200b", "").strip()[:limit]


def _fetch_latest_news_sync(topic: str, limit: int = 20) -> List[dict]:
    feed = LIVE_TOPIC_FEEDS.get(topic)
    if not feed:
        return []

    source_label, feed_url = feed
    try:
        response = requests.get(
            feed_url,
            headers={
                "User-Agent": REDDIT_UA,
                "Accept": "application/rss+xml, application/xml",
            },
            timeout=12,
        )
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError) as exc:
        logger.warning("news RSS fetch failed for %s: %s", topic, exc)
        return []

    cutoff = _now_utc() - timedelta(days=3)
    articles = []
    for item in root.findall(".//item"):
        title = _clean(item.findtext("title"), 240)
        url = _clean(item.findtext("link"), 1000)
        published = _clean(item.findtext("pubDate"), 100)
        if not title or not url or not url.startswith(("https://", "http://")):
            continue
        if published:
            try:
                published_at = parsedate_to_datetime(published)
            except (TypeError, ValueError, OverflowError):
                logger.warning("skipping RSS item with invalid date from %s", source_label)
                continue
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=timezone.utc)
            if published_at < cutoff:
                continue
        articles.append({
            "title": title,
            "url": url,
            "source_label": source_label,
        })
        if len(articles) >= limit:
            break
    return articles


async def _post_latest_topic_news(db, topic: str) -> bool:
    articles = await asyncio.to_thread(_fetch_latest_news_sync, topic)
    for article in articles:
        title = article["title"]
        url = article["url"]
        key = _hash_key("live-news", topic, url)
        if await db.bot_posted.find_one({"key": key}):
            continue

        now = _now_utc()
        hugs, fugs = _seed_reactions()
        await db.posts.insert_one({
            "id": str(uuid.uuid4()),
            "content": title,
            "topic": topic,
            "image": None,
            "sudo_name": None,
            "bot_name": None,
            "device_id": f"bot_{topic}_news",
            "hugs": hugs,
            "fugs": fugs,
            "created_at": _iso(now),
            "expires_at": _iso(now + timedelta(hours=24)),
            "report_count": 0,
            "hidden": False,
            "is_bot": True,
            "reactions": True,
            "source": f"{article['source_label']} RSS",
            "source_label": article["source_label"],
            "source_url": url,
            "lang": "en",
        })
        await db.bot_posted.insert_one({
            "key": key,
            "kind": "live-news",
            "topic": topic,
            "ts": _iso(now),
        })
        logger.info("latest %s headline posted from %s", topic, article["source_label"])
        return True
    return False


async def _post_topic(db, topic: str) -> bool:
    subs = list(TOPIC_SOURCES.get(topic, []))
    if not subs:
        return False
    random.shuffle(subs)
    skip_phrases = (
        "welcome to /r/",
        "this post contains content not supported",
        "submitted by /u/automoderator",
        "weekly thread",
        "monthly thread",
        "daily discussion",
        "megathread",
    )
    for sub in subs:
        items = await fetch_subreddit(sub, limit=25)
        random.shuffle(items)
        for it in items:
            title = _clean(it["title"], 240)
            if not title:
                continue
            tlow = title.lower()
            if any(p in tlow for p in skip_phrases):
                continue
            rid = it["id"] or title
            key = _hash_key("post", topic, rid)
            if await db.bot_posted.find_one({"key": key}):
                continue

            body = _strip_html_to_text(it["content_html"])
            body = re.sub(r"\s*\[link\]\s*\[comments\]\s*$", "", body)
            # Strip Reddit's "submitted by /u/..." footer (sometimes truncated)
            body = re.sub(r"\s*submitted by\s*/?u/[\w\-_]*.*$", "", body, flags=re.S)
            body_low = body.lower()
            if any(p in body_low for p in skip_phrases):
                continue
            # Rule: bots must NEVER post links. Skip the whole Reddit item
            # if either the title or body contains any URL.
            if _contains_plaintext_url(title) or _contains_plaintext_url(body):
                logger.debug("bot skip r/%s — contains URL", sub)
                continue
            body = body[:700].strip()
            content = title if not body else f"{title}\n\n{body}"
            content = content[:1000]

            image = _extract_image(it["content_html"])
            if not image and it["thumbnail"] and it["thumbnail"].startswith("http"):
                image = it["thumbnail"]

            now = _now_utc()
            hugs, fugs = _seed_reactions()
            post = {
                "id": str(uuid.uuid4()),
                "content": content,
                "topic": topic,
                "image": None,  # No images on Pluto — text-only posts
                "sudo_name": None,
                "bot_name": None,
                "device_id": f"bot_{topic}",
                "hugs": hugs,
                "fugs": fugs,
                "created_at": _iso(now),
                "expires_at": _iso(now + timedelta(hours=24)),
                "report_count": 0,
                "hidden": False,
                "is_bot": True,
                "reactions": True,
                "source": f"r/{sub}",
                "lang": _bot_detect_lang(content),
            }
            await db.posts.insert_one(post)
            await db.bot_posted.insert_one({
                "key": key, "kind": "post", "topic": topic,
                "sub": sub, "rid": rid, "ts": _iso(now),
            })
            logger.info("bot post -> #%s (r/%s) %s", topic, sub, title[:60])
            return True
        await asyncio.sleep(0.5)
    return False


def _track_fingerprint(title: str, artist: str) -> str:
    """Loose key so 'Espresso' / 'espresso (sped up)' / 'Espresso - Sabrina'
    all collapse to the same fingerprint and we don't repost the same song."""
    s = f"{title} {artist}".lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)        # remove parentheticals
    s = re.sub(r"\b(official|audio|video|lyrics|hd|4k|remix|sped up|slowed|version)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


async def _post_music(db) -> bool:
    """Pick a fresh Billboard Hot 100 track and post it as a YouTube embed.

    Heavy dedup: we skip any track whose normalized title+artist fingerprint
    has been posted in the last 7 days, so the music feed truly rotates.
    """
    week_ago = _iso(_now_utc() - timedelta(days=7))
    tracks = await fetch_billboard_hot100(limit=80)
    random.shuffle(tracks)
    for title, artist in tracks:
        fp = _track_fingerprint(title, artist)
        if not fp:
            continue
        # Skip if we've already posted this song (any variant) recently
        if await db.bot_posted.find_one({"kind": "music_fp", "fp": fp, "ts": {"$gte": week_ago}}):
            continue
        if await db.music_posts.find_one({"track_fp": fp, "created_at": {"$gte": week_ago}}):
            continue

        # Find a playable YouTube URL for this track
        result = await yt_search_first(f"{artist} {title}")
        if not result:
            continue
        url, thumbnail = result
        # Belt-and-braces: skip if we somehow already have this exact URL
        if await db.music_posts.find_one({"link_url": url}):
            continue

        now = _now_utc()
        hugs, fugs = _seed_reactions()
        track = {
            "id": str(uuid.uuid4()),
            "link_url": url,
            "provider": "youtube",
            "title": title[:200],
            "artist": artist[:120],
            "thumbnail": thumbnail,
            "caption": "",
            "is_lyrics": False,
            "sudo_name": None,
            "bot_name": None,
            "tags": [],
            "device_id": "bot_music",
            "hugs": hugs,
            "fugs": fugs,
            "created_at": _iso(now),
            "expires_at": _iso(now + timedelta(hours=24)),
            "report_count": 0,
            "hidden": False,
            "is_bot": True,
            "reactions": True,
            "source": "billboard-hot-100",
            "track_fp": fp,
            "lang": "en",
        }
        await db.music_posts.insert_one(track)
        await db.bot_posted.insert_one({
            "key": _hash_key("music_fp", fp),
            "kind": "music_fp",
            "fp": fp,
            "ts": _iso(now),
        })
        logger.info("bot music drop -> %s — %s", artist, title)
        return True
    logger.info("music bot: no fresh track found this cycle")
    return False


# ---------------------------------------------------------------------------
# Music chatter — curated templates that post trending music news, lyric
# snippets, artist updates and viral discussion prompts to the #music topic.
# Pulls live trending data from Billboard so the talk feels of-the-moment,
# and rotates through chatter shapes so the feed never feels repetitive.
# ---------------------------------------------------------------------------
NEWS_TEMPLATES = [
    "{artist} just hit #1 with “{title}” and the streams are insane",
    "“{title}” by {artist} is climbing the charts faster than anyone expected",
    "people are saying {artist}’s new drop “{title}” is their best work yet",
    "the “{title}” era from {artist} is officially in full swing",
    "{artist} broke another streaming record with “{title}” over the weekend",
    "is “{title}” by {artist} the song of the year already? feels like it",
    "{artist} keeps charting — “{title}” is on every playlist rn",
    "“{title}” is the kind of {artist} drop that lives in your head for weeks",
]
ARTIST_UPDATES = [
    "{artist} hinted at new music coming and the fandom is unwell",
    "{artist} dropped a snippet on socials and i cannot stop replaying it",
    "{artist} is going on tour and tickets are gonna disappear in minutes",
    "rumor has it {artist} has a surprise album drop this month",
    "{artist} teased a collab and the internet has guesses",
    "{artist} just spoke about their songwriting process and it’s beautiful",
    "the documentary about {artist} that nobody asked for but everyone needed",
    "{artist} hit a billion streams milestone — wild numbers",
]
LYRIC_SNIPPETS = [
    "“i was sleepin’ in a stranger’s bed and tryna fall in love”",
    "“heart on the floor, somebody’s gonna sweep it up”",
    "“if i could write a song and make you sing along”",
    "“i don’t miss the old me, i miss the new me i thought i’d be”",
    "“everything is romantic to me”",
    "“we are not the same, i am a martian”",
    "“pretty boys, dirty hands, neon nights”",
    "“you said forever, baby i believed it”",
    "“tell me how to feel about you now”",
    "“i loved you in secret, that was the worst part”",
    "“we’ll be alright, we always are”",
    "“dancing alone to a love song that was meant for two”",
]
VIRAL_PROMPTS = [
    "what song is haunting you this week? mine is on loop",
    "drop a song that instantly fixes your mood. no skips",
    "underrated track of {year} that deserves more love?",
    "songs that aged like fine wine — go",
    "what’s your unpopular music opinion that will start a fight",
    "best song to scream-sing in the car at 1am?",
    "which artist do you actually trust to drop a perfect album?",
    "lyric that hit you so hard you had to pause the song?",
    "song that reminds you of a specific person and you wish it didn’t",
    "best opening 30 seconds of any song ever?",
    "song you used to hate but now you secretly love?",
    "which album do you put on when you need to feel like the main character?",
]


def _format_chatter(template: str, artist: str, title: str) -> str:
    return template.format(artist=artist, title=title, year=datetime.now(timezone.utc).year)


async def _insert_music_chatter_post(db, content: str, key: str, kind: str) -> bool:
    if not content or len(content.strip()) < 5:
        return False
    if _contains_plaintext_url(content):
        return False
    if await db.bot_posted.find_one({"key": key}):
        return False
    now = _now_utc()
    hugs, fugs = _seed_reactions()
    post = {
        "id": str(uuid.uuid4()),
        "content": content[:1000],
        "topic": "music",
        "image": None,
        "sudo_name": None,
        "bot_name": None,
        "device_id": "bot_music_chatter",
        "hugs": hugs,
        "fugs": fugs,
        "created_at": _iso(now),
        "expires_at": _iso(now + timedelta(hours=24)),
        "report_count": 0,
        "hidden": False,
        "is_bot": True,
        "reactions": True,
        "source": f"music-chatter:{kind}",
        "lang": _bot_detect_lang(content),
    }
    await db.posts.insert_one(post)
    await db.bot_posted.insert_one({
        "key": key, "kind": kind, "topic": "music", "ts": _iso(now),
    })
    logger.info("music chatter (%s) -> %s", kind, content[:60])
    return True


async def _post_music_chatter(db) -> bool:
    """Drop a single curated music chatter post to the #music topic per cycle.

    Rotates between four shapes — trending news, artist updates, lyric
    snippets, and viral discussion prompts. Uses live Billboard Hot 100
    data when forming news/artist posts so chatter stays relevant.
    """
    shape = random.choice(["news", "update", "lyric", "viral", "news", "viral"])

    if shape in ("news", "update"):
        tracks = await fetch_billboard_hot100(limit=40)
        random.shuffle(tracks)
        for title, artist in tracks:
            if shape == "news":
                template = random.choice(NEWS_TEMPLATES)
                content = _format_chatter(template, artist, title)
                key = _hash_key("music_chatter", "news", title, artist, template[:20])
            else:
                template = random.choice(ARTIST_UPDATES)
                content = _format_chatter(template, artist, title)
                key = _hash_key("music_chatter", "update", artist, template[:20])
            if await _insert_music_chatter_post(db, content, key, f"music_{shape}"):
                return True
        return False

    if shape == "lyric":
        random.shuffle(LYRIC_SNIPPETS)
        for snippet in LYRIC_SNIPPETS:
            content = f"{snippet} — this lyric is rent-free in my head"
            key = _hash_key("music_chatter", "lyric", snippet)
            if await _insert_music_chatter_post(db, content, key, "music_lyric"):
                return True
        return False

    # viral
    random.shuffle(VIRAL_PROMPTS)
    for prompt in VIRAL_PROMPTS:
        content = _format_chatter(prompt, "", "")
        key = _hash_key("music_chatter", "viral", prompt)
        if await _insert_music_chatter_post(db, content, key, "music_viral"):
            return True
    return False


async def run_once(db, topic: Optional[str] = None) -> dict:
    stats = {"posted": [], "skipped": [], "music": False, "chatter": False}
    topic = topic or random.choice(list(TOPIC_FACTS))
    if topic in LIVE_TOPIC_FEEDS:
        posted = False
        try:
            posted = await _post_latest_topic_news(db, topic)
        except Exception as e:
            logger.exception("latest news post for %s failed: %s", topic, e)

        if topic == "music":
            try:
                stats["music"] = await _post_music(db)
                posted = posted or stats["music"]
            except Exception as e:
                logger.exception("music track post failed: %s", e)

        (stats["posted"] if posted else stats["skipped"]).append(topic)
        return stats

    try:
        if await _post_topic_fact(db, topic):
            stats["posted"].append(topic)
        else:
            stats["skipped"].append(topic)
    except Exception as e:
        logger.exception("topic fact for %s failed: %s", topic, e)
        stats["skipped"].append(topic)
    return stats


async def bot_loop(db):
    if not BOTS_ENABLED:
        logger.info("bots disabled via BOTS_ENABLED=false")
        return
    logger.info(
        "topic automation online · interval=%ss · topics=%d",
        BOT_INTERVAL,
        len(TOPIC_FACTS),
    )
    try:
        await db.bot_posted.create_index("key", unique=True)
        await db.bot_posted.create_index("ts")
    except Exception:
        pass
    await asyncio.sleep(8)
    for live_topic in LIVE_TOPIC_FEEDS:
        try:
            stats = await run_once(db, live_topic)
            logger.info(
                "initial live topic cycle · topic=%s posted=%s music=%s",
                live_topic,
                stats["posted"],
                stats["music"],
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("initial live topic cycle for %s failed: %s", live_topic, e)

    topic_order = []
    while True:
        try:
            if not topic_order:
                topic_order = list(TOPIC_FACTS)
                random.shuffle(topic_order)
            stats = await run_once(db, topic_order.pop())
            logger.info(
                "bot cycle done · posted=%s skipped=%s music=%s chatter=%s",
                stats["posted"], stats["skipped"], stats["music"], stats.get("chatter"),
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("bot cycle crashed: %s", e)
        await asyncio.sleep(BOT_INTERVAL)


# ---------------------------------------------------------------------------
# Optional engagement loop. It is intentionally restricted to bot posts;
# real users' reaction counts are changed only by real user reactions.
# ---------------------------------------------------------------------------
ENGAGEMENT_INTERVAL = int(os.environ.get("PLUTO_ENGAGEMENT_INTERVAL", "300"))  # seconds
HUG_CAP = 200
FUG_CAP = 30
# Probability bias — natural feeds have ~6× more positive than negative reactions
HUG_PROB = 0.86


async def _bump_collection(db, coll, post_field_id: str = "id"):
    """Randomly increment reactions on recent bot posts, never human posts."""
    now = _now_utc()
    active_cutoff = _iso(now - timedelta(days=2))
    base_active = {
        "created_at": {"$gte": active_cutoff},
        "hidden": {"$ne": True},
        "is_bot": True,
    }
    bot_pipeline = [
        {"$match": base_active},
        {"$sample": {"size": random.randint(1, 3)}},
        {"$project": {"_id": 0, post_field_id: 1, "hugs": 1, "fugs": 1}},
    ]

    async def bump_one(doc):
        nonlocal bumped
        pid = doc.get(post_field_id)
        if not pid:
            return
        cur_h = doc.get("hugs") or 0
        cur_f = doc.get("fugs") or 0
        give_hug = random.random() < HUG_PROB
        current = cur_h if give_hug else cur_f
        cap = HUG_CAP if give_hug else FUG_CAP
        if current >= cap:
            return
        field = "hugs" if give_hug else "fugs"
        amount = min(random.randint(1, 3), cap - current)
        await coll.update_one({post_field_id: pid}, {"$inc": {field: amount}})
        bumped += 1

    bumped = 0
    try:
        if hasattr(coll, "aggregate"):
            async for doc in coll.aggregate(bot_pipeline):
                await bump_one(doc)
        else:
            docs = await coll.find({"is_bot": True})
            cutoff = now - timedelta(days=2)
            active_docs = []
            for doc in docs:
                if doc.get("hidden") is True or doc.get("is_bot") is not True:
                    continue
                try:
                    created = datetime.fromisoformat(
                        str(doc.get("created_at", "")).replace("Z", "+00:00")
                    )
                except ValueError:
                    logger.warning("skipping bot post with invalid created_at: %s", doc.get(post_field_id))
                    continue
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if created >= cutoff:
                    active_docs.append(doc)
            random.shuffle(active_docs)
            for doc in active_docs[:random.randint(1, 3)]:
                await bump_one(doc)
        if bumped:
            logger.info("engagement bumped %s items in %s", bumped, coll.name)
    except Exception as e:
        logger.warning("engagement bump failed: %s", e)


async def engagement_loop(db):
    """Background coroutine that updates simulated reactions on bot posts only."""
    if not BOTS_ENABLED:
        return
    logger.info("Pluto engagement loop online · interval=%ss", ENGAGEMENT_INTERVAL)
    await asyncio.sleep(12)
    while True:
        try:
            await _bump_collection(db, db.posts)
            await _bump_collection(db, db.music_posts)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("engagement loop crashed: %s", e)
        # Small jitter so bumps feel irregular like real users
        await asyncio.sleep(max(5, ENGAGEMENT_INTERVAL + random.randint(-8, 12)))
