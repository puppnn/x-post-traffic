"""Explicit sample definitions and descriptive statistics; no missing-value imputation."""
from __future__ import annotations

import datetime as dt
import statistics


def is_original(post: dict) -> bool:
    return not any(post.get(key) for key in ("is_reply", "is_quote", "is_repost"))


def analyze(posts: list[dict], requested_count: int, coverage_complete: bool = True) -> dict:
    verified = [p for p in posts if p.get("source") == "x_original" and
                p.get("classification_verified") and is_original(p)]
    views = [p["views"] for p in posts if isinstance(p.get("views"), int) and p["views"] >= 0]
    complete = (coverage_complete and len(posts) == requested_count and
                len(verified) == requested_count and len(views) == requested_count)
    total = sum(views) if views else None
    rates, ages, timestamps = [], [], []
    for post in posts:
        # Advanced figures use verified original posts as well.
        if post not in verified:
            continue
        if isinstance(post.get("views"), int) and post["views"] > 0 and all(
                isinstance(post.get(key), int) and post[key] >= 0 for key in ("likes", "reposts", "replies")):
            rates.append(sum(post[key] for key in ("likes", "reposts", "replies")) / post["views"])
        try:
            published = dt.datetime.fromisoformat(post["published_at"])
            fetched = dt.datetime.fromisoformat(post["fetched_at"])
            ages.append(max(0, (fetched - published).total_seconds() / 3600))
            timestamps.append(published)
        except (KeyError, ValueError, TypeError):
            pass
    verified_views = [p["views"] for p in verified if isinstance(p.get("views"), int)]
    result = {
        "sample_count": len(posts), "requested_count": requested_count,
        "verified_count": len(verified), "known_views_count": len(views), "complete": complete,
        "average_views": total / requested_count if complete else None,
        "views_total": total,
        "views_median": statistics.median(verified_views) if verified_views else None,
        "views_max": max(verified_views) if verified_views else None,
        "new_posts_count": sum(age < 24 for age in ages),
        "coverage_days": (max(timestamps) - min(timestamps)).total_seconds() / 86400 if timestamps else None,
        "engagement_rate_median": statistics.median(rates) if rates else None,
        "engagement_rate_count": len(rates),
        "verified_views_count": len(verified_views),
    }
    for key in ("likes", "reposts", "replies", "quotes", "bookmarks"):
        values = [p[key] for p in verified if isinstance(p.get(key), int) and p[key] >= 0]
        result[key + "_total"] = sum(values) if values else None
        result[key + "_known_count"] = len(values)
    return result
