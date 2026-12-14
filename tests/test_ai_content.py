from datetime import datetime

from app.ai_content import (MOSCOW, extract_content, model_batches, next_publication,
                            telegram_chunks, build_prompt, post_is_ready, ranked_free_text_models,
                            reserve_post, enrich_demo_post, resource_link)
from app.models import ContentSettings


def test_next_publication_same_day_when_time_is_ahead():
    now = datetime(2026, 12, 14, 8, 0, tzinfo=MOSCOW)
    assert next_publication(now, 10) == datetime(2026, 12, 14, 10, 0, tzinfo=MOSCOW)


def test_next_publication_next_day_after_time_passed():
    now = datetime(2026, 12, 14, 10, 1, tzinfo=MOSCOW)
    assert next_publication(now, 10) == datetime(2026, 12, 15, 10, 0, tzinfo=MOSCOW)


def test_extract_content_supports_text_blocks():
    payload = {"choices": [{"message": {"content": [{"text": "Первый "}, {"text": "пост"}]}}]}
    assert extract_content(payload) == "Первый пост"


def test_models_are_split_to_openrouter_compatible_batches_for_legacy_calls():
    assert model_batches(["one", "two", "three", "four", "five"]) == [
        ["one", "two", "three"], ["four", "five"],
    ]


def test_username_resource_becomes_explicit_telegram_link():
    assert resource_link("@MBTI_testing_bot") == "https://t.me/MBTI_testing_bot"


def test_long_post_is_split_without_losing_characters():
    text = "слово " * 1_000
    chunks = telegram_chunks(text)
    assert " ".join(chunks).split() == text.split()
    assert all(len(chunk) <= 4096 for chunk in chunks)


def test_prompt_always_mentions_resource_and_accumulated_discount():
    settings = ContentSettings(group_id="group", promoted_resource="@MBTI_testing_bot")
    prompt = build_prompt(settings)
    assert "https://t.me/MBTI_testing_bot" in prompt
    assert "накопленной скидкой" in prompt


def test_post_without_link_or_complete_ending_is_not_ready():
    content = "Полезный текст " * 30
    assert not post_is_ready(content, "@MBTI_testing_bot")
    complete = content + "\nhttps://t.me/MBTI_testing_bot\nПройдите тест со скидкой."
    assert post_is_ready(complete, "@MBTI_testing_bot")


def test_weekly_ranking_keeps_only_free_text_generators():
    rankings = {"data": [
        {"model_permaslug": "good/one:free", "total_tokens": "20"},
        {"model_permaslug": "bad/embed:free", "total_tokens": "100"},
        {"model_permaslug": "good/two:free", "total_tokens": "10"},
    ]}
    catalog = {"data": [
        {"id": "good/one:free", "architecture": {"output_modalities": ["text"]}},
        {"id": "bad/embed:free", "architecture": {"output_modalities": ["text"]}},
        {"id": "good/two:free", "architecture": {"output_modalities": ["text"]}},
        {"id": "paid/three", "architecture": {"output_modalities": ["text"]}},
    ]}
    assert ranked_free_text_models(rankings, catalog) == ["good/one:free", "good/two:free"]


def test_reserve_post_contains_resource_and_discount():
    settings = ContentSettings(group_id="group", promoted_resource="@MBTI_testing_bot")
    text = reserve_post(settings, "выбор университета")
    assert "https://t.me/MBTI_testing_bot" in text
    assert "накопленную скидку" in text


def test_demo_post_is_not_rejected_and_gets_missing_promotion_footer():
    text = enrich_demo_post("Короткий черновик без точки", "@MBTI_testing_bot")
    assert text.startswith("Короткий черновик без точки")
    assert "https://t.me/MBTI_testing_bot" in text
    assert "накопленную скидку" in text
