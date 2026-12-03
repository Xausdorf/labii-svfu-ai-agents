# Черновик отзыва

Работа `inner_only.sql`.

```sql
SELECT lessons.id, courses.title
FROM lessons INNER JOIN courses ON lessons.course_id = courses.id;
```

## Корректность запросов · до 6 б.

Для строк с совпадающими ключами верно выбран INNER JOIN. Условие соединения — lessons.course_id = courses.id. Второй запрос с LEFT JOIN отсутствует. Добавьте его для тех же таблиц и проверьте строки без пары.

Строки работы — 2.

Баллы определит преподаватель.

## Сравнение результатов · до 4 б.

Сравнение результатов пропущено. Опишите, какие строки остались после каждого JOIN и почему результаты различаются.

Предварительно 0 б.

Критерии взяты из методички. [Практикум по базам данных, Практика 4](https://assistant.dimkolya.ru/api/materials?source=db%2Fpracticum%23practice-4)
