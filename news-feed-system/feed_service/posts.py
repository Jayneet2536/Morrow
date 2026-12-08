from pydantic import HttpUrl, ValidationError

from .schemas import ArticleContent, DEFAULT_IMAGE_URL, PostSummary


PAGE_FIELDS = """
    p.id, p.headline, p.image_url, p.image_attribution,
    p.owner_id, p.owner_name, p.published_at
"""


def summary(row) -> PostSummary:
    try:
        image = HttpUrl(row["image_url"]) if row["image_url"] else DEFAULT_IMAGE_URL
    except ValidationError:
        image = DEFAULT_IMAGE_URL
    return PostSummary(**{
        **row, "image_url": image,
        "image_attribution": row["image_attribution"] if image != DEFAULT_IMAGE_URL else None,
    })


def article(db, post_id) -> ArticleContent | None:
    row = db.execute(
        f"SELECT {PAGE_FIELDS}, p.body_markdown FROM feed.news_posts AS p WHERE p.id = %s", (post_id,),
    ).fetchone()
    if row is None:
        return None
    sources = db.execute("""
        SELECT title, url, source_type, published_at, publisher
        FROM feed.news_sources WHERE post_id = %s ORDER BY position
        """, (post_id,)).fetchall()
    return ArticleContent(**summary(row).model_dump(), body_markdown=row["body_markdown"], sources=sources)


def recent_deliveries(db, recipients, limit):
    return db.execute(f"""
        SELECT recipient.id AS recipient_id, {PAGE_FIELDS}
        FROM unnest(%s::uuid[]) AS recipient(id)
        CROSS JOIN LATERAL (
            SELECT post_id, published_at
            FROM feed.feed_deliveries
            WHERE recipient_id = recipient.id
            ORDER BY published_at DESC, post_id DESC LIMIT %s
        ) AS d JOIN feed.news_posts AS p ON p.id = d.post_id
        ORDER BY recipient.id, d.published_at DESC, d.post_id DESC
        """, (list(recipients), limit)).fetchall()
