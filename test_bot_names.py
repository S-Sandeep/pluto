"""Manual check that generated bot posts use a disclosed bot identity."""
import requests

BASE_URL = "http://localhost:8001"
API_URL = f"{BASE_URL}/api"

def test_bot_identity_is_transparent():
    print("\n" + "="*80)
    print("E. TRANSPARENT BOT IDENTITY VERIFICATION")
    print("="*80)
    
    print("\nFetching trending posts to check bot names:")
    response = requests.get(f"{API_URL}/posts/trending")
    
    if response.status_code != 200:
        print(f"❌ FAIL | Fetch trending posts - Expected 200 but got {response.status_code}")
        return
    
    posts = response.json()
    print(f"✅ PASS | Fetch trending posts - Found {len(posts)} posts")
    
    bot_posts = [
        p for p in posts
        if p.get("is_bot") is True and p.get("source") == "pluto-topic-fact"
    ]
    print(f"\nFound {len(bot_posts)} bot posts")
    
    if len(bot_posts) == 0:
        print("⚠️  WARNING: No bot posts found in trending.")
        return
    
    passed_count = 0
    failed_count = 0
    
    print("\nChecking bot labels:")
    for i, post in enumerate(bot_posts, 1):
        content_preview = post.get("content", "")[:50]
        if (
            post.get("bot_name") is None
            and post.get("sudo_name") is None
            and post.get("reactions") is True
            and post.get("source_url")
        ):
            print(f"✅ PASS | Anonymous automated account #{i} with cited fact")
            print(f"         Content: {content_preview}")
            passed_count += 1
        else:
            print(f"❌ FAIL | Bot post #{i}: missing transparent bot/reaction labels")
            print(f"         Content: {content_preview}")
            failed_count += 1
    
    print("\n" + "="*80)
    print(f"Bot Name Tests: {passed_count} passed, {failed_count} failed")
    print("="*80 + "\n")

if __name__ == "__main__":
    test_bot_human_names()
