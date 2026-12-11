"""
Modified version of server.py that uses JSON file storage instead of MongoDB
For preview/testing purposes when MongoDB is not available
"""

from fastapi import FastAPI, APIRouter, HTTPException, Header, Query
from starlette.middleware.cors import CORSMiddleware
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional, Literal
import uuid
import asyncio
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
import json


logger = logging.getLogger(__name__)

try:
    from .moderation import violation_for
except ImportError:
    from moderation import violation_for


# Language detection — used to flag posts so frontend can offer translation.
try:
    from langdetect import detect as _lang_detect, DetectorFactory
    DetectorFactory.seed = 0  # deterministic
except Exception:  # pragma: no cover
    _lang_detect = None


# Emergent LLM (Gemini) — for on-demand post translation.
try:
    from emergentintegrations.llm.chat import LlmChat, UserMessage
except Exception:  # pragma: no cover
    LlmChat = None
    UserMessage = None


ROOT_DIR = Path(__file__).parent
# Load environment variables from .env file if it exists
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT_DIR / '.env')
except ImportError:
    pass  # dotenv is optional for JSON mode

try:
    from .bot_service import BOTS_ENABLED, bot_loop, engagement_loop
except ImportError:
    from bot_service import BOTS_ENABLED, bot_loop, engagement_loop

# JSON Storage Setup
DUMMY_DB_PATH = Path(os.environ.get("PLUTO_JSON_DB_PATH", ROOT_DIR / "dummy.json"))


def load_db():
    """Load the entire database from JSON file"""
    if DUMMY_DB_PATH.exists():
        with open(DUMMY_DB_PATH) as f:
            return json.load(f)
    # Return default structure if file doesn't exist
    return {
        "posts": [],
        "music_posts": [],
        "post_reactions": [],
        "music_reactions": [],
        "reports": [],
        "bot_posted": []
    }


def save_db(data):
    """Save the entire database to JSON file"""
    with open(DUMMY_DB_PATH, 'w') as f:
        json.dump(data, f, indent=2, default=str)


def get_collection(collection_name):
    """Get a collection from the database"""
    db = load_db()
    return db.get(collection_name, [])


def update_collection(collection_name, new_data):
    """Update a collection in the database"""
    db = load_db()
    db[collection_name] = new_data
    save_db(db)


