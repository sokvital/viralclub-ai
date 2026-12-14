# ViralClub AI — архитектура первого этапа

## 1. Архитектурный подход

Применяется модульная clean/hexagonal архитектура. Telegram и HTTP — адаптеры ввода; бизнес-правила не зависят от Aiogram, FastAPI или конкретной СУБД. SQLAlchemy-репозитории и Telegram-клиент реализуют порты прикладного уровня.

```mermaid
flowchart LR
    TG[Telegram Bot API] --> BOT[Aiogram transport]
    HTTP[HTTP clients / future PWA] --> API[FastAPI transport]
    BOT --> APP[Application services]
    API --> APP
    APP --> DOMAIN[Domain: discount & referral rules]
    APP --> REPO[Repository ports]
    APP --> OUTBOX[Notification outbox port]
    REPO --> SQLA[SQLAlchemy async repositories]
    SQLA --> DB[(SQLite / PostgreSQL)]
    OUTBOX --> WORKER[Outbox dispatcher]
    WORKER --> TG
```

### Границы слоёв

| Слой | Ответственность | Не должен содержать |
| --- | --- | --- |
| `presentation` | FastAPI routers, схемы HTTP, Aiogram handlers, преобразование входных данных | расчёт скидок, SQL-запросы |
| `application` | сценарии, транзакции, идемпотентность, orchestration портов | Telegram-специфику, ORM-модели в публичных контрактах |
| `domain` | сущности, value objects, инварианты скидок и рефералов | сеть, файловую систему, SQLAlchemy |
| `infrastructure` | SQLAlchemy ORM/repositories, настройки, логирование, Bot API gateway, outbox worker | правила предметной области |

## 2. Предлагаемая структура репозитория

```text
.
├── app/
│   ├── main.py                    # Композиция FastAPI и жизненный цикл
│   ├── api/                       # HTTP routers и Pydantic-схемы
│   ├── bot/
│   │   ├── handlers/              # Тонкие Aiogram handlers
│   │   ├── keyboards/
│   │   └── factory.py             # Создание Dispatcher/Bot
│   ├── application/
│   │   ├── commands/              # Команды и use cases
│   │   ├── queries/               # Запросы личного кабинета
│   │   ├── ports/                 # Protocol-интерфейсы
│   │   └── services/
│   ├── domain/
│   │   ├── entities/
│   │   ├── value_objects/
│   │   ├── policies/
│   │   └── exceptions.py
│   ├── infrastructure/
│   │   ├── db/                    # Engine, ORM, repositories, Unit of Work
│   │   ├── telegram/              # Проверка прав и отправка уведомлений
│   │   ├── outbox/
│   │   ├── logging.py
│   │   └── settings.py
│   └── shared/                    # Нейтральные общие типы/утилиты
├── alembic/                       # Миграции БД
├── tests/
│   ├── unit/                      # Чистая доменная и прикладная логика
│   ├── integration/               # Репозитории, транзакции, constraints
│   └── factories/
├── .env.example
├── README.md
├── PROJECT_SPEC.md
├── ARCHITECTURE.md
└── PLAN.md
```

## 3. Схема базы данных

Все первичные ключи — UUID/ULID, кроме технических последовательностей, если они понадобятся. Временные метки хранятся в UTC. Денежные проценты — `INTEGER` в базисных пунктах.

