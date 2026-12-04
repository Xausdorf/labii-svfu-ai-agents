# Локальный запуск

Понадобятся Python 3.11+, PostgreSQL 16+ с ICU, Node.js 24 и pnpm 11. Пример команд для PowerShell начинается в корне репозитория. Добавьте утилиты PostgreSQL из каталога `bin` в PATH.

## Подготовка приложения

По умолчанию доступен вход в существующие аккаунты. Если для разработки нужна самостоятельная регистрация, задайте `$env:TA_REGISTRATION_OPEN = '1'` в локальном терминале перед запуском веб-приложения.

Создайте окружение Python и установите зависимости.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### Отдельная PostgreSQL

Для первого запуска используйте пустой каталог данных и свободный порт 15432 на этом компьютере. `initdb` запросит пароль новой роли `postgres`.

```powershell
$pgRoot = Join-Path $env:LOCALAPPDATA 'teaching-assistant\postgres'
New-Item -ItemType Directory -Force $pgRoot | Out-Null
initdb -D "$pgRoot\pgdata" -U postgres -A scram-sha-256 -W --encoding=UTF8 --locale=C
pg_ctl -D "$pgRoot\pgdata" -l "$pgRoot\postgres.log" -o "-h 127.0.0.1 -p 15432" -w start
```

После успешного запуска создайте по одной роли-владельцу для базы приложения и базы тестов. Введите пароль новой роли в `createuser` и пароль локального администратора при подключении.

```powershell
createuser -h 127.0.0.1 -p 15432 -U postgres --pwprompt teaching_assistant
createdb -h 127.0.0.1 -p 15432 -U postgres -O teaching_assistant teaching_assistant
createuser -h 127.0.0.1 -p 15432 -U postgres --pwprompt teaching_assistant_test
createdb -h 127.0.0.1 -p 15432 -U postgres -O teaching_assistant_test teaching_assistant_test
```

Создайте файл `pgpass.conf` в `$pgRoot`. Замените поля в угловых скобках паролями двух ролей. В значении пароля символы `:` и `\` экранируются обратной косой чертой. Файл читает libpq.

```text
127.0.0.1:15432:teaching_assistant:teaching_assistant:<пароль роли приложения>
127.0.0.1:15432:teaching_assistant_test:teaching_assistant_test:<пароль роли тестов>
```

Укажите обе базы и подготовьте данные приложения. Если PostgreSQL уже настроена, задайте адреса своих локальных баз и путь к своему файлу паролей. Роль приложения должна владеть рабочей базой для миграций. Роли тестов нужно право `CREATE` на отдельную тестовую базу для временных схем.

```powershell
$env:TEACHING_ASSISTANT_DATABASE_URL = 'postgresql://teaching_assistant@127.0.0.1:15432/teaching_assistant'
$env:TEACHING_ASSISTANT_TEST_DATABASE_URL = 'postgresql://teaching_assistant_test@127.0.0.1:15432/teaching_assistant_test'
$env:PGPASSFILE = "$pgRoot\pgpass.conf"
python -m teaching_assistant.db
python -m teaching_assistant.catalog_db seed-demo
```

Первая команда Python применяет миграции, вторая загружает синтетическое расписание и материалы курсов. Обе команды можно повторять. Если переменная `TEACHING_ASSISTANT_DATABASE_URL` пропущена, приложение проверит `DATABASE_URL`, затем использует `postgresql:///teaching_assistant`.

### Сборка клиента

```console
cd frontend
pnpm install --frozen-lockfile
pnpm build
cd ..
```

## Запуск с конкурсным API

Передайте процессу `CTAI_API_KEY` из хранилища секретов. Чтобы подготовить профиль эксперта, создайте логин `demo`. Команда предложит ввести пароль.

```powershell
$env:TA_INFERENCE_MODE = 'contest'
python -m teaching_assistant.provision_demo
python -m teaching_assistant.web
```