# Mock collection objects that mimic Motor's interface
class MockCollection:
    def __init__(self, name):
        self.name = name

    @staticmethod
    def _compare_values(left, right):
        if isinstance(left, str) and isinstance(right, str):
            try:
                left_dt = datetime.fromisoformat(left.replace("Z", "+00:00"))
                right_dt = datetime.fromisoformat(right.replace("Z", "+00:00"))
                if left_dt.tzinfo is None:
                    left_dt = left_dt.replace(tzinfo=timezone.utc)
                if right_dt.tzinfo is None:
                    right_dt = right_dt.replace(tzinfo=timezone.utc)
                left, right = left_dt, right_dt
            except ValueError:
                pass
        return left, right

    @classmethod
    def _matches(cls, doc, query):
        for key, expected in query.items():
            exists = key in doc
            actual = doc.get(key)
            if isinstance(expected, dict) and any(
                operator.startswith("$") for operator in expected
            ):
                for operator, operand in expected.items():
                    if operator == "$exists":
                        if exists != bool(operand):
                            return False
                        continue
                    if operator == "$ne":
                        if exists and actual == operand:
                            return False
                        continue
                    if operator == "$in":
                        if not exists or actual not in operand:
                            return False
                        continue
                    if not exists:
                        return False
                    left, right = cls._compare_values(actual, operand)
                    if operator == "$lt" and not left < right:
                        return False
                    if operator == "$lte" and not left <= right:
                        return False
                    if operator == "$gt" and not left > right:
                        return False
                    if operator == "$gte" and not left >= right:
                        return False
                    if operator not in {"$lt", "$lte", "$gt", "$gte"}:
                        if operator not in {"$exists", "$ne", "$in"}:
                            raise ValueError(f"Unsupported query operator: {operator}")
            elif not exists or actual != expected:
                return False
        return True

    @staticmethod
    def _project(doc, projection):
        result = doc.copy()
        if not projection:
            result.pop("_id", None)
            return result
        excluded = [key for key, value in projection.items() if value == 0]
        included = [key for key, value in projection.items() if value == 1]
        if included:
            result = {key: result[key] for key in included if key in result}
            if projection.get("_id", 1) and "_id" in doc:
                result["_id"] = doc["_id"]
        else:
            for key in excluded:
                result.pop(key, None)
        return result

    async def find_one(self, query, projection=None):
        """Find one document matching query"""
        collection = get_collection(self.name)
        for doc in collection:
            if self._matches(doc, query):
                return self._project(doc, projection)
        return None

    async def find(self, query=None, projection=None):
        """Find all documents matching query"""
        if query is None:
            query = {}
        collection = get_collection(self.name)
        results = []
        for doc in collection:
            if self._matches(doc, query):
                results.append(self._project(doc, projection))
        return results

    async def count_documents(self, query):
        """Count documents matching query"""
        results = await self.find(query)
        return len(results)

    async def insert_one(self, document):
        """Insert one document"""
        collection = get_collection(self.name)
        # Ensure document doesn't have _id (we'll use our own id field)
        doc_copy = document.copy()
        doc_copy.pop("_id", None)  # Remove MongoDB _id if present
        collection.append(doc_copy)
        update_collection(self.name, collection)

        # Return mock result object
        class MockResult:
            def __init__(self, doc_id):
                self.inserted_id = doc_id
        return MockResult(doc_copy.get("id", str(uuid.uuid4())))

    async def delete_one(self, query):
        """Delete one document matching query"""
        collection = get_collection(self.name)
        original_len = len(collection)
        new_collection = []
        deleted = False

        for doc in collection:
            if self._matches(doc, query) and not deleted:
                # Skip this document (delete it)
                deleted = True
                continue
            new_collection.append(doc)

        update_collection(self.name, new_collection)

        # Return mock result object
        class MockDeleteResult:
            def __init__(self, deleted_count):
                self.deleted_count = deleted_count
        return MockDeleteResult(1 if deleted else 0)

    async def delete_many(self, query):
        """Delete all documents matching query"""
        collection = get_collection(self.name)
        original_len = len(collection)
        # Keep documents that DON'T match the query
        new_collection = [
            doc for doc in collection if not self._matches(doc, query)
        ]
        deleted_count = original_len - len(new_collection)
        update_collection(self.name, new_collection)

        # Return mock result object
        class MockDeleteManyResult:
            def __init__(self, deleted_count):
                self.deleted_count = deleted_count
        return MockDeleteManyResult(deleted_count)

    async def update_one(self, query, update_dict):
        """Update one document matching query"""
        collection = get_collection(self.name)
        updated = False

        for i, doc in enumerate(collection):
            if self._matches(doc, query):
                # Apply update
                if "$set" in update_dict:
                    for key, value in update_dict["$set"].items():
                        doc[key] = value
                if "$inc" in update_dict:
                    for key, value in update_dict["$inc"].items():
                        doc[key] = doc.get(key, 0) + value
                updated = True
                break

        if updated:
            update_collection(self.name, collection)

        # Return mock result object
        class MockUpdateResult:
            def __init__(self, modified_count):
                self.modified_count = modified_count
        return MockUpdateResult(1 if updated else 0)

    async def update_many(self, query, update_dict):
        collection = get_collection(self.name)
        modified_count = 0
        for doc in collection:
            if not self._matches(doc, query):
                continue
            if "$set" in update_dict:
                doc.update(update_dict["$set"])
            if "$inc" in update_dict:
                for key, value in update_dict["$inc"].items():
                    doc[key] = doc.get(key, 0) + value
            modified_count += 1
        if modified_count:
            update_collection(self.name, collection)

        class MockUpdateManyResult:
            def __init__(self, count):
                self.modified_count = count
        return MockUpdateManyResult(modified_count)

    async def create_index(self, *args, **kwargs):
        """Mock index creation (no-op for JSON storage)"""
        pass



