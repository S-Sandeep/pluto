import asyncio
from datetime import datetime, timezone

try:
    import backend.bot_service as bot_service
    from backend.bot_service import (
        TOPIC_FACTS,
        _bump_collection,
        run_once,
    )
except ImportError:
    import bot_service
    from bot_service import (
        TOPIC_FACTS,
        _bump_collection,
        run_once,
    )


class MemoryCollection:
    def __init__(self):
        self.items = []

    async def find_one(self, query):
        return next(
            (item for item in self.items if all(item.get(k) == v for k, v in query.items())),
            None,
        )

    async def insert_one(self, document):
        self.items.append(document.copy())


class MemoryDatabase:
    def __init__(self):
        self.posts = MemoryCollection()
        self.bot_posted = MemoryCollection()


def test_bot_posts_are_labeled_and_scoped_to_the_requested_topic():
    database = MemoryDatabase()
    result = asyncio.run(run_once(database, "mental-health"))

    assert result["posted"] == ["mental-health"]
    assert len(database.posts.items) == 1
    post = database.posts.items[0]
    assert post["topic"] == "mental-health"
    assert post["is_bot"] is True
    assert post["bot_name"] is None
    assert post["sudo_name"] is None
    assert post["reactions"] is True
    assert 0 <= post["hugs"] <= 20
    assert 0 <= post["fugs"] <= 3
    assert post["source"] == "pluto-topic-fact"
    assert post["source_url"].startswith("https://")
    assert post["content"].endswith(".")


def test_bot_has_sourced_facts_for_every_app_topic():
    assert set(TOPIC_FACTS) == {
        "crypto",
        "sports",
        "memes",
        "mental-health",
        "rant",
        "stories",
        "confession",
        "music",
    }
    assert all(facts for facts in TOPIC_FACTS.values())
    assert all(
        fact["source_label"] and fact["source_url"].startswith("https://")
        for facts in TOPIC_FACTS.values()
        for fact in facts
    )


def test_sports_run_posts_recent_attributed_headline(monkeypatch):
    database = MemoryDatabase()
    article = {
        "title": "A current sports headline",
        "url": "https://news.example/sports",
        "source_label": "BBC Sport",
    }
    monkeypatch.setattr(
        bot_service, "_fetch_latest_news_sync", lambda topic: [article]
    )

    result = asyncio.run(bot_service.run_once(database, "sports"))

    assert result["posted"] == ["sports"]
    post = database.posts.items[0]
    assert post["content"] == article["title"]
    assert post["source_label"] == "BBC Sport"
    assert post["source_url"] == article["url"]
    assert post["is_bot"] is True
    assert post["sudo_name"] is None


def test_music_run_posts_latest_news_and_attempts_chart_track(monkeypatch):
    database = MemoryDatabase()
    article = {
        "title": "A current music headline",
        "url": "https://news.example/music",
        "source_label": "NPR Music",
    }
    music_posts = []

    async def post_music(_database):
        music_posts.append(True)
        return True

    monkeypatch.setattr(
        bot_service, "_fetch_latest_news_sync", lambda topic: [article]
    )
    monkeypatch.setattr(bot_service, "_post_music", post_music)

    result = asyncio.run(bot_service.run_once(database, "music"))

    assert result["posted"] == ["music"]
    assert result["music"] is True
    assert music_posts == [True]
    assert database.posts.items[0]["source_url"] == article["url"]


def test_unavailable_billboard_chart_does_not_use_stale_tracks(monkeypatch):
    monkeypatch.setattr(bot_service, "_fetch_billboard_sync", lambda limit: [])

    tracks = asyncio.run(bot_service.fetch_billboard_hot100(limit=5))

    assert tracks == []


class EngagementCollection:
    name = "posts"

    def __init__(self):
        created_at = datetime.now(timezone.utc).isoformat()
        self.items = [
            {"id": "human", "is_bot": False, "created_at": created_at},
            {"id": "bot", "is_bot": True, "created_at": created_at},
        ]

    def aggregate(self, pipeline):
        assert pipeline[0]["$match"]["is_bot"] is True

        async def matching_bot_posts():
            for item in self.items:
                if item["is_bot"]:
                    yield item

        return matching_bot_posts()

    async def update_one(self, query, update):
        item = next(item for item in self.items if item["id"] == query["id"])
        for field, amount in update["$inc"].items():
            item[field] = item.get(field, 0) + amount


def test_automated_reactions_never_change_human_post_counts():
    collection = EngagementCollection()
    asyncio.run(_bump_collection(None, collection))

    human_post = next(item for item in collection.items if item["id"] == "human")
    bot_post = next(item for item in collection.items if item["id"] == "bot")
    assert "hugs" not in human_post
    assert "fugs" not in human_post
    assert 1 <= bot_post.get("hugs", 0) + bot_post.get("fugs", 0) <= 3


class JsonEngagementCollection:
    name = "posts"

    def __init__(self):
        created_at = datetime.now(timezone.utc).isoformat()
        self.items = [
            {"id": "human", "is_bot": False, "created_at": created_at, "hugs": 4, "fugs": 2},
            {"id": "bot", "is_bot": True, "created_at": created_at, "hugs": 4, "fugs": 2},
        ]

    async def find(self, query=None):
        query = query or {}
        return [
            item.copy()
            for item in self.items
            if all(item.get(key) == value for key, value in query.items())
        ]

    async def update_one(self, query, update):
        item = next(item for item in self.items if item["id"] == query["id"])
        for field, amount in update["$inc"].items():
            item[field] += amount


def test_json_engagement_increments_bot_counts_only():
    collection = JsonEngagementCollection()
    asyncio.run(_bump_collection(None, collection))

    human_post = next(item for item in collection.items if item["id"] == "human")
    bot_post = next(item for item in collection.items if item["id"] == "bot")
    assert (human_post["hugs"], human_post["fugs"]) == (4, 2)
    assert 1 <= bot_post["hugs"] + bot_post["fugs"] - 6 <= 3