| Таблица | Ключевые поля | Назначение и ограничения |
| --- | --- | --- |
| `entrepreneurs` | `id`, `telegram_user_id` (unique), `created_at` | Владелец tenant; только технический Telegram ID. |
| `businesses` | `id`, `owner_id` FK, `name`, `is_active` | Tenant предпринимателя. В MVP может создаваться один автоматически на владельца. |
| `telegram_groups` | `id`, `business_id` FK, `telegram_chat_id` (unique), `title`, `is_active`, `connected_at` | Подключённая группа; уникальность chat ID исключает привязку одной группы к разным tenant. |
| `discount_programs` | `id`, `group_id` FK unique, `initial_discount_bp=300`, `bonus_per_referral_bp=1`, `max_discount_bp=2000`, `version` | Настройки группы; предприниматель меняет все значения. CHECK: значения >= 0, initial <= max. |
| `consents` | `id`, `telegram_user_id`, `policy_version`, `accepted_at`, `revoked_at` | Факт согласия с версией политики; нет избыточного профиля пользователя. |
| `customer_profiles` | `id`, `group_id` FK, `telegram_user_id`, `discount_bp`, `referral_code`, `is_active` | Участник программы. UNIQUE(`group_id`, `telegram_user_id`), UNIQUE(`referral_code`). |
| `referral_links` | `id`, `group_id` FK, `referrer_profile_id` FK, `telegram_invite_link` unique, `is_active`, `created_at`, `revoked_at` | Бессрочная персональная invite link, созданная ботом; принадлежит одному пригласившему и группе. UNIQUE(`group_id`, `referrer_profile_id`). |
| `membership_events` | `id`, `group_id` FK, `telegram_update_id`, `telegram_user_id`, `event_type`, `occurred_at`, `received_at` | Неизменяемая история observed `joined`/`left`. UNIQUE(`telegram_update_id`), index group+user+time. |
| `first_memberships` | `id`, `group_id` FK, `telegram_user_id`, `joined_event_id` FK, `joined_at` | Единственная подтверждённая первая фиксация. UNIQUE(`group_id`, `telegram_user_id`). |
| `referral_rewards` | `id`, `group_id` FK, `referrer_profile_id` FK, `invitee_telegram_user_id`, `first_membership_id` FK, `requested_bonus_bp`, `applied_bonus_bp`, `discount_before_bp`, `discount_after_bp`, `created_at` | Аудит начисления. UNIQUE(`group_id`, `invitee_telegram_user_id`); applied может быть меньше бонуса из-за лимита. |
| `outbox_messages` | `id`, `aggregate_type`, `aggregate_id`, `message_type`, `payload_json`, `created_at`, `sent_at`, `attempts` | Надёжная отложенная отправка уведомления после коммита. Payload не содержит лишних ПДн. |

`membership_events` — журнал наблюдаемых обновлений, а не полная история Telegram. В частности, записи отсутствуют для событий до подключения/доступности бота.

## 4. Транзакция начисления

Обработчик `chat_member`/доступного membership-события передаёт в application команду с group ID, Telegram update ID, участником и временем события.

```mermaid
sequenceDiagram
    participant T as Telegram
    participant B as Aiogram handler
    participant S as Referral service
    participant D as Database
    participant O as Outbox worker

    T->>B: membership update (join)
    B->>S: confirm_join(command)
    S->>D: BEGIN
    S->>D: insert membership event (unique update_id)
    S->>D: insert first membership (unique group,user)
    S->>D: resolve invite_link + lock referrer profile
    S->>D: reject self-referral / no attribution
    S->>D: insert reward (unique group,invitee)
    S->>D: update discount = min(max, current + bonus)
    S->>D: insert outbox notification
    S->>D: COMMIT
    O->>T: notify referrer
```

На PostgreSQL профиль пригласившего блокируется `SELECT ... FOR UPDATE`. Для SQLite корректность сохраняется транзакцией и уникальными ограничениями; production-конкурентность рекомендуется обеспечивать PostgreSQL.

## 5. Мультиарендность и доступ

- Каждая группа принадлежит ровно одному `business`.
- Любой запрос предпринимателя в API начинается с определения `business_id` и фильтрации по нему в репозитории.
- Клиентские операции всегда привязаны к `group_id`; доступ к данным другой группы невозможен через реферальный код или handler payload.
- Telegram invite link создаётся ботом для конкретной группы, хранится уникально и сопоставляется только с профилем этой группы.
- В будущем HTTP-аутентификация предпринимателя будет заменяема адаптером без изменения application layer.

## 6. Транспорт и эксплуатация

- FastAPI предоставляет `/health` и versioned API (`/api/v1/...`) для будущего PWA.
- Aiogram запускается отдельным процессом/entrypoint. В development — polling; production — webhook за reverse proxy.
- Настройки описываются Pydantic Settings и загружаются из `.env`; обязательные production-секреты валидируются на старте.
- Логирование: `DEBUG` в rotating file и stderr, структурированный формат, фильтр токенов/Telegram ID/реферальных кодов.
- Alembic миграции — единственный путь изменения схемы в развёрнутых окружениях.

## 7. Неопределённости, требующие проверки перед реализацией

1. Точные Bot API статусы и права, необходимые для наблюдения membership-обновлений в целевых типах чатов.
2. На тестовой группе необходимо подтвердить, что у бота есть права администратора и что `chat_member` updates приходят с `invite_link` для созданных ботом ссылок. Это ограничение Bot API, а не восстанавливаемая история.
3. Текст согласия, политика конфиденциальности, срок хранения и юридическое основание обработки данных.
4. Правила изменения настроек программы: применяются ли новые значения к уже созданным профилям и активным ссылкам (предлагается: к будущим начислениям, текущая скидка не пересчитывается).
