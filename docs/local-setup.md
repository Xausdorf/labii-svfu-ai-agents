# Локальный запуск

Понадобятся Python 3.11+, PostgreSQL, Node.js 24 и pnpm 11. Пример команд для PowerShell начинается в корне репозитория.

## Подготовка приложения

Создайте окружение Python и установите зависимости.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Создайте отдельную базу и роль с правами владельца для миграций. В примере PostgreSQL слушает на порту 15432. Подставьте имя своей базы, роль и путь к локальному файлу пароля. Файл читает libpq.

```powershell
$env:TEACHING_ASSISTANT_DATABASE_URL = 'postgresql://teaching_assistant@127.0.0.1:15432/teaching_assistant'
$env:PGPASSFILE = "$env:LOCALAPPDATA\teaching-assistant\postgres\pgpass.conf"
python -m teaching_assistant.db
python -m teaching_assistant.catalog_db seed-demo
```

Первая команда Python применяет миграции, вторая загружает синтетическое расписание и материалы курсов. Обе команды можно повторять. Если переменная `TEACHING_ASSISTANT_DATABASE_URL` пропущена, приложение проверит `DATABASE_URL`, затем использует `postgresql:///teaching_assistant`.

Соберите клиент.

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

Для повторной проверки с пустым журналом укажите новую пустую базу в `TEACHING_ASSISTANT_DATABASE_URL`. Повторите миграции, загрузку каталога и создание профиля `demo`. Запустите отдельный экземпляр сервера с тем же режимом модели и свободным портом. Браузерный протокол сам готовит отдельную временную схему в тестовой базе. [Команды протокола](../evals/README.md#приёмка-сайта-по-разделам-5-и-61-тз)

## Разработка и тесты

При разработке интерфейса оставьте Python-сервер на порту 8765 и запустите `pnpm dev` из `frontend`. Открывайте адрес Vite. Изменения компонентов подхватываются автоматически, запросы к `/api` идут в Python.

Для прогона в терминале подключите локальную GigaChat. Пример читает синтетический каталог двух курсов из репозитория и ожидает модель `ai-sage/GigaChat4-37B-A4B` на `http://127.0.0.1:1234/v1`. Для другой конфигурации передайте `--local-model` и `--local-base-url`.

```console
python -m teaching_assistant.demo --group ИС-21 --trace
python -m teaching_assistant.demo --group ПИ-22
```

С флагом `--trace` события `get_schedule` и `search_course` выводятся в stderr с общим `trace_id`.

Для полного набора серверных тестов задайте адрес отдельной тестовой базы. Роли потребуется право `CREATE` на базу, чтобы тесты могли создавать и убирать собственные временные схемы. При отсутствии переменной интеграционные проверки PostgreSQL пропускаются.

```powershell
$env:TEACHING_ASSISTANT_TEST_DATABASE_URL = 'postgresql://teaching_assistant_test@127.0.0.1:15432/teaching_assistant_test'
python -m unittest discover -s tests -v
```

Развёртывание сайта, миграция старых аккаунтов и резервные копии описаны отдельно. [Эксплуатация VPS](../deploy/README.md)