# Initialize mock database collections
def init_db():
    """Initialize database with default collections"""
    db = load_db()
    # Ensure all expected collections exist
    expected_collections = ["posts", "music_posts", "post_reactions", "music_reactions", "reports", "bot_posted"]
    for coll in expected_collections:
        if coll not in db:
            db[coll] = []
    save_db(db)

    # Return mock database object
    class MockDatabase:
        def __init__(self):
            self.posts = MockCollection("posts")
            self.music_posts = MockCollection("music_posts")
            self.post_reactions = MockCollection("post_reactions")
            self.music_reactions = MockCollection("music_reactions")
            self.reports = MockCollection("reports")
            self.bot_posted = MockCollection("bot_posted")

        def __getitem__(self, name):
            if name not in expected_collections:
                raise KeyError(name)
            return MockCollection(name)

    return MockDatabase()


# Initialize database
db = init_db()

MOD_KEY = os.environ.get('MOD_KEY', 'pluto-mod-2026')
REPORT_HIDE_THRESHOLD = 3
EMERGENT_LLM_KEY = os.environ.get('EMERGENT_LLM_KEY', '')

# Language detection function (same as original)
def _detect_lang(text: str) -> str:
    """Best-effort language code (ISO 639-1) for a post body. Falls back
    to 'en' on any failure. Very short text (< 8 chars) is assumed English
    since detectors are unreliable on tiny strings."""
    if not text or len(text.strip()) < 8 or _lang_detect is None:
        return "en"
    # If the body is dominated by ASCII letters and looks like English-ish
    # script, langdetect can still confidently misclassify slang. Keep the
    # raw guess and let the frontend decide whether to surface the
    # "see translation" affordance.
    try:
        code = _lang_detect(text)
        return (code or "en").split("-", 1)[0].lower()
    except Exception:
        return "en"

app = FastAPI(title="Pluto API (JSON Storage Mode)")
api_router = APIRouter(prefix="/api")
# ============================================================
# TOPICS (seeded on startup)
# ============================================================
TOPICS_SEED = [
    {"slug": "crypto", "name": "Crypto", "icon": "Bitcoin", "color": "#F7931A"},
    {"slug": "sports", "name": "Sports", "icon": "Trophy", "color": "#34C759"},
    {"slug": "memes", "name": "Memes", "icon": "Laugh", "color": "#FFCC00"},
    {"slug": "mental-health", "name": "Mental Health", "icon": "HeartPulse", "color": "#FF6B9D"},
    {"slug": "rant", "name": "Rant", "icon": "Zap", "color": "#00F0FF"},
    {"slug": "stories", "name": "Stories", "icon": "BookOpen", "color": "#B026FF"},
    {"slug": "confession", "name": "Confession", "icon": "Eye", "color": "#FF3B30"},
    {"slug": "music", "name": "Music", "icon": "Music", "color": "#7B61FF"},
]

# ============================================================
# Models
# ============================================================
def now_utc():
    return datetime.now(timezone.utc)

def iso(dt: datetime) -> str:
    return dt.isoformat()

class Topic(BaseModel):
    slug: str
    name: str
    icon: str
    color: str

