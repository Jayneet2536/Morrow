from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse

from .access import Identity, comment_user, current_user, visible_owner
from .comment_events import comment_events, notify_comments
from .db import request_database
from .pagination import Cursor, next_cursor, parse_cursor
from .schemas import Comment, CommentCreate, CommentPage

router = APIRouter(prefix="/api/v1/news/{post_id}/comments", tags=["comments"])
Author = Annotated[Identity, Depends(comment_user)]
Database = Annotated[psycopg.Connection, Depends(request_database, scope="function")]
Viewer = Annotated[UUID, Depends(current_user)]
PAGE_SIZE = 20


@router.get("/events", include_in_schema=False)
def live_comments(post_id: UUID, viewer_id: Viewer, db: Database) -> StreamingResponse:
    owner_id = visible_owner(db, post_id, viewer_id)
    return StreamingResponse(comment_events(post_id, viewer_id, owner_id), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "private, no-store"})


def comment_page(db, post_id: UUID, parent_id: UUID | None, cursor: str | None) -> CommentPage:
    before, before_id = parse_cursor(cursor)
    parent_filter = "c.parent_id IS NULL" if parent_id is None else "c.parent_id = %(parent)s"
    rows = db.execute(f"""
        SELECT c.id, c.parent_id,
            CASE WHEN c.deleted_at IS NULL THEN c.author_id END AS author_id,
            c.author_name, c.body, c.created_at, c.deleted_at IS NOT NULL AS deleted,
            EXISTS (SELECT 1 FROM feed.comments AS child
                    WHERE child.post_id = c.post_id AND child.parent_id = c.id) AS has_replies
        FROM feed.comments AS c
        WHERE c.post_id = %(post)s AND {parent_filter}
            AND (%(before)s::timestamptz IS NULL OR (c.created_at, c.id) < (%(before)s, %(id)s))
        ORDER BY c.created_at DESC, c.id DESC
        LIMIT %(limit)s
        """, {"post": post_id, "parent": parent_id, "before": before, "id": before_id, "limit": PAGE_SIZE + 1}).fetchall()
    return CommentPage(items=[Comment(**row) for row in rows[:PAGE_SIZE]],
                       next_cursor=next_cursor(rows, PAGE_SIZE, "created_at"))


@router.get("/{comment_id}/replies")
def replies(post_id: UUID, comment_id: UUID, viewer_id: Viewer, db: Database, cursor: Cursor = None) -> CommentPage:
    visible_owner(db, post_id, viewer_id)
    if not db.execute("SELECT 1 FROM feed.comments WHERE post_id = %s AND id = %s", (post_id, comment_id)).fetchone():
        raise HTTPException(404, "Comment not found")
    return comment_page(db, post_id, comment_id, cursor)


@router.post("", status_code=201)
def create_comment(post_id: UUID, comment: CommentCreate, viewer: Author, db: Database,
                   background: BackgroundTasks) -> Comment:
    owner_id = visible_owner(db, post_id, viewer.user_id)
    if comment.parent_id is not None:
        parent = db.execute("""
            SELECT 1 FROM feed.comments WHERE post_id = %s AND id = %s AND deleted_at IS NULL FOR SHARE
            """, (post_id, comment.parent_id)).fetchone()
        if parent is None:
            raise HTTPException(404, "Comment not found")
    row = db.execute("""
        INSERT INTO feed.comments (post_id, parent_id, author_id, author_name, body)
        SELECT id, %s, %s, %s, %s FROM feed.news_posts WHERE id = %s AND owner_id = %s
        RETURNING id, parent_id, author_id, author_name, body, created_at, false AS deleted, false AS has_replies
        """, (comment.parent_id, viewer.user_id, viewer.display_name or viewer.username,
              comment.body, post_id, owner_id)).fetchone()
    if row is None:
        raise HTTPException(404, "News post not found")
    background.add_task(notify_comments, post_id)
    return Comment(**row)


@router.delete("/{comment_id}", status_code=204)
def delete_comment(post_id: UUID, comment_id: UUID, viewer: Author, db: Database,
                   background: BackgroundTasks) -> None:
    visible_owner(db, post_id, viewer.user_id)
    owned = db.execute("""
        SELECT 1 FROM feed.comments
        WHERE id = %s AND post_id = %s AND author_id = %s AND deleted_at IS NULL FOR UPDATE
        """, (comment_id, post_id, viewer.user_id)).fetchone()
    if owned is None:
        raise HTTPException(404, "Comment not found")
    has_replies = db.execute("SELECT 1 FROM feed.comments WHERE post_id = %s AND parent_id = %s LIMIT 1",
                             (post_id, comment_id)).fetchone()
    if has_replies:
        db.execute("""
            UPDATE feed.comments SET deleted_at = now(), body = 'Comment removed.', author_name = 'Deleted comment'
            WHERE id = %s
            """, (comment_id,))
    else:
        db.execute("DELETE FROM feed.comments WHERE id = %s", (comment_id,))
    background.add_task(notify_comments, post_id)
