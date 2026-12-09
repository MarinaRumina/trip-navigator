"""Роутер FastAPI для ИИ-штурмана Gemini: генерация `.md` гидов по местам и контекстный чат.

Содержит эндпоинты:
- `POST /api/trips/{trip_slug}/places/{place_id}/generate-guide` — генерация или дополнение
  живого аудио-гида в `places/{slug}.md` через Gemini + Google Search Grounding.
- `GET /api/trips/{trip_slug}/chat` — история переписки с ИИ-штурманом (с поиском `q` и фильтром `date`).
- `POST /api/trips/{trip_slug}/chat` — отправка вопроса в ИИ-штурман с сохранением в БД и `chat_history.md`.
- `DELETE /api/trips/{trip_slug}/chat/{message_id}` — удаление конкретного сообщения из истории.
- `DELETE /api/trips/{trip_slug}/chat` — очистка активного чата в БД (при сохранении `chat_history.md`).
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, log_audit
from app.models import ChatMessage, Place, utc_now
from app.routers.places import serialize_place
from app.schemas import (
    AiChatRequest,
    AiChatResponse,
    EnrichPlacesAIRequest,
    EnrichPlacesAIResponse,
    PlaceGuideResponse,
)
from app.services.gemini_agent import (
    ERROR_PREFIX,
    ask_ai_navigator_with_meta,
    load_trip_context,
)
from app.services.geo_tracker import get_consensus_location
from app.services.kml_importer import haversine_meters
from app.services.place_context import (
    build_place_guide_prompt,
    extract_kml_notes_section,
)
from app.services.place_metadata import (
    enrich_places_batch_with_ai,
    parse_ai_guide_metadata,
)

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["AI Co-Pilot"])


def _append_to_chat_history_md(
    trip_dir: Path,
    user_name: str,
    question: str,
    reply: str,
    model_used: str | None,
) -> None:
    """Дописывает вопрос и ответ ИИ-штурмана в читаемый архив `data/trips/{trip_slug}/chat_history.md`."""
    history_path = trip_dir / "chat_history.md"
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    header = "# Архив бесед с ИИ-Штурманом\n\n" if not history_path.exists() else ""
    model_badge = f" (`{model_used}`)" if model_used else ""
    entry = (
        f"{header}## {now_str} — {user_name}{model_badge}\n\n"
        f"**Вопрос ({user_name}):** {question}\n\n"
        f"**Ответ ИИ-Штурмана:**\n\n{reply}\n\n---\n\n"
    )
    with history_path.open("a", encoding="utf-8") as fh:
        fh.write(entry)


@router.post("/places/{place_id}/generate-guide", response_model=PlaceGuideResponse)
async def generate_or_enrich_place_guide(
    trip_slug: str,
    place_id: int,
    payload: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Генерирует с нуля или дополняет файл гида `places/{slug}.md` через Gemini / Groq."""
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка маршрута не найдена")

    body = payload or {}
    mode = body.get("mode", "generate")
    user_name = body.get("user_name", "Марина")

    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    md_path = trip_dir / "places" / f"{place.slug}.md"
    existing_text = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    sys_context = load_trip_context(trip_dir)

    prompt, _verified_address = await build_place_guide_prompt(
        db=db,
        place=place,
        existing_md_text=existing_text,
        mode=mode,
    )

    ai_res = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=sys_context,
        use_google_search=True,
    )
    if ai_res.is_error or ai_res.text.strip().startswith(ERROR_PREFIX):
        raise HTTPException(status_code=502, detail=ai_res.text)

    if mode == "append" and existing_text.strip():
        final_md = f"{existing_text.rstrip()}\n\n## ✨ Дополнение от ИИ-гида\n\n{ai_res.text}\n"
    else:
        kml_base = extract_kml_notes_section(existing_text)
        if "## Заметки из карты" in kml_base or "## Полезные ссылки" in kml_base:
            final_md = f"{kml_base.rstrip()}\n\n## 🤖 Гид от ИИ\n\n{ai_res.text}\n"
        else:
            final_md = f"# {place.name}\n\n{ai_res.text}\n"

    md_path.write_text(final_md, encoding="utf-8")
    place.ai_story = ai_res.text.strip()

    parsed_meta = parse_ai_guide_metadata(ai_res.text)
    if parsed_meta["rating"] is not None:
        place.rating = float(parsed_meta["rating"])
    if parsed_meta["reviews_count"] is not None:
        place.reviews_count = int(parsed_meta["reviews_count"])
    if parsed_meta["price_level"]:
        place.price_level = str(parsed_meta["price_level"])
    place.metadata_verified_at = utc_now()
    db.commit()

    log_audit(
        db,
        user_name,
        "ai_guide",
        f"Сгенерирован ИИ-гид для «{place.name}» ({mode}, {ai_res.model_used or 'ai'})",
    )

    return {
        "place_id": place.id,
        "slug": place.slug,
        "markdown_content": final_md,
        "model_used": ai_res.model_used,
    }


