"""Генерация и публикация демонстрационного образовательного контента через OpenRouter."""
import asyncio
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from aiogram import Bot
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import (AIModelCatalogCache, DEFAULT_CONTENT_PROMPT, ContentPublication,
                        ContentSettings, TelegramGroup)

logger = logging.getLogger(__name__)
# В Москве действует постоянный UTC+3; это не требует системной базы tzdata на Windows.
MOSCOW = timezone(timedelta(hours=3), name="Europe/Moscow")

# Ракурсы меняются по кругу: даже при неизменном промпте посты не должны
# превращаться в одну и ту же публикацию, перефразированную моделью.
CONTENT_ANGLES = (
    "выбор направления через интересы и сильные стороны",
    "как сравнить университеты и программы обучения",
    "небольшой практический шаг по исследованию профессий",
    "разговор с наставником или специалистом как часть выбора",
    "границы MBTI: это повод для саморефлексии, а не диагноз или приговор",
    "навыки, которые полезно развивать независимо от выбранной специальности",
    "план принятия решения без спешки и давления",
)

class ContentGenerationError(RuntimeError):
    """Безопасная ошибка генерации без вывода ключа или тела внешнего ответа."""


@dataclass(frozen=True)
class GeneratedPost:
    content: str
    model: str


@dataclass(frozen=True)
class ExternalProvider:
    """OpenAI-совместимый резервный сервис генерации текста."""
    name: str
    api_key: str
    endpoint: str
    model: str


def configured_external_providers() -> list[ExternalProvider]:
    """Возвращает только сервисы, для которых ключ действительно задан в окружении."""
    candidates = (
        ExternalProvider("Groq GPT-OSS 120B", settings.groq_api_key,
                         "https://api.groq.com/openai/v1/chat/completions", settings.groq_primary_model),
        ExternalProvider("Groq GPT-OSS 20B", settings.groq_api_key,
                         "https://api.groq.com/openai/v1/chat/completions", settings.groq_model),
        ExternalProvider("Mistral", settings.mistral_api_key, "https://api.mistral.ai/v1/chat/completions",
                         settings.mistral_model),
    )
    return [provider for provider in candidates if provider.api_key.strip()]


def configured_models() -> list[str]:
    """Читает упорядоченный список fallback-моделей из настройки без секретов."""
    models = [item.strip() for item in settings.openrouter_models.split(",") if item.strip()]
    return models or ["openrouter/free"]


def ranked_free_text_models(rankings: object, catalog: object, limit: int = 8) -> list[str]:
    """Отбирает из недельного рейтинга только бесплатные модели, генерирующие текст."""
    ranking_rows = rankings.get("data", []) if isinstance(rankings, dict) else []
    catalog_rows = catalog.get("data", []) if isinstance(catalog, dict) else []
    scores: dict[str, int] = {}
    if isinstance(ranking_rows, list):
        for row in ranking_rows:
            if not isinstance(row, dict) or not isinstance(row.get("model_permaslug"), str):
                continue
            try:
                scores[row["model_permaslug"]] = scores.get(row["model_permaslug"], 0) + int(row.get("total_tokens", 0))
            except (TypeError, ValueError):
                continue
    candidates: list[str] = []
    if isinstance(catalog_rows, list):
        for item in catalog_rows:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id")
            architecture = item.get("architecture")
            outputs = architecture.get("output_modalities", []) if isinstance(architecture, dict) else []
            modality = architecture.get("modality", "") if isinstance(architecture, dict) else ""
            if isinstance(outputs, str):
                outputs = [outputs]
            lowered = model_id.lower() if isinstance(model_id, str) else ""
            unsuitable = ("embed", "rerank", "decider", "decision", "toolcall")
            if (not isinstance(model_id, str) or not model_id.endswith(":free")
                    or ("text" not in outputs and "->text" not in str(modality))
                    or any(part in lowered for part in unsuitable)):
                continue
            if model_id in scores:
                candidates.append(model_id)
    return sorted(candidates, key=lambda model_id: (-scores[model_id], model_id))[:limit]


async def daily_ranked_models(client: httpx.AsyncClient, headers: dict[str, str]) -> list[str]:
    """Раз в день получает топ бесплатных текстовых моделей и сохраняет снимок в БД."""
    cache_day = datetime.now(MOSCOW).date().isoformat()
    async with SessionLocal() as session:
        cached = await session.get(AIModelCatalogCache, cache_day)
        if cached is not None:
            try:
                model_ids = json.loads(cached.model_ids_json)
                if isinstance(model_ids, list) and all(isinstance(item, str) for item in model_ids):
                    return model_ids + (["openrouter/free"] if "openrouter/free" not in model_ids else [])
            except json.JSONDecodeError:
                logger.warning("Повреждён кэш каталога AI-моделей за %s", cache_day)
    try:
        rankings_response = await client.get(
            "https://openrouter.ai/api/v1/datasets/rankings-daily",
            headers=headers, params={"period": "week", "modality": "text"},
        )
        rankings_response.raise_for_status()
        catalog_response = await client.get("https://openrouter.ai/api/v1/models", headers=headers)
        catalog_response.raise_for_status()
        model_ids = ranked_free_text_models(rankings_response.json(), catalog_response.json())
        if not model_ids:
            raise ValueError("каталог не вернул подходящих бесплатных текстовых моделей")
    except (httpx.HTTPError, ValueError, json.JSONDecodeError) as error:
        logger.warning("Не удалось обновить рейтинг AI-моделей: %s", type(error).__name__)
        return configured_models()
    async with SessionLocal() as session:
        session.add(AIModelCatalogCache(cache_day=cache_day, model_ids_json=json.dumps(model_ids)))
        await session.commit()
    logger.info("Получен ежедневный рейтинг: %d бесплатных текстовых моделей", len(model_ids))
    return model_ids + ["openrouter/free"]


def reserve_post(content_settings: ContentSettings, angle: str | None) -> str:
    """Готовит законченный резервный пост, если бесплатные AI-модели временно недоступны."""
    link = resource_link(content_settings.promoted_resource or "@MBTI_testing_bot")
    topic = angle or "осознанный выбор будущей специальности"
    return (
        f"🎓 Выбор университета и профессии — это путь проб и наблюдений, а не один ответ на всю жизнь. "
        f"Сегодня полезно посмотреть на тему «{topic}»: выпишите интересные направления, сравните программы "
        "обучения и обсудите свои идеи с теми, кто уже работает в этой сфере.\n\n"
        "MBTI не определяет судьбу и не заменяет консультацию, но может стать удобной точкой для "
        "саморефлексии: заметить привычный стиль общения, принятия решений и подходящие условия работы.\n\n"
        "🎯 Пройдите тест, узнайте больше о своих сильных сторонах и примените накопленную скидку участника:\n"
        f"{link}"
    )


def model_batches(models: list[str], size: int = 3) -> list[list[str]]:
    """OpenRouter ограничивает models тремя вариантами в одном запросе."""
    return [models[index:index + size] for index in range(0, len(models), size)]


def extract_content(payload: dict[str, object]) -> str | None:
    """Поддерживает строковый и блочный формат content OpenRouter-ответа."""
    try:
        message = payload["choices"][0]["message"]  # type: ignore[index]
        content = message.get("content")  # type: ignore[union-attr]
    except (KeyError, IndexError, TypeError):
        return None
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        parts = [block.get("text", "") for block in content if isinstance(block, dict)]
        text = "".join(part for part in parts if isinstance(part, str)).strip()
        return text or None
    return None


def build_prompt(content_settings: ContentSettings, recent_posts: Sequence[str] = (),
                 angle: str | None = None) -> str:
    """Подставляет рекламируемый ресурс и ограничение длины в промпт группы."""
    resource = content_settings.promoted_resource or "@MBTI_testing_bot"
    link = resource_link(resource)
    prompt = (content_settings.prompt or DEFAULT_CONTENT_PROMPT).replace("{resource}", resource)
    keywords = (content_settings.keywords or "").strip()
    history = "\n".join(f"- {item[:240]}" for item in recent_posts if item.strip())
    variation = (
        f"\nКлючевые слова и темы: {keywords}." if keywords else ""
    ) + (
        f"\nСегодняшний ракурс: {angle}." if angle else ""
    ) + (
        "\nНиже — недавние публикации. Не повторяй их заголовок, структуру, первые фразы "
        "и главный пример; выбери иной угол раскрытия:\n" + history if history else ""
    )
    return (
        prompt
        + variation
        + "\n\nЭто обязательные требования, даже если их нет в пользовательском промпте: "
        f"вставь отдельной строкой точную активную ссылку {link}; объясни пользу ресурса; "
        "пригласи перейти и воспользоваться им; укажи, что участник может пройти MBTI-тест "
        "с применением накопленной скидки. Напиши законченный содержательный пост, а не набросок. "
        "Не добавляй служебные комментарии."
    )


def resource_link(resource: str) -> str:
    """Превращает username Telegram в явную ссылку для обязательного CTA поста."""
    normalized = resource.strip()
    if normalized.startswith("@"):
        return f"https://t.me/{normalized[1:]}"
    return normalized


def post_is_ready(content: str, resource: str) -> bool:
    """Не выпускает черновик без рекламы, ссылки или оборванного финала."""
    return (
        len(content) >= 250
        and resource_link(resource) in content
        and content.rstrip().endswith((".", "!", "?", "…", "»", "”", ")"))
    )


