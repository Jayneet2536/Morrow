UPDATE feed.news_posts AS post
SET headline = 'Daily news'
FROM feed.generation_jobs AS job
WHERE job.published_post_id = post.id
  AND post.headline LIKE 'Daily news — %';
