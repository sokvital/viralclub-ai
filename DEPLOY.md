# Развёртывание ViralClub AI на Railway

Этот проект собирается Dockerfile-ом и запускается одним контейнером: FastAPI слушает Railway
`PORT`, а Telegram-бот работает в том же асинхронном процессе. Перед стартом автоматически
выполняется `alembic upgrade head`.

## Что нужно заранее

- учётная запись GitHub;
- учётная запись Railway, лучше связанная с GitHub;
- токен Telegram-бота и URL политики конфиденциальности;
- при использовании AI — ключи соответствующих провайдеров.

Никогда не добавляйте `.env` в GitHub и не вставляйте ключи в README, issue или скриншоты.
Docker-контекст исключает `.env`, базы SQLite и логи через `.dockerignore`.

## Вариант A: SQLite на Railway Volume

Подходит для демо с одной репликой приложения. Не запускайте несколько реплик: SQLite не
предназначена для одновременной записи несколькими контейнерами.

1. Создайте репозиторий GitHub, добавьте в него проект и отправьте изменения. Убедитесь, что
   `.env` не попал в историю.
2. В Railway выберите **New Project** → **Deploy from GitHub repo** и выберите репозиторий.
3. Railway обнаружит `Dockerfile`. Не задавайте Start Command: Dockerfile уже запускает миграции,
   API и бота.
4. В сервисе откройте **Volumes** → **Add Volume** и задайте mount path `/data`.
5. В сервисе откройте **Variables** и добавьте минимум:

   ```text
   BOT_TOKEN=значение_из_BotFather
   DATABASE_URL=sqlite+aiosqlite:////data/viralclub.db
   PRIVACY_POLICY_URL=https://ваш-домен.example/privacy
   LOG_LEVEL=INFO
   ```

6. По желанию добавьте AI-ключи: `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`.
   Отсутствующий ключ просто пропускается.
7. В **Settings** укажите Healthcheck Path: `/health`. После deploy откройте
   `https://<ваш-домен>.up.railway.app/health`: ожидаемый ответ — `{"status":"ok"}`.
8. Проверьте логи: должны быть применены миграции и запущен polling-бот без вывода токенов.

Том `/data` сохраняет файл SQLite при redeploy. При развёртываниях с подключённым Volume Railway
выполняет замену контейнера с коротким простоем, чтобы не допустить повреждения данных.

## Вариант B: Railway PostgreSQL

Этот вариант предпочтителен для постоянного сервиса и будущего масштабирования.

1. В том же проекте Railway выберите **New** → **Database** → **PostgreSQL**.
2. В сервисе ViralClub AI добавьте переменную `DATABASE_URL`, сославшись на переменную PostgreSQL
   `DATABASE_URL` через интерфейс Railway.
3. Значение Railway обычно начинается с `postgresql://`. Приложение автоматически преобразует
   его в `postgresql+asyncpg://`, нужный SQLAlchemy Async; вручную изменять URL не требуется.
4. Добавьте остальные переменные из шага 5 варианта A. Volume для SQLite в этом варианте не нужен.
5. Redeploy сервис. Стартовый скрипт применит миграции к PostgreSQL до запуска API и бота.

## Бесплатный тариф: важное ограничение

Бесплатный план Railway предназначен для небольших сервисов, которые могут засыпать при простое.
Telegram polling-боту для надёжной обработки обновлений нужен постоянно работающий контейнер,
поэтому бесплатный режим годится для демонстрации, но не для постоянной эксплуатации. Следите за
потреблением в Railway Dashboard. Для always-on режима Railway рекомендует Hobby или выше.

## Обновление

1. Отправьте изменения в ветку, подключённую к Railway.
2. Railway пересоберёт Docker-образ и применит миграции при запуске.
3. После deploy проверьте `/health`, затем `/start` в личном чате с ботом.

## Локальная проверка контейнера

Перед отправкой на GitHub можно проверить образ локально:

```powershell
docker build -t viralclub-ai .
docker run --rm -p 8081:8080 --env-file .env -e PORT=8080 -e DATABASE_URL=sqlite+aiosqlite:////data/viralclub.db -v viralclub_data:/data viralclub-ai
```

Во втором PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8081/health
```

Не запускайте второй экземпляр контейнера с тем же `BOT_TOKEN`: Telegram polling допускает только
один активный получатель обновлений для бота.

## Диагностика

- `BOT_TOKEN не задан`: добавьте переменную в Railway Variables и redeploy.
- API не проходит проверку: убедитесь, что `PORT` не переопределён неверным значением и путь
  Healthcheck равен `/health`.
- Данные SQLite исчезают после deploy: проверьте mount path `/data` и URL
  `sqlite+aiosqlite:////data/viralclub.db`.
- Ошибка PostgreSQL: проверьте, что `DATABASE_URL` привязана к сервису PostgreSQL, а не вставлена
  вручную с неполным паролем.
- Бот не отвечает на Free: сервис мог перейти в idle; для стабильной работы используйте always-on
  план или поднимите сервис повторным обращением к публичному URL.

## Полезные ссылки

- [Railway Free plan](https://docs.railway.com/pricing/free-plan)
- [Railway Volumes](https://docs.railway.com/volumes)
- [Railway Healthchecks](https://docs.railway.com/deployments/healthchecks)
- [Railway Start Command](https://docs.railway.com/deployments/start-command)
