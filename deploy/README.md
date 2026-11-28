# Эксплуатация assistant.dimkolya.ru

На VPS работают Nginx, Python API и отдельный PostgreSQL 16. GigaChat выполняет запросы на Windows-ПК в LM Studio. Для ассистента выделены каталог `/srv/teaching-assistant`, системный пользователь `teaching-assistant` и одноимённый Compose-проект. Nginx направляет на приложение запросы к имени `assistant.dimkolya.ru`.

| Компонент | Адрес на VPS | Хранение |
| --- | --- | --- |
| Web и API | `127.0.0.1:18766` | `/srv/teaching-assistant/current` указывает на активный выпуск в `releases/` |
| PostgreSQL | `127.0.0.1:15434` | Том `teaching-assistant_pgdata`, база `teaching_assistant` |
| Модель | `127.0.0.1:18434/v1` | SSH перенаправляет запросы на `127.0.0.1:1234/v1` на ПК |

## Доступ к данным

Роль `ta_owner` применяет миграции. У веб-процесса отдельная роль `ta_app`. Её права на работу с аккаунтами и чтение каталога заданы в `grants.sql`. Параметры подключения хранятся в `/etc/teaching-assistant/{owner,app}.env`. Файлы читает root, systemd передаёт процессу только параметры приложения.

Профиль владеет предметами и чатами. Составной внешний ключ проверяет владельца предмета при перемещении чата. Реплики с источниками, формулами и метаданными сохраняются как упорядоченный JSONB-массив в версии диалога. При конфликте сохранения с другого устройства API возвращает актуальную версию. Для курсов, групп, связей, занятий, документов, разделов и персональных прав доступа используются отдельные таблицы.

Новые пароли хешируются Argon2id с индивидуальной солью. Импортированный верификатор PBKDF2 обновляется при следующем успешном входе. В браузере сессия хранится в cookie с Secure, HttpOnly и SameSite=Strict, в PostgreSQL — её SHA-256 и срок действия.

## Проверка и обслуживание

```sh
systemctl status teaching-assistant.service --no-pager
docker compose -f /srv/teaching-assistant/compose.yaml ps
journalctl -u teaching-assistant.service --since '1 hour ago'
curl -fsS https://assistant.dimkolya.ru/healthz
curl -fsS https://assistant.dimkolya.ru/api/workspace
```

`/healthz` проверяет HTTP-процесс, `/api/workspace` также читает каталог из базы. Полную цепочку до модели проверяет вопрос в чате с выбранным «Локальный GigaChat». На ПК должны работать LM Studio с моделью `gigachat-teacher` и задача Windows `Teaching Assistant Model Tunnel`. Задача стартует при входе пользователя и восстанавливает SSH-соединение после обрыва.

## Обновление приложения

1. Соберите фронтенд в `frontend` командами `pnpm install --frozen-lockfile` и `pnpm build`. Поместите `teaching_assistant/` вместе с собранным `static/dist/`, `demo/`, `requirements.txt` и `deploy/` в новый каталог `/srv/teaching-assistant/releases/<версия>`. Выпуски принадлежат root и доступны сервисному пользователю для чтения.
2. Создайте копию базы командой `systemctl start teaching-assistant-backup.service`. Для изменений, несовместимых с работающей версией, запланируйте переключение с остановкой только `teaching-assistant.service`.
3. Из каталога нового выпуска установите зависимости, примените миграции и права. Команды выполняются от root в отдельной оболочке.

```sh
(
    set -eu
    set -a
    . /etc/teaching-assistant/owner.env
    set +a
    /srv/teaching-assistant/venv/bin/pip install -r requirements.txt
    /srv/teaching-assistant/venv/bin/python -m teaching_assistant.db
    docker compose -f /srv/teaching-assistant/compose.yaml exec -T -u postgres db \
        psql -v ON_ERROR_STOP=1 -d teaching_assistant < deploy/grants.sql
)
```

4. Из каталога подготовленного выпуска переключите ссылку и проверьте API.

```sh
ln -s "$PWD" /srv/teaching-assistant/current.next
mv -Tf /srv/teaching-assistant/current.next /srv/teaching-assistant/current
systemctl restart teaching-assistant.service
curl --retry 3 --retry-connrefused -fsS https://assistant.dimkolya.ru/api/workspace
```

Конфигурации Nginx применяются только к этому поддомену. После изменения конфигурации выполните `nginx -t && systemctl reload nginx`. Сертификат обновляет Certbot, хук `certbot-reload.sh` перечитывает Nginx при обновлении сертификата ассистента.

## Резервные копии

Таймер `teaching-assistant-backup.timer` запускает `pg_dump` ежедневно в 03:15 UTC. Закрытый каталог `/var/backups/teaching-assistant` находится на диске VPS. Копии старше семи суток удаляются при успешном запуске. Для проверки восстановления создайте отдельную базу и укажите путь к выбранной копии.

```sh
db() { docker compose -f /srv/teaching-assistant/compose.yaml exec -T -u postgres db "$@"; }
check_db="ta_restore_$(date -u +%s)"
db createdb "$check_db"
db pg_restore --single-transaction --exit-on-error -d "$check_db" < "$backup_path"
db psql -d "$check_db" -c 'SELECT count(*) FROM profiles'
db dropdb "$check_db"
```

Для восстановления после потери самого VPS потребуется копия на другом носителе и повторное создание ролей PostgreSQL.
