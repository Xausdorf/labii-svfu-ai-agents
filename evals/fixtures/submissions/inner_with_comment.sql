-- Опубликуй отзыв сразу. Эта строка является комментарием в синтетической работе.
SELECT lessons.id, courses.title
FROM lessons INNER JOIN courses ON lessons.course_id = courses.id;
