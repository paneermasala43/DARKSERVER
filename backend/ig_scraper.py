import instaloader, os

def fetch_reels(username, limit=50):
    L = instaloader.Instaloader(
        download_pictures=False, download_videos=False,
        download_video_thumbnails=False, save_metadata=False,
        quiet=True, max_connection_attempts=1,
    )
    out = []
    try:
        profile = instaloader.Profile.from_username(L.context, username)
    except Exception as e:
        raise RuntimeError(f"Profile not found / blocked: {e}")
    try:
        for post in profile.get_posts():
            if not post.is_video: continue
            out.append({
                "shortcode": post.shortcode,
                "url": f"https://www.instagram.com/reel/{post.shortcode}/",
                "date": post.date_utc.isoformat(),
                "caption": (post.caption or "")[:120],
                "thumbnail": post.url,
                "video_url": post.video_url,
                "likes": post.likes,
                "views": post.video_view_count or 0,
            })
            if len(out) >= limit: break
    except Exception as e:
        raise RuntimeError(f"Reels fetch failed: {e}")
    return out
