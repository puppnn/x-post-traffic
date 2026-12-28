"""Explicit sample definitions and descriptive statistics; no missing-value imputation."""
from __future__ import annotations

import datetime as dt
import statistics


def is_original(post: dict) -> bool:
    return not any(post.get(key) for key in ("is_reply", "is_quote", "is_repost"))


def valid_count(value) -> bool:
    return type(value) is int and value >= 0


def is_native_verified(post: dict) -> bool:
    source = post.get("source")
    verified_source = source == "x_original" or (
        post.get("native_profile_complete") is True and (source, post.get("verification_method")) in (
            ("x_profile", "x_profile_native"),
            ("x_browser_profile", "browser_profile_native"),
            ("x_browser_detail", "browser_detail_native"),
        )
    )
    return verified_source and post.get("classification_verified") is True and is_original(post)


def analyze_average(posts: list[dict], requested_count: int, coverage_complete=True) -> dict:
    if type(requested_count) is not int or requested_count < 1:
        raise ValueError("requested_count must be a positive integer")
    verified = sum(is_native_verified(post) for post in posts)
    views = [post["views"] for post in posts if valid_count(post.get("views"))]
    complete = bool(coverage_complete and len(posts) == requested_count and verified == requested_count and
                    len(views) == requested_count)
    total = sum(views) if views else None
    return {"sample_count": len(posts), "requested_count": requested_count, "verified_count": verified,
            "known_views_count": len(views), "complete": complete,
            "average_views": total / requested_count if complete else None, "views_total": total}


def analyze(posts: list[dict], requested_count: int, coverage_complete: bool = True) -> dict:
    if type(requested_count) is not int or requested_count < 1:
        raise ValueError("requested_count must be a positive integer")
    verified = [p for p in posts if is_native_verified(p)]
    views = [p["views"] for p in posts if valid_count(p.get("views"))]
    complete = (coverage_complete and len(posts) == requested_count and
                len(verified) == requested_count and len(views) == requested_count)
    total = sum(views) if views else None
    rates, ages, timestamps = [], [], []
    for post in posts:
        # Descriptive panels use the displayed candidates' known values. Source filtering
        # is explicit in the UI; the formal average above still requires all N verified.
        if valid_count(post.get("views")) and post["views"] > 0 and all(
                valid_count(post.get(key)) for key in ("likes", "reposts", "replies")):
            rates.append(sum(post[key] for key in ("likes", "reposts", "replies")) / post["views"])
        try:
            published = dt.datetime.fromisoformat(post["published_at"])
            fetched = dt.datetime.fromisoformat(post["fetched_at"])
            ages.append(max(0, (fetched - published).total_seconds() / 3600))
            timestamps.append(published)
        except (KeyError, ValueError, TypeError):
            pass
    verified_views = [p["views"] for p in verified if valid_count(p.get("views"))]
    result = {
        "sample_count": len(posts), "requested_count": requested_count,
        "verified_count": len(verified), "known_views_count": len(views), "complete": complete,
        "average_views": total / requested_count if complete else None,
        "views_total": total,
        "views_median": statistics.median(views) if views else None,
        "views_max": max(views) if views else None,
        "new_posts_count": sum(age < 24 for age in ages),
        "coverage_days": (max(timestamps) - min(timestamps)).total_seconds() / 86400 if timestamps else None,
        "engagement_rate_median": statistics.median(rates) if rates else None,
        "engagement_rate_count": len(rates),
        "verified_views_count": len(verified_views),
        "descriptive_source": "known_candidate_values",
    }
    for key in ("likes", "reposts", "replies", "quotes", "bookmarks"):
        values = [p[key] for p in posts if valid_count(p.get(key))]
        result[key + "_total"] = sum(values) if values else None
        result[key + "_known_count"] = len(values)
    return result
