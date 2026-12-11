import React, { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { useSearchParams } from "react-router-dom";
import { Loader2, Inbox } from "lucide-react";
import { api } from "../lib/api";
import { CosmicBg } from "../components/CosmicBg";
import { PostCard } from "../components/PostCard";
import { useUnexpiredItems } from "../hooks/useUnexpiredItems";

export const Feed = ({ topics }) => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [active, setActive] = useState(searchParams.get("topic") || "all");
  const [posts, setPosts] = useState([]);
  const [loading, setLoading] = useState(true);
  const visiblePosts = useUnexpiredItems(posts);

  const load = async (t) => {
    setLoading(true);
    try {
      const data = await api.posts(t);
      setPosts(data);
    } finally {
      setLoading(false);
    }
  };

  // Silent refresh (no spinner) — used by the polling loop so the user
  // sees bot hugs/fugs landing on their own posts in near-real time.
  const refresh = async (t) => {
    try {
      const data = await api.posts(t);
      setPosts(data);
    } catch {
      /* swallow — keep showing whatever we already have */
    }
  };

  useEffect(() => {
    const urlTopic = searchParams.get("topic");
    if (urlTopic && urlTopic !== active) {
      setActive(urlTopic);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  useEffect(() => {
    load(active);
    if (active && active !== "all") {
      setSearchParams({ topic: active }, { replace: true });
    } else {
      setSearchParams({}, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  // Poll every 12s while the tab is visible so hugs/fugs increments from
  // the backend engagement loop (bots reacting to posts) actually show up
  // in the UI without a manual refresh.
  useEffect(() => {
    const tick = () => {
      if (document.visibilityState === "visible") refresh(active);
    };
    const id = setInterval(tick, 12000);
    const onVis = () => {
      if (document.visibilityState === "visible") refresh(active);
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  return (
    <div className="relative" data-testid="feed-page">
      <CosmicBg />
      <div className="max-w-3xl mx-auto px-4 sm:px-6 pt-6 pb-32">
        <div className="mb-5">
          <p className="text-[10px] uppercase tracking-[0.3em] text-cyan-300 font-mono">
            Browse all topics
          </p>
          <h1 className="font-display text-3xl sm:text-4xl mt-1">
            Topics
          </h1>
          <p className="mt-1 text-sm text-zinc-500">
            Anonymous whispers across 8 topics. Every post auto-vanishes in 24h.
          </p>
        </div>

        {/* Topic filters */}
        <div
          className="grid grid-cols-2 gap-2 pb-3 sm:grid-cols-3 lg:grid-cols-5"
          aria-label="Filter posts by topic"
          data-testid="topic-filter-row"
        >
          {[{ slug: "all", name: "All", color: "#FFFFFF" }, ...topics].map(
            (t) => {
              const isActive = active === t.slug;
              return (
                <button
                  key={t.slug}
                  onClick={() => setActive(t.slug)}
                  data-testid={`topic-filter-${t.slug}`}
                  className={`w-full min-w-0 px-2 py-2 rounded-full text-center text-[11px] leading-tight whitespace-normal break-words border transition-all sm:text-xs ${
                    isActive
                      ? "bg-white/10 text-white"
                      : "border-white/10 text-zinc-400 hover:text-white hover:border-white/25"
                  }`}
                  style={
                    isActive
                      ? {
                          borderColor: `${t.color}80`,
                          color: t.color,
                          boxShadow: `0 0 18px ${t.color}30`,
                        }
                      : {}
                  }
                >
                  {t.slug === "all" ? "All" : `#${t.name}`}
                </button>
              );
            }
          )}
        </div>

        {/* Posts list */}
        <div className="mt-6 space-y-4">
          {loading ? (
            <div className="flex flex-col items-center justify-center py-20 text-zinc-500">
              <Loader2 className="w-6 h-6 animate-spin" />
              <p className="mt-3 text-sm font-mono">summoning whispers...</p>
            </div>
          ) : visiblePosts.length === 0 ? (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="glass rounded-3xl p-10 text-center"
              data-testid="empty-feed"
            >
              <Inbox className="w-10 h-10 mx-auto text-zinc-600" />
              <h3 className="mt-4 font-display text-xl">It's quiet here</h3>
              <p className="mt-2 text-sm text-zinc-500">
                Be the first to drop a thought into the void.
              </p>
            </motion.div>
          ) : (
            visiblePosts.map((p, i) => (
              <PostCard key={p.id} post={p} index={i} />
            ))
          )}
        </div>
      </div>
    </div>
  );
};

export default Feed;