class PostCreate(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    topic: str
    image: Optional[str] = None  # base64 data url
    sudo_name: Optional[str] = None
    device_id: str
    is_lyrics: bool = False

class Post(BaseModel):
    id: str
    content: str
    topic: str
    image: Optional[str] = None
    sudo_name: Optional[str] = None
    device_id: str
    hugs: int = 0
    fugs: int = 0
    created_at: str
    expires_at: str
    report_count: int = 0
    hidden: bool = False
    is_bot: bool = False
    bot_name: Optional[str] = None
    reactions: bool = False
    source_label: Optional[str] = None
    source_url: Optional[str] = None
    lang: str = "en"
    is_lyrics: bool = False

class MusicCreate(BaseModel):
    link_url: str = Field(min_length=8, max_length=600)
    provider: Optional[str] = None  # spotify | youtube
    title: Optional[str] = None
    artist: Optional[str] = None
    thumbnail: Optional[str] = None
    caption: Optional[str] = ""
    is_lyrics: bool = False
    sudo_name: Optional[str] = None
    tags: List[str] = []
    device_id: str

class MusicPost(BaseModel):
    id: str
    link_url: str
    provider: str = "youtube"
    title: str = ""
    artist: str = ""
    thumbnail: Optional[str] = None
    caption: str = ""
    is_lyrics: bool = False
    sudo_name: Optional[str] = None
    tags: List[str] = []
    device_id: str
    hugs: int = 0
    fugs: int = 0
    created_at: str
    expires_at: str
    report_count: int = 0
    hidden: bool = False
    is_bot: bool = False
    bot_name: Optional[str] = None
    reactions: bool = False
    source_label: Optional[str] = None
    source_url: Optional[str] = None
    lang: str = "en"

class ReactionCreate(BaseModel):
    device_id: str
    type: Literal["hug", "fug"]

class ReportCreate(BaseModel):
    target_type: Literal["post", "music"]
    target_id: str
    device_id: str
    reason: Optional[str] = ""

# ============================================================
# Helpers (same as original)
# ============================================================
async def cleanup_expired():
    """Delete posts past expires_at (24h auto-delete)."""
    now_iso = iso(now_utc())
    await db.posts.delete_many({"expires_at": {"$lt": now_iso}})

def strip_id(doc):
    if doc and "_id" in doc:
        doc.pop("_id", None)
    return doc

# ============================================================
# Topics
# ============================================================
@api_router.get("/topics")
async def list_topics():
    return TOPICS_SEED

# ============================================================
# Posts
# ============================================================
@api_router.get("/posts")
async def list_posts(
    topic: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    skip: int = Query(0, ge=0),
):
    await cleanup_expired()
    q = {"hidden": False}
    if topic and topic != "all":
        q["topic"] = topic
    cursor = await db.posts.find(q)
    # Apply skip and limit manually
    results = cursor[skip:skip+limit]
    return results

@api_router.get("/posts/trending")
async def trending_posts(limit: int = 5):
    await cleanup_expired()
    cursor = await db.posts.find({"hidden": False})
    # Sort by created_at descending (newest first)
    sorted_cursor = sorted(cursor, key=lambda x: x["created_at"], reverse=True)
    return sorted_cursor[:limit]

@api_router.get("/posts/{post_id}")
async def get_post(post_id: str):
    """Single post fetch — used by the per-post share page (/post/:id).
    Returns the post even if it has expired? No — expired posts are deleted
    on read. Hidden posts (3+ reports) are not exposed."""
    await cleanup_expired()
    post = await db.posts.find_one({"id": post_id, "hidden": False})
    if not post:
        raise HTTPException(404, "Post not found")
    post.pop("content_norm", None)
    post.pop("translation_en", None)
    return post

@api_router.post("/posts", response_model=Post)
async def create_post(payload: PostCreate):
    valid_slugs = {t["slug"] for t in TOPICS_SEED}
    if payload.topic not in valid_slugs:
        raise HTTPException(400, "Invalid topic")

    content = payload.content.strip()

    # is_lyrics is only valid on the #music topic — silently drop the flag
    # for any other topic so it can't be used to bypass moderation.
    lyrics_mode = bool(payload.is_lyrics) and payload.topic == "music"

    if not content:
        raise HTTPException(400, "Post content cannot be empty.")

    reason = violation_for(content, allow_sexual=lyrics_mode)
    if reason:
        raise HTTPException(400, reason)

    # For JSON mode, we'll skip image moderation too
    image_to_store: Optional[str] = None
    if payload.image:
        image_to_store = payload.image
        # In real implementation: verdict = await moderate_image_data_url(payload.image)

    # Spam protection checks (simplified for JSON mode)
    # In a full implementation, you'd want to implement these properly

    created = now_utc()
    expires = created + timedelta(hours=24)
    post = Post(
        id=str(uuid.uuid4()),
        content=content,
        topic=payload.topic,
        image=image_to_store,
        sudo_name=(payload.sudo_name or "").strip()[:24] or None,
        device_id=payload.device_id,
        created_at=iso(created),
        expires_at=iso(expires),
        lang=_detect_lang(content),
        is_lyrics=lyrics_mode,
    )
    doc = post.model_dump()
    # content_norm would be set here for dedup in real implementation
    await db.posts.insert_one(doc)
    return post

# ============================================================
# Post reactions (Hug / Fug) — mirrors music reactions
# ============================================================
@api_router.post("/posts/{post_id}/reaction")
async def react_post(post_id: str, payload: ReactionCreate):
    post = await db.posts.find_one({"id": post_id}, {"_id": 0})
    if not post:
        raise HTTPException(404, "Post not found")
    existing = await db.post_reactions.find_one(
        {"post_id": post_id, "device_id": payload.device_id}
    )
    if existing:
        if existing["type"] == payload.type:
            await db.post_reactions.delete_one(
                {"post_id": post_id, "device_id": payload.device_id}
            )
            await db.posts.update_one(
                {"id": post_id}, {"$inc": {f"{existing['type']}s": -1}}
            )
            return {"ok": True, "action": "removed", "type": existing["type"]}
        else:
            await db.post_reactions.update_one(
                {"post_id": post_id, "device_id": payload.device_id},
                {"$set": {"type": payload.type, "updated_at": iso(now_utc())}},
            )
            await db.posts.update_one(
                {"id": post_id},
                {"$inc": {f"{existing['type']}s": -1, f"{payload.type}s": 1}},
            )
            return {"ok": True, "action": "switched", "type": payload.type}
    else:
        await db.post_reactions.insert_one({
            "id": str(uuid.uuid4()),
            "post_id": post_id,
            "device_id": payload.device_id,
            "type": payload.type,
            "created_at": iso(now_utc()),
        })
        await db.posts.update_one(
            {"id": post_id}, {"$inc": {f"{payload.type}s": 1}}
        )
        return {"ok": True, "action": "added", "type": payload.type}

@api_router.get("/posts/{post_id}/my-reaction")
async def my_post_reaction(post_id: str, device_id: str):
    rec = await db.post_reactions.find_one(
        {"post_id": post_id, "device_id": device_id}, {"_id": 0}
    )
    return {"type": rec["type"] if rec else None}

# ============================================================
# Music
# ============================================================
async def cleanup_expired_music():
    """Delete music posts past expires_at (24h)."""
    now_iso = iso(now_utc())
    await db.music_posts.delete_many({"expires_at": {"$lt": now_iso}})

@api_router.get("/music")
async def list_music(limit: int = 30, skip: int = 0):
    await cleanup_expired_music()
    tracks = await db.music_posts.find(
        {"hidden": False, "link_url": {"$exists": True}}, {"_id": 0}
    )
    tracks.sort(key=lambda track: track.get("created_at", ""), reverse=True)
    return tracks[skip:skip + limit]

@api_router.get("/music/featured")
async def featured_music(limit: int = 4):
    await cleanup_expired_music()
    tracks = await db.music_posts.find(
        {"hidden": False, "link_url": {"$exists": True}}, {"_id": 0}
    )
    tracks.sort(key=lambda track: track.get("created_at", ""), reverse=True)
    tracks.sort(key=lambda track: track.get("hugs", 0), reverse=True)
    return tracks[:limit]

def detect_provider(url: str) -> Optional[str]:
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower().rstrip(".")
    if host == "spotify.com" or host.endswith(".spotify.com"):
        return "spotify"
    if host in {"youtube.com", "youtu.be"} or host.endswith(".youtube.com"):
        return "youtube"
    return None

@api_router.post("/music", response_model=MusicPost)
async def upload_music(payload: MusicCreate):
    provider = detect_provider(payload.link_url)
    if not provider or (payload.provider and payload.provider != provider):
        raise HTTPException(400, "Only Spotify or YouTube links are supported.")

    # Apply content rules to caption only (link is whitelisted spotify/youtube).
    # Music captions can carry explicit lyrics when payload.is_lyrics is true.
    caption = (payload.caption or "").strip()
    if caption:
        reason = violation_for(caption, allow_sexual=bool(payload.is_lyrics))
        if reason:
            raise HTTPException(400, reason)

    one_hour_ago = iso(now_utc() - timedelta(hours=1))
    recent_count = await db.music_posts.count_documents({
        "device_id": payload.device_id,
        "created_at": {"$gte": one_hour_ago}
    })
    if recent_count >= 5:
        raise HTTPException(429, "Slow down — too many uploads.")
    created = now_utc()
    track = MusicPost(
        id=str(uuid.uuid4()),
        link_url=payload.link_url.strip(),
        provider=provider,
        title=(payload.title or "").strip()[:200],
        artist=(payload.artist or "").strip()[:120],
        thumbnail=payload.thumbnail,
        caption=(payload.caption or "").strip()[:800],
        is_lyrics=bool(payload.is_lyrics),
        sudo_name=(payload.sudo_name or "").strip()[:24] or None,
        tags=[t.strip().lstrip("#") for t in payload.tags if t.strip()][:8],
        device_id=payload.device_id,
        created_at=iso(created),
        expires_at=iso(created + timedelta(hours=24)),
        lang=_detect_lang(caption),
    )
    await db.music_posts.insert_one(track.model_dump())
    return track

@api_router.post("/music/{music_id}/reaction")
async def react_music(music_id: str, payload: ReactionCreate):
    track = await db.music_posts.find_one({"id": music_id}, {"_id": 0})
    if not track:
        raise HTTPException(404, "Track not found")
    existing = await db.music_reactions.find_one({"music_id": music_id, "device_id": payload.device_id})
    if existing:
        if existing["type"] == payload.type:
            # Toggle off
            await db.music_reactions.delete_one({"music_id": music_id, "device_id": payload.device_id})
            await db.music_posts.update_one({"id": music_id}, {"$inc": {f"{existing['type']}s": -1}})
            return {"ok": True, "action": "removed", "type": existing["type"]}
        else:
            # Switch reaction
            await db.music_reactions.update_one(
                {"music_id": music_id, "device_id": payload.device_id},
                {"$set": {"type": payload.type, "updated_at": iso(now_utc())}}
            )
            await db.music_posts.update_one(
                {"id": music_id},
                {"$inc": {f"{existing['type']}s": -1, f"{payload.type}s": 1}}
            )
            return {"ok": True, "action": "switched", "type": payload.type}
    else:
        await db.music_reactions.insert_one({
            "id": str(uuid.uuid4()),
            "music_id": music_id,
            "device_id": payload.device_id,
            "type": payload.type,
            "created_at": iso(now_utc()),
        })
        await db.music_posts.update_one({"id": music_id}, {"$inc": {f"{payload.type}s": 1}})
        return {"ok": True, "action": "added", "type": payload.type}

@api_router.get("/music/{music_id}/my-reaction")
async def my_reaction(music_id: str, device_id: str):
    rec = await db.music_reactions.find_one({"music_id": music_id, "device_id": device_id}, {"_id": 0})
    return {"type": rec["type"] if rec else None}


@api_router.post("/music/{music_id}/translate")
async def translate_music(music_id: str):
    """Translate a music post's caption to English via Gemini 2.5 Flash.
    Cached on the music doc after first call."""
    await cleanup_expired_music()
    track = await db.music_posts.find_one({"id": music_id}, {"_id": 0})
    if not track:
        raise HTTPException(404, "Track not found")
    caption = (track.get("caption") or "").strip()
    if not caption:
        return {"translation": "", "lang": track.get("lang", "en"), "cached": False}

    cached = track.get("translation_en")
    if cached:
        return {
            "translation": cached,
            "lang": track.get("lang", "en"),
            "cached": True,
        }
    if track.get("lang", "en") == "en":
        return {
            "translation": caption,
            "lang": track.get("lang", "en"),
            "cached": False,
        }

    if not EMERGENT_LLM_KEY or LlmChat is None:
        raise HTTPException(503, "Translation service unavailable.")

    try:
        chat = LlmChat(
            api_key=EMERGENT_LLM_KEY,
            session_id=f"translate-music-{music_id}",
            system_message=(
                "You are a translation engine. Translate the user's text to "
                "natural, casual English. Preserve emojis, slang vibe, line "
                "breaks, and any musical lyric formatting. If the text is "
                "already in English, return it unchanged. Do NOT add any "
                "explanation, prefix, suffix, or quotes — output the "
                "translation only."
            ),
        ).with_model("gemini", "gemini-2.5-flash")
        msg = UserMessage(text=caption)
        result = await chat.send_message(msg)
        translation = (result or "").strip()
        if len(translation) >= 2 and translation[0] in '"“' and translation[-1] in '"”':
            translation = translation[1:-1].strip()
    except Exception as e:
        logger.exception("music translation failed: %s", e)
        raise HTTPException(502, "Translation failed. Try again later.")

    await db.music_posts.update_one(
        {"id": music_id},
        {"$set": {"translation_en": translation}},
    )
    return {
        "translation": translation,
        "lang": track.get("lang", "en"),
        "cached": False,
    }

@api_router.post("/posts/{post_id}/translate")
async def translate_post(post_id: str):
    await cleanup_expired()
    post = await db.posts.find_one({"id": post_id, "hidden": False})
    if not post:
        raise HTTPException(404, "Post not found")
    content = (post.get("content") or "").strip()
    if not content:
        return {"translation": "", "lang": post.get("lang", "en"), "cached": False}

    cached = post.get("translation_en")
    if cached:
        return {"translation": cached, "lang": post.get("lang", "en"), "cached": True}
    if post.get("lang", "en") == "en":
        return {
            "translation": content,
            "lang": post.get("lang", "en"),
            "cached": False,
        }
    if not EMERGENT_LLM_KEY or LlmChat is None:
        raise HTTPException(503, "Translation service unavailable.")

    try:
        chat = LlmChat(
            api_key=EMERGENT_LLM_KEY,
            session_id=f"translate-{post_id}",
            system_message=(
                "You are a translation engine. Translate the user's text to "
                "natural, casual English. Preserve emojis, slang vibe, and "
                "line breaks. If the text is already in English, return it "
                "unchanged. Do NOT add any explanation, prefix, suffix, or "
                "quotes — output the translation only."
            ),
        ).with_model("gemini", "gemini-2.5-flash")
        translation = (await chat.send_message(UserMessage(text=content)) or "").strip()
        if len(translation) >= 2 and translation[0] in '"“' and translation[-1] in '"”':
            translation = translation[1:-1].strip()
    except Exception as error:
        logger.exception("post translation failed: %s", error)
        raise HTTPException(502, "Translation failed. Try again later.")

    await db.posts.update_one({"id": post_id}, {"$set": {"translation_en": translation}})
    return {"translation": translation, "lang": post.get("lang", "en"), "cached": False}


@api_router.post("/reports")
async def create_report(payload: ReportCreate):
    if payload.target_type == "post":
        await cleanup_expired()
        collection_name = "posts"
    else:
        await cleanup_expired_music()
        collection_name = "music_posts"

    target = await db[collection_name].find_one({"id": payload.target_id})
    if not target:
        raise HTTPException(404, "Target not found")

    report_query = {
        "target_type": payload.target_type,
        "target_id": payload.target_id,
        "device_id": payload.device_id,
    }
    if await db.reports.find_one(report_query):
        return {"ok": True, "already": True}

    await db.reports.insert_one({
        "id": str(uuid.uuid4()),
        **report_query,
        "reason": payload.reason or "",
        "created_at": iso(now_utc()),
        "resolved": False,
    })
    new_count = target.get("report_count", 0) + 1
    update = {"$inc": {"report_count": 1}}
    if new_count >= REPORT_HIDE_THRESHOLD:
        update["$set"] = {"hidden": True}
    await db[collection_name].update_one({"id": payload.target_id}, update)
    return {"ok": True}


def check_mod(x_mod_key: Optional[str]):
    if x_mod_key != MOD_KEY:
        raise HTTPException(401, "Unauthorized")


@api_router.get("/mod/reported")
async def mod_reported(x_mod_key: Optional[str] = Header(None)):
    check_mod(x_mod_key)
    posts = await db.posts.find({"report_count": {"$gt": 0}})
    music = await db.music_posts.find({"report_count": {"$gt": 0}})
    posts.sort(key=lambda post: post.get("report_count", 0), reverse=True)
    music.sort(key=lambda track: track.get("report_count", 0), reverse=True)
    return {"posts": posts[:200], "music": music[:200]}


@api_router.post("/mod/{target_type}/{target_id}/delete")
async def mod_delete(
    target_type: Literal["post", "music"],
    target_id: str,
    x_mod_key: Optional[str] = Header(None),
):
    check_mod(x_mod_key)
    collection_name = "posts" if target_type == "post" else "music_posts"
    result = await db[collection_name].delete_one({"id": target_id})
    await db.reports.update_many(
        {"target_type": target_type, "target_id": target_id},
        {"$set": {"resolved": True}},
    )
    return {"ok": True, "deleted": result.deleted_count}


@api_router.post("/mod/{target_type}/{target_id}/safe")
async def mod_safe(
    target_type: Literal["post", "music"],
    target_id: str,
    x_mod_key: Optional[str] = Header(None),
):
    check_mod(x_mod_key)
    collection_name = "posts" if target_type == "post" else "music_posts"
    await db[collection_name].update_one(
        {"id": target_id},
        {"$set": {"hidden": False, "report_count": 0}},
    )
    await db.reports.update_many(
        {"target_type": target_type, "target_id": target_id},
        {"$set": {"resolved": True}},
    )
    return {"ok": True}


# ============================================================
# Indexes & startup
# ============================================================
@app.on_event("startup")
async def startup():
    # In JSON mode, indexes are not needed (no-op)
    # But we'll call the create_index methods anyway (they're mocked)
    await db.posts.create_index("created_at")
    await db.posts.create_index("expires_at")
    await db.posts.create_index("topic")
    await db.posts.create_index([("device_id", 1), ("content_norm", 1), ("created_at", -1)])
    await db.music_posts.create_index("created_at")
    await db.music_posts.create_index("expires_at")
    await db.music_reactions.create_index([("music_id", 1), ("device_id", 1)], unique=True)
    await db.post_reactions.create_index([("post_id", 1), ("device_id", 1)], unique=True)
    await db.reports.create_index([("target_type", 1), ("target_id", 1), ("device_id", 1)], unique=True)
    # One-time cleanup: drop legacy music posts that don't have link_url
    await db.music_posts.delete_many({"link_url": {"$exists": False}})
    if BOTS_ENABLED:
        app.state.bot_task = asyncio.create_task(bot_loop(db))
        app.state.engagement_task = asyncio.create_task(engagement_loop(db))

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

@app.on_event("shutdown")
async def shutdown_db_client():
    tasks = [
        task for task in (
            getattr(app.state, "bot_task", None),
            getattr(app.state, "engagement_task", None),
        ) if task
    ]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)