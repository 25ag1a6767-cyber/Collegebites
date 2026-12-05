"""
Customer feedback sentiment analysis, privacy-safe serialization, and
Admin Service Quality & Feedback Intelligence dashboard.
Strictly backed by real Review rows — zero fabricated ratings or comments.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time_utils import get_college_tz
from app.models.engagement import Review
from app.models.menu import FoodItem

VALID_FEEDBACK_CATEGORIES = {"food_quality", "service", "hygiene", "queue", "general"}

_POSITIVE_WORDS = {
    "good", "great", "tasty", "delicious", "fresh", "hot", "fast", "quick", "clean",
    "amazing", "awesome", "excellent", "love", "loved", "best", "nice", "friendly",
    "hygienic", "crisp", "crispy", "yummy", "perfect", "helpful", "prompt", "worth",
}
_NEGATIVE_WORDS = {
    "bad", "cold", "stale", "slow", "delay", "delayed", "late", "dirty", "unhygienic",
    "rude", "worst", "horrible", "salty", "oily", "burnt", "undercooked", "raw",
    "missing", "wrong", "overcooked", "tasteless", "bland", "waited", "waiting", "poor",
    "spoiled", "hair", "smell", "expensive", "small", "watery",
}

_COMPLAINT_THEMES: dict[str, tuple[str, ...]] = {
    "Long wait / slow preparation": ("slow", "delay", "delayed", "late", "wait", "waiting", "queue", "long"),
    "Food temperature (cold/lukewarm)": ("cold", "lukewarm", "cool", "reheated"),
    "Taste / seasoning / freshness": ("stale", "bland", "tasteless", "salty", "spicy", "oily", "burnt", "raw", "undercooked", "overcooked", "spoiled"),
    "Hygiene / cleanliness": ("dirty", "unhygienic", "clean", "hair", "smell", "hygiene"),
    "Order accuracy / missing items": ("missing", "wrong", "incorrect", "forgot"),
    "Staff service / counter handling": ("rude", "staff", "service", "behavior", "attitude"),
}


def analyze_feedback_sentiment(rating: int, comment: Optional[str]) -> tuple[str, float]:
    """Deterministic, explainable sentiment analysis combining verified rating and comment lexicon."""
    rating_norm = (max(1, min(5, int(rating))) - 3.0) / 2.0  # -1.0 .. +1.0
    text_score = 0.0
    if comment and comment.strip():
        tokens = re.findall(r"[a-z]+", comment.lower())
        pos = sum(1 for t in tokens if t in _POSITIVE_WORDS)
        neg = sum(1 for t in tokens if t in _NEGATIVE_WORDS)
        if pos + neg > 0:
            text_score = (pos - neg) / float(pos + neg)
        score = round(0.65 * rating_norm + 0.35 * text_score, 3)
    else:
        score = round(rating_norm, 3)

    if score >= 0.2:
        label = "positive"
    elif score <= -0.2:
        label = "negative"
    else:
        label = "neutral"
    return label, score


def serialize_public_review(rev: Review, food_name: Optional[str] = None) -> dict[str, Any]:
    """Privacy-safe public review projection (never exposes raw user_id or order_id)."""
    return {
        "id": str(rev.id),
        "food_item_id": str(rev.food_item_id) if rev.food_item_id else None,
        "food_item_name": food_name,
        "canteen_id": str(rev.canteen_id),
        "rating": int(rev.rating),
        "category": rev.category or "food_quality",
        "comment": rev.comment,
        "sentiment": rev.sentiment or analyze_feedback_sentiment(rev.rating, rev.comment)[0],
        "sentiment_score": rev.sentiment_score,
        "reviewer_label": "Anonymous" if rev.is_anonymous else "Verified Campus Customer",
        "is_visible": bool(rev.is_visible),
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
    }


def build_admin_feedback_dashboard(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    days: int = 30,
    include_hidden: bool = True,
) -> dict[str, Any]:
    """Real DB-backed service quality, sentiment, complaints & praised-item intelligence for Admins."""
    eff_days = max(1, min(days, 365))
    since_utc = datetime.now(timezone.utc) - timedelta(days=eff_days)
    tz = get_college_tz()

    stmt = select(Review).where(Review.created_at >= since_utc).order_by(Review.created_at.desc())
    if canteen_id:
        stmt = stmt.where(Review.canteen_id == canteen_id)
    if not include_hidden:
        stmt = stmt.where(Review.is_visible.is_(True))
    reviews = list(db.scalars(stmt.limit(1000)).all())

    food_ids = list({r.food_item_id for r in reviews if r.food_item_id})
    food_names = (
        {
            fid: fname
            for fid, fname in db.execute(select(FoodItem.id, FoodItem.name).where(FoodItem.id.in_(food_ids))).all()
        }
        if food_ids
        else {}
    )

    if not reviews:
        return {
            "lookback_days": eff_days,
            "has_data": False,
            "total_reviews": 0,
            "visible_reviews": 0,
            "average_rating": None,
            "rating_distribution": {str(i): 0 for i in range(1, 6)},
            "sentiment_breakdown": {"positive": 0, "neutral": 0, "negative": 0},
            "category_breakdown": {},
            "daily_trends": [],
            "common_complaints": [],
            "frequently_praised_items": [],
            "recent_reviews": [],
        }

    rating_dist = {str(i): 0 for i in range(1, 6)}
    sent_dist = {"positive": 0, "neutral": 0, "negative": 0}
    cat_dist: Counter[str] = Counter()
    daily_agg: dict[str, dict[str, Any]] = {}
    complaint_counts: Counter[str] = Counter()
    item_stats: dict[UUID, dict[str, Any]] = {}

    visible_ratings: list[int] = []
    for r in reviews:
        s_label = r.sentiment or analyze_feedback_sentiment(r.rating, r.comment)[0]
        if r.is_visible:
            visible_ratings.append(int(r.rating))
            rating_dist[str(max(1, min(5, int(r.rating))))] += 1
            sent_dist[s_label] = sent_dist.get(s_label, 0) + 1
            cat_dist[r.category or "food_quality"] += 1

            dt_u = r.created_at.replace(tzinfo=timezone.utc) if r.created_at.tzinfo is None else r.created_at
            d_key = dt_u.astimezone(tz).date().isoformat()
            d_ent = daily_agg.setdefault(d_key, {"date": d_key, "count": 0, "rating_sum": 0, "negative": 0, "positive": 0})
            d_ent["count"] += 1
            d_ent["rating_sum"] += int(r.rating)
            if s_label == "negative":
                d_ent["negative"] += 1
            elif s_label == "positive":
                d_ent["positive"] += 1

            if r.rating <= 2 or s_label == "negative":
                c_low = (r.comment or "").lower()
                matched_any = False
                for theme, keywords in _COMPLAINT_THEMES.items():
                    if any(kw in c_low for kw in keywords):
                        complaint_counts[theme] += 1
                        matched_any = True
                if not matched_any and r.category and r.category != "food_quality":
                    complaint_counts[f"General {r.category.replace('_', ' ')} concern"] += 1

            if r.food_item_id:
                it = item_stats.setdefault(
                    r.food_item_id,
                    {
                        "food_item_id": str(r.food_item_id),
                        "item_name": food_names.get(r.food_item_id, "Menu Item"),
                        "review_count": 0,
                        "rating_sum": 0,
                        "positive_count": 0,
                    },
                )
                it["review_count"] += 1
                it["rating_sum"] += int(r.rating)
                if s_label == "positive":
                    it["positive_count"] += 1

    avg_rating = round(sum(visible_ratings) / len(visible_ratings), 2) if visible_ratings else None
    daily_trends = [
        {
            "date": d["date"],
            "review_count": d["count"],
            "average_rating": round(d["rating_sum"] / d["count"], 2) if d["count"] else None,
            "positive_count": d["positive"],
            "negative_count": d["negative"],
        }
        for d in sorted(daily_agg.values(), key=lambda x: x["date"])
    ]
    praised = [
        {
            "food_item_id": v["food_item_id"],
            "item_name": v["item_name"],
            "review_count": v["review_count"],
            "average_rating": round(v["rating_sum"] / v["review_count"], 2),
            "positive_count": v["positive_count"],
        }
        for v in item_stats.values()
        if v["rating_sum"] / v["review_count"] >= 4.0
    ]
    praised.sort(key=lambda x: (-x["positive_count"], -x["average_rating"], -x["review_count"]))

    common_complaints = [
        {"theme": theme, "mentions": count}
        for theme, count in complaint_counts.most_common(8)
    ]

    return {
        "lookback_days": eff_days,
        "has_data": True,
        "total_reviews": len(reviews),
        "visible_reviews": len(visible_ratings),
        "average_rating": avg_rating,
        "rating_distribution": rating_dist,
        "sentiment_breakdown": sent_dist,
        "category_breakdown": dict(cat_dist),
        "daily_trends": daily_trends,
        "common_complaints": common_complaints,
        "frequently_praised_items": praised[:8],
        "recent_reviews": [
            serialize_public_review(r, food_names.get(r.food_item_id) if r.food_item_id else None)
            for r in reviews[:50]
        ],
    }