@router.get("/chat")
def get_chat_history(
    trip_slug: str,
    q: str | None = Query(None, description="Поиск по тексту сообщений"),
    date: str | None = Query(None, description="Фильтр по дате YYYY-MM-DD"),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Возвращает историю сообщений чата с ИИ-штурманом с поддержкой поиска по ключевым словам и дате."""
    query = db.query(ChatMessage)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.filter(ChatMessage.content.ilike(pattern))
    messages = (
        query.order_by(ChatMessage.timestamp.asc(), ChatMessage.id.asc())
        .limit(300)
        .all()
    )
    if date and date.strip():
        date_prefix = date.strip()
        messages = [
            m
            for m in messages
            if m.timestamp and m.timestamp.isoformat().startswith(date_prefix)
        ]
    return [
        {
            "id": m.id,
            "user_name": m.user_name,
            "role": m.role,
            "content": m.content,
            "model_used": m.model_used,
            "timestamp": m.timestamp.isoformat() if m.timestamp else None,
        }
        for m in messages
    ]


@router.post("/chat", response_model=AiChatResponse)
async def send_chat_message(
    trip_slug: str,
    payload: AiChatRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Отправляет сообщение ИИ-штурману с учетом `context.md`, текущего GPS и ближайших мест."""
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    base_context = load_trip_context(trip_dir)

    consensus = get_consensus_location(db)
    lat = payload.current_lat if payload.current_lat is not None else (consensus.lat if consensus else None)
    lng = payload.current_lng if payload.current_lng is not None else (consensus.lng if consensus else None)

    places = db.query(Place).all()
    nearby_summary = ""
    if lat is not None and lng is not None and places:
        sorted_by_dist = sorted(
            places,
            key=lambda p: haversine_meters(lat, lng, p.lat, p.lng),
        )[:5]
        nearby_lines = [
            f"- {p.name} ({p.layer_category}, День {p.day_number}, статус: {p.status}) — "
            f"{round(haversine_meters(lat, lng, p.lat, p.lng) / 1000.0, 1)} км"
            for p in sorted_by_dist
        ]
        nearby_summary = (
            f"\nТекущие координаты группы: {lat:.4f}, {lng:.4f}.\n"
            f"Ближайшие точки из нашей карты:\n" + "\n".join(nearby_lines)
        )

    day_summary = ""
    if payload.active_day:
        day_pts = [p for p in places if p.day_number == payload.active_day]
        if day_pts:
            day_summary = (
                f"\nТочки выбранного Дня {payload.active_day}: "
                + ", ".join(f"{p.name} ({p.status})" for p in day_pts)
            )

    style_guard = (
        "\nКРИТИЧЕСКОЕ ПРАВИЛО: Никогда не упоминай имена участников ('для Светланы', 'для Марины', "
        "'для Вики', 'для Димы') и не называй марку авто ('Hyundai Tucson'). Пиши обезличенно и естественно."
    )
    full_system_context = f"{base_context}\n{nearby_summary}\n{day_summary}\n{style_guard}".strip()

    user_msg = ChatMessage(
        user_name=payload.user_name,
        role="user",
        content=payload.message,
    )
    db.add(user_msg)
    db.flush()

    ai_res = await ask_ai_navigator_with_meta(
        prompt=f"[Вопрос по маршруту]: {payload.message}",
        system_context=full_system_context,
        use_google_search=payload.use_google_search,
    )

    assistant_msg = ChatMessage(
        user_name="Gemini",
        role="assistant",
        content=ai_res.text,
        model_used=ai_res.model_used,
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)

    _append_to_chat_history_md(
        trip_dir=trip_dir,
        user_name=payload.user_name,
        question=payload.message,
        reply=ai_res.text,
        model_used=ai_res.model_used,
    )

    return {
        "reply": ai_res.text,
        "model_used": ai_res.model_used,
        "message": {
            "id": assistant_msg.id,
            "user_name": assistant_msg.user_name,
            "role": assistant_msg.role,
            "content": assistant_msg.content,
            "timestamp": assistant_msg.timestamp.isoformat() if assistant_msg.timestamp else None,
            "model_used": ai_res.model_used,
        },
    }


@router.delete("/chat/{message_id}")
def delete_chat_message(
    trip_slug: str,
    message_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет конкретное сообщение из истории чата ИИ-штурмана в БД."""
    msg = db.query(ChatMessage).filter(ChatMessage.id == message_id).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    db.delete(msg)
    db.commit()
    return {"status": "deleted", "id": message_id}


@router.post("/enrich-places-ai", response_model=EnrichPlacesAIResponse)
async def enrich_places_ai_endpoint(
    trip_slug: str,
    payload: EnrichPlacesAIRequest | None = None,
    db: Session = Depends(get_db),
) -> EnrichPlacesAIResponse:
    """Пакетно обогащает точки маршрута (всего маршрута или указанного дня) через Gemini с `google_search`.

    Проверяет и сохраняет в `trip.db` точный слой (`layer_category`), рейтинг Google Maps (`rating`),
    число отзывов (`reviews_count`), стоимость входного билета или чека на 1 взрослого человека (`price_level`)
    и рекомендуемую длительность (`planned_duration_min`).
    """
    body = payload or EnrichPlacesAIRequest()
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    stats = await enrich_places_batch_with_ai(
        db=db,
        trip_dir=trip_dir,
        day_number=body.day_number,
        force_refresh=body.force_refresh,
    )

    query = db.query(Place)
    if body.day_number is not None:
        query = query.filter(Place.day_number == body.day_number)
    updated_places = (
        query.order_by(Place.day_number.asc(), Place.sort_order.asc(), Place.id.asc()).all()
    )

    log_audit(
        db,
        body.user_name,
        "enrich_places_ai",
        f"Пакетная ИИ-проверка точек (день={body.day_number or 'все'}): обновлено {stats['updated_count']} из {stats['processed_count']}",
    )
    return EnrichPlacesAIResponse(
        status="ok",
        day_number=body.day_number,
        processed_count=stats["processed_count"],
        updated_count=stats["updated_count"],
        model_used=stats["model_used"],
        places=[serialize_place(p) for p in updated_places],
    )


@router.delete("/chat")
def clear_chat_history(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Очищает активную историю чата в БД (файл `chat_history.md` сохраняется как вечный архив)."""
    deleted_count = db.query(ChatMessage).delete()
    db.commit()
    return {"status": "cleared", "deleted_count": deleted_count}