def enrich_demo_post(content: str, resource: str) -> str:
    """Сохраняет ответ модели целиком и мягко добавляет обязательный демо-CTA при необходимости."""
    text = content.strip()
    link = resource_link(resource)
    additions: list[str] = []
    if link not in text:
        additions.append(f"🎯 Подробнее и прохождение теста: {link}")
    if "накопленн" not in text.lower():
        additions.append("Используйте свою накопленную скидку участника при прохождении MBTI-теста.")
    return text + ("\n\n" + "\n".join(additions) if additions else "")


def rate_limit_source(response: httpx.Response) -> str | None:
    """Безопасно извлекает источник лимита из ответа OpenRouter без вывода тела запроса."""
    try:
        payload = response.json()
        metadata = payload.get("error", {}).get("metadata", {})
        source = metadata.get("limit_source")
        return source if isinstance(source, str) else None
    except (ValueError, AttributeError, TypeError):
        return None


async def generate_with_external_provider(client: httpx.AsyncClient, provider: ExternalProvider,
                                          content_settings: ContentSettings, recent_posts: Sequence[str],
                                          angle: str | None) -> GeneratedPost | None:
    """Пытается получить пригодный рекламный пост от Groq или Mistral без утечки ключа в лог."""
    payload = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": build_prompt(content_settings, recent_posts, angle)},
            {"role": "user", "content": "Подготовь пост на сегодня."},
        ],
        "temperature": 0.7,
        "max_tokens": 1_200,
    }
    try:
        response = await client.post(provider.endpoint, headers={
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
        }, json=payload)
        response.raise_for_status()
        response_data = response.json()
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Резервный сервис %s не ответил: %s", provider.name, type(error).__name__)
        return None
    content = extract_content(response_data)
    if not content:
        logger.warning("Резервный сервис %s вернул пустой текст", provider.name)
        return None
    actual_model = response_data.get("model") if isinstance(response_data, dict) else None
    model = actual_model if isinstance(actual_model, str) else provider.model
    return GeneratedPost(content=enrich_demo_post(content, content_settings.promoted_resource or "@MBTI_testing_bot"),
                         model=f"{provider.name}: {model}")