Ответы, презентации и отзывы в обоих профилях генерирует конкурсная модель. Запросы расходуют квоту команды. [Локальный кабинет](http://127.0.0.1:8765/)

## Запуск с моделью на ПК

Загрузите GigaChat 4 37B в LM Studio. Запустите локальный OpenAI-совместимый API командой `lms server start --bind 127.0.0.1 --port 1234`. Укажите точный идентификатор загруженной модели из `lms ls` либо списка локальных моделей.

```powershell
$env:TA_INFERENCE_MODE = 'local'
$env:TA_LOCAL_BASE_URL = 'http://127.0.0.1:1234/v1'
$env:TA_LOCAL_MODEL = 'ai-sage/GigaChat4-37B-A4B'
python -m teaching_assistant.provision_demo
python -m teaching_assistant.web --port 8766 --clock demo
```

Профиль `demo` использует ту же локальную модель. Спросите «Что сдавать по JOIN для ПИ-22?» и откройте ссылку на «Тему 4» с форматом CSV. Опорное время в примере — 2 декабря 2026 года, 08:00 по Якутску. Для обычной работы с текущим расписанием запустите сервер с `--clock live`. [Локальный кабинет](http://127.0.0.1:8766/)

Для ПК с меньшим объёмом памяти подходит опубликованный файл GigaChat3-10B-A1.8B-q6_k.gguf. После загрузки файла в LM Studio проверьте его имя в `lms ls` и подставьте его в первую команду при необходимости. При смене модели перезапустите Python-сервер.

```console
lms load gigachat3-10b-a1.8b --identifier gigachat-teacher --context-length 8192 --parallel 1 --gpu max --yes
lms server start --bind 127.0.0.1 --port 1234
```

Укажите `TA_LOCAL_MODEL=gigachat-teacher` и запустите приложение в режиме `local`. [Веса и контрольная сумма издателя](https://huggingface.co/ai-sage/GigaChat3-10B-A1.8B-GGUF/blob/main/GigaChat3-10B-A1.8B-q6_k.gguf)

## Чистый прогон

Для повторной ручной проверки с пустым журналом создайте новую пустую базу с тем же владельцем командой `createdb` из раздела подготовки. Подставьте её имя в `TEACHING_ASSISTANT_DATABASE_URL` и добавьте строку для неё в `pgpass.conf`. Повторите миграции, загрузку каталога и создание профиля `demo`. Запустите отдельный экземпляр сервера с тем же режимом модели и свободным HTTP-портом. Для автоматической приёмки достаточно той же тестовой базы. Браузерный протокол сам создаёт в ней временную схему и удаляет её после прогона. [Команды протокола](../evals/README.md#приёмка-сайта-по-разделам-5-и-61-тз) · [Изоляция схемы](../tests/pg_fixture.py#L12-L26)

## Разработка и тесты

При разработке интерфейса оставьте Python-сервер на порту 8765 и запустите `pnpm dev` из `frontend`. Открывайте адрес Vite. Изменения компонентов подхватываются автоматически, запросы к `/api` идут в Python.

Для прогона в терминале подключите локальную GigaChat. Пример читает синтетический каталог двух курсов из репозитория и ожидает модель `ai-sage/GigaChat4-37B-A4B` на `http://127.0.0.1:1234/v1`. Для другой конфигурации передайте `--local-model` и `--local-base-url`.

```console
python -m teaching_assistant.demo --group ИС-21 --trace
python -m teaching_assistant.demo --group ПИ-22
```

С флагом `--trace` события `get_schedule` и `search_course` выводятся в stderr с общим `trace_id`.

Для полного набора серверных тестов используйте `TEACHING_ASSISTANT_TEST_DATABASE_URL` из раздела подготовки. При отсутствии переменной интеграционные проверки PostgreSQL пропускаются.

```powershell
python -m unittest discover -s tests -v
```

Развёртывание сайта, миграция старых аккаунтов и резервные копии описаны отдельно. [Эксплуатация VPS](../deploy/README.md)
