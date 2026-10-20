"""Роутер FastAPI для ИИ-штурмана Gemini: генерация `.md` гидов по местам и контекстный чат.

Содержит эндпоинты:
- `POST /api/trips/{trip_slug}/places/{place_id}/generate-guide` — генерация или дополнение
  живого аудио-гида в `places/{slug}.md` через Gemini + Google Search Grounding.
- `GET /api/trips/{trip_slug}/chat` — история переписки с ИИ-штурманом.
- `POST /api/trips/{trip_slug}/chat` — отправка вопроса в ИИ-штурман с автоматическим
  обогащением промпта из `context.md`, текущего GPS и ближайших точек маршрута.
"""

from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, log_audit
from app.models import ChatMessage, Place
from app.schemas import AiChatRequest
from app.services.gemini_agent import ask_ai_navigator, load_trip_context
from app.services.geo_tracker import get_consensus_location
from app.services.kml_importer import haversine_meters

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["AI Co-Pilot"])


@router.post("/places/{place_id}/generate-guide")
async def generate_or_enrich_place_guide(
    trip_slug: str,
    place_id: int,
    payload: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Генерирует с нуля или дополняет файл гида `places/{slug}.md` через Gemini + Google Search.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID точки маршрута.
        payload (dict[str, Any] | None): Опции `mode` (`"generate"` или `"append"`) и `user_name`.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Обновленное содержимое `.md` файла для вкладки «Гид».
    """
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

    if mode == "append" and existing_text.strip():
        prompt = (
            f"У нас уже есть заметка о месте «{place.name}» ({place.lat}, {place.lng}):\n"
            f"{existing_text}\n\n"
            "Дополни её новыми интересными фактами, легендами, практическими советами по парковке, "
            "лучшим точкам для фото и актуальными часами работы на русском языке в формате Markdown."
        )
    else:
        prompt = (
            f"Создай живой, увлекательный аудио-гид по локации «{place.name}» "
            f"(координаты: {place.lat}, {place.lng}, категория: {place.layer_category}). "
            "Структура в Markdown: 1) История и легенды для рассказа вслух, "
            "2) На что обратить внимание на месте, 3) Практические советы (парковка, билеты, сколько времени заложить)."
        )

    ai_reply = await ask_ai_navigator(
        prompt=prompt,
        system_context=sys_context,
        use_google_search=True,
    )

    if mode == "append" and existing_text.strip():
        final_md = f"{existing_text.rstrip()}\n\n## ✨ Дополнение от ИИ-гида\n\n{ai_reply}\n"
    else:
        final_md = f"# {place.name}\n\n{ai_reply}\n"

    md_path.write_text(final_md, encoding="utf-8")
    log_audit(db, user_name, "ai_guide", f"Сгенерирован ИИ-гид для «{place.name}» ({mode})")

    return {
        "place_id": place.id,
        "slug": place.slug,
        "markdown_content": final_md,
    }


@router.get("/chat")
def get_chat_history(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Возвращает историю сообщений чата с ИИ-штурманом Gemini.

    Args:
        trip_slug (str): Идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        list[dict[str, Any]]: Список сообщений в хронологическом порядке.
    """
    messages = (
        db.query(ChatMessage)
        .order_by(ChatMessage.timestamp.asc(), ChatMessage.id.asc())
        .limit(100)
        .all()
    )
    return [
        {
            "id": m.id,
            "user_name": m.user_name,
            "role": m.role,
            "content": m.content,
            "timestamp": m.timestamp.isoformat() if m.timestamp else None,
        }
        for m in messages
    ]


@router.post("/chat")
async def send_chat_message(
    trip_slug: str,
    payload: AiChatRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Отправляет сообщение ИИ-штурману с учетом `context.md`, текущего GPS и ближайших мест.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (AiChatRequest): Текст вопроса участника и опциональные координаты/день.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Ответ ИИ-штурмана и сохраненная запись сообщения.
    """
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

    full_system_context = f"{base_context}\n{nearby_summary}\n{day_summary}".strip()

    user_msg = ChatMessage(
        user_name=payload.user_name,
        role="user",
        content=payload.message,
    )
    db.add(user_msg)
    db.flush()

    ai_reply_text = await ask_ai_navigator(
        prompt=f"[{payload.user_name} спрашивает]: {payload.message}",
        system_context=full_system_context,
        use_google_search=payload.use_google_search,
    )

    assistant_msg = ChatMessage(
        user_name="Gemini",
        role="assistant",
        content=ai_reply_text,
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)

    return {
        "reply": ai_reply_text,
        "message": {
            "id": assistant_msg.id,
            "user_name": assistant_msg.user_name,
            "role": assistant_msg.role,
            "content": assistant_msg.content,
            "timestamp": assistant_msg.timestamp.isoformat() if assistant_msg.timestamp else None,
        },
    }