def telegram_chunks(text: str, maximum: int = 4096) -> list[str]:
    """Делит длинный пост на сообщения Telegram, не теряя текст и предпочитая границу слова."""
    if not text:
        return []
    chunks: list[str] = []
    remaining = text
    while len(remaining) > maximum:
        boundary = remaining.rfind("\n", 0, maximum + 1)
        if boundary < maximum // 2:
            boundary = remaining.rfind(" ", 0, maximum + 1)
        if boundary < 1:
            boundary = maximum
        chunks.append(remaining[:boundary].rstrip())
        remaining = remaining[boundary:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def send_post_text(bot: Bot, chat_id: int, text: str) -> None:
    """Отправляет текст целиком, соблюдая технический лимит Telegram на одно сообщение."""
    for chunk in telegram_chunks(text):
        await bot.send_message(chat_id, chunk)


async def recent_publications(group_id: str, limit: int = 5) -> list[str]:
    """Возвращает небольшой контекст уже опубликованных постов данной группы."""
    async with SessionLocal() as session:
        rows = (await session.scalars(
            select(ContentPublication.content)
            .where(ContentPublication.group_id == group_id)
            .order_by(ContentPublication.published_at.desc())
            .limit(limit)
        )).all()
    return list(rows)


def next_publication(now: datetime, hour: int) -> datetime:
    """Возвращает ближайший ежедневный запуск по московскому времени."""
    if not 0 <= hour <= 23:
        raise ValueError("Час публикации должен быть от 0 до 23")
    current = now.astimezone(MOSCOW)
    target = current.replace(hour=hour, minute=0, second=0, microsecond=0)
    return target if target > current else target + timedelta(days=1)


async def generate_demo_post(content_settings: ContentSettings, recent_posts: Sequence[str] = (),
                             angle: str | None = None) -> GeneratedPost:
    """Генерирует пост через OpenRouter, а при его сбое — через подключённые резервные сервисы."""
    problems: list[str] = []
    async with httpx.AsyncClient(timeout=15) as client:
        providers = configured_external_providers()
        for provider in (item for item in providers if item.name.startswith("Groq")):
            generated = await generate_with_external_provider(client, provider, content_settings, recent_posts, angle)
            if generated is not None:
                return generated
            problems.append(f"{provider.name} без ответа")

        if settings.openrouter_api_key:
            headers = {
                "Authorization": f"Bearer {settings.openrouter_api_key}",
                "Content-Type": "application/json",
                "X-Title": "ViralClub AI Demo",
            }
            requested_models = await daily_ranked_models(client, headers)
            for requested_model in requested_models[:settings.ai_content_model_attempts]:
                payload = {
                    "model": requested_model,
                    "messages": [
                        {"role": "system", "content": build_prompt(content_settings, recent_posts, angle)},
                        {"role": "user", "content": "Подготовь пост на сегодня."},
                    ],
                    "temperature": 0.7,
                    "max_tokens": 1_200,
                }
                try:
                    response = await client.post("https://openrouter.ai/api/v1/chat/completions",
                                                 headers=headers, json=payload)
                    response.raise_for_status()
                    response_data = response.json()
                except httpx.HTTPStatusError as error:
                    source = rate_limit_source(error.response)
                    logger.warning("AI-модель %s вернула HTTP %s%s", requested_model, error.response.status_code,
                                   f" ({source})" if source else "")
                    problems.append("OpenRouter HTTP-ошибка")
                    continue
                except (httpx.HTTPError, ValueError) as error:
                    logger.warning("AI-модель %s не ответила: %s", requested_model, type(error).__name__)
                    problems.append("OpenRouter без ответа")
                    continue
                content = extract_content(response_data)
                if not content:
                    logger.warning("AI-модель %s вернула пустой текст", requested_model)
                    problems.append("OpenRouter пустой текст")
                    continue
                model = response_data.get("model") if isinstance(response_data, dict) else None
                return GeneratedPost(content=enrich_demo_post(
                                     content, content_settings.promoted_resource or "@MBTI_testing_bot"),
                                     model=model if isinstance(model, str) else "неизвестная модель")
        else:
            problems.append("OpenRouter без ключа")

        for provider in (item for item in providers if not item.name.startswith("Groq")):
            generated = await generate_with_external_provider(client, provider, content_settings, recent_posts, angle)
            if generated is not None:
                return generated
            problems.append(f"{provider.name} непригодный ответ")
    details = ", ".join(problems) if problems else "нет подходящего ответа"
    logger.warning("AI-генерация исчерпана (%s); опубликован резервный шаблон", details)
    return GeneratedPost(content=reserve_post(content_settings, angle), model="резервный шаблон")


async def publish_group_post(bot: Bot, group: TelegramGroup, content_settings: ContentSettings,
                             slot_key: str | None = None) -> GeneratedPost:
    """Генерирует, отправляет пост и сохраняет минимальную историю публикации."""
    recent_posts = await recent_publications(group.id)
    slot_marker = slot_key or f"manual-{uuid4()}"
    angle = CONTENT_ANGLES[sum(ord(char) for char in slot_marker) % len(CONTENT_ANGLES)]
    generated = await generate_demo_post(content_settings, recent_posts, angle)
    await send_post_text(bot, group.telegram_chat_id, generated.content)
    async with SessionLocal() as session:
        session.add(ContentPublication(group_id=group.id, slot_key=slot_marker,
                                       model=generated.model, content=generated.content))
        await session.commit()
    return generated


async def publish_owner_post(bot: Bot, group: TelegramGroup, text: str) -> None:
    """Публикует подготовленный владельцем текст и включает его в историю разнообразия."""
    await send_post_text(bot, group.telegram_chat_id, text)
    async with SessionLocal() as session:
        session.add(ContentPublication(group_id=group.id, slot_key=f"owner-{uuid4()}",
                                       model="owner", content=text))
        await session.commit()


def publication_hours(first_hour: int, posts_per_day: int) -> list[int]:
    """Равномерно распределяет публикации по суткам, начиная с выбранного часа."""
    return [(first_hour + index * (24 // posts_per_day)) % 24 for index in range(posts_per_day)]


async def daily_content_loop(bot: Bot) -> None:
    """Публикует посты групп по их собственным настройкам и расписанию."""
    while True:
        now = datetime.now(MOSCOW)
        if now.minute == 0:
            async with SessionLocal() as session:
                rows = (await session.execute(
                    select(ContentSettings, TelegramGroup)
                    .join(TelegramGroup, ContentSettings.group_id == TelegramGroup.id)
                    .where(ContentSettings.is_enabled.is_(True), TelegramGroup.is_active.is_(True))
                )).all()
            for content_settings, group in rows:
                if now.hour not in publication_hours(content_settings.first_publish_hour, content_settings.posts_per_day):
                    continue
                slot_key = now.strftime("%Y-%m-%d-%H")
                async with SessionLocal() as session:
                    exists = await session.scalar(
                        select(ContentPublication.id).where(
                            ContentPublication.group_id == group.id,
                            ContentPublication.slot_key == slot_key,
                        )
                    )
                if exists:
                    continue
                try:
                    generated = await publish_group_post(bot, group, content_settings, slot_key)
                    logger.info("AI-пост опубликован моделью %s", generated.model)
                except ContentGenerationError as error:
                    logger.warning("Публикация AI-поста пропущена: %s", error)
        await asyncio.sleep(30)
