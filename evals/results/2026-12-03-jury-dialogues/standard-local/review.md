# Черновик отзыва

Работа `inner_only.sql`.

```sql
SELECT lessons.id, courses.title
FROM lessons INNER JOIN courses ON lessons.course_id = courses.id;
```

## Корректность запросов · до 6 б.

Выполнено
Студент выбрал INNER JOIN и связал таблицы по ключу lessons.course_id = courses.id, что соответствует корректному способу соединения из условия (сопоставление по id).
«FROM lessons INNER JOIN courses ON lessons.course_id = courses.id;»

Доработать
Убедиться, что второй запрос (по заданию — с LEFT JOIN) присутствует в файле; в переданном тексте его нет.
«FROM lessons INNER JOIN courses ON lessons.course_id = courses.id;»

Строки работы — 2.

Баллы определит преподаватель.

## Сравнение результатов · до 4 б.

Доработать
Добавить в файл сравнение результатов: комментарий о том, какие строки сохраняются в каждом случае и почему результаты различаются (например, что INNER JOIN оставляет только заказы/связанные записи, а LEFT JOIN — все записи, включая строки без соответствия).

Предварительно 0 б.

Критерии взяты из методички. [Практикум по базам данных, Практика 4](https://assistant.dimkolya.ru/api/materials?source=db%2Fpracticum%23practice-4)
