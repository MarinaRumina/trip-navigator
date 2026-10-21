"""Модульные тесты для KML-парсера, семантического классификатора и дедупликации подпунктов (`kml_importer.py`)."""

from pathlib import Path
import pytest

from app.config import get_trip_dir
from app.database import _ENGINE_CACHE, create_session_for_trip
from app.models import Place
from app.services.kml_importer import (
    analyze_place_semantics,
    detect_day_and_category,
    extract_links_and_clean_text,
    extract_number_and_suffix,
    haversine_meters,
    import_kml_to_trip,
    slugify,
)

SAMPLE_KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Словакия 2026</name>
    <Folder>
      <name>День 1 - Замки и горы</name>
      <Placemark>
        <name>1.1. [СТАРТ] Аэропорт Братиславы (Letisko BTS)</name>
        <description>Старт маршрута</description>
        <Point>
          <coordinates>17.2127,48.1702,0</coordinates>
        </Point>
      </Placemark>
      <Placemark>
        <name>1.1a. [МАШИНА] EDENcars</name>
        <description>Получение авто</description>
        <Point>
          <coordinates>17.2130,48.1705,0</coordinates>
        </Point>
      </Placemark>
      <Placemark>
        <name>1.9а. [ПАРКОВКА] Замок Бойнице</name>
        <description>Парковка у замка</description>
        <Point>
          <coordinates>18.5770,48.7795,0</coordinates>
        </Point>
      </Placemark>
      <Placemark>
        <name>1.9б. [ПАРК / ДВОР] Замок Бойнице</name>
        <description><![CDATA[<a href="https://bojnicecastle.sk">Официальный сайт</a><br/>Красивый замок https://example.com/info.]]></description>
        <Point>
          <coordinates>18.5775,48.7799,0</coordinates>
        </Point>
      </Placemark>
    </Folder>
    <Folder>
      <name>День 2 - Злихов и Долны Кубин</name>
      <Placemark>
        <name>Бесплатная парковка</name>
        <description>Парковка у отеля без номера в названии</description>
        <Point>
          <coordinates>19.2950,49.2100,0</coordinates>
        </Point>
      </Placemark>
      <Placemark>
        <name>Парковка 2 (альтернативная)</name>
        <description>Вторая парковка подряд</description>
        <Point>
          <coordinates>19.2960,49.2110,0</coordinates>
        </Point>
      </Placemark>
    </Folder>
    <Folder>
      <name>Колыбы и еда</name>
      <Placemark>
        <name>Koliba Papradno</name>
        <description>Традиционные галушки</description>
        <Point>
          <coordinates>18.4123,49.2311,0</coordinates>
        </Point>
      </Placemark>
    </Folder>
  </Document>
</kml>
"""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует директорию поездок во временной папке для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield
    _ENGINE_CACHE.clear()


def test_slugify_and_number_suffix():
    """Проверяет slugify и извлечение базового номера и буквенного суффикса."""
    assert slugify("Бойницкий замок!") == "бойницкий_замок"
    assert slugify("Štrbské Pleso - Tatry") == "štrbské_pleso_tatry"
    assert extract_number_and_suffix("1.5. [ВНУТРЬ] Тренчинский замок") == ("1.5", "")
    assert extract_number_and_suffix("1.5a. Верхняя парковка") == ("1.5", "a")
    assert extract_number_and_suffix("1.9б. [ПАРК] Замок Бойнице") == ("1.9", "б")
    assert extract_number_and_suffix("Бесплатная парковка") == (None, "")


def test_haversine_meters():
    """Проверяет точность расчета расстояния в метрах по формуле гаверсинуса."""
    dist_same = haversine_meters(48.7799, 18.5775, 48.7799, 18.5775)
    assert dist_same == pytest.approx(0.0, abs=0.01)

    dist_near = haversine_meters(48.7799, 18.5775, 48.7801, 18.5775)
    assert 15.0 < dist_near < 30.0


def test_extract_links_and_clean_text():
    """Проверяет извлечение HTML-ссылок, plain-URL и очистку текста описания."""
    raw = '<a href="https://castle.sk">Сайт</a><br>Билеты тут: https://tickets.sk).'
    links, clean = extract_links_and_clean_text(raw, 48.7799, 18.5775, "Замок")
    urls = [l["url"] for l in links]
    assert "https://castle.sk" in urls
    assert "https://tickets.sk" in urls
    assert any("google.com/maps" in u for u in urls)
    assert "Сайт\nБилеты тут: https://tickets.sk)." in clean


def test_detect_day_and_category():
    """Проверяет распознавание номера дня и категории слоя по названию папки KML."""
    assert detect_day_and_category("День 3 - Высокие Татры") == (3, "attraction")
    assert detect_day_and_category("2 день: Развлечения и термы") == (2, "entertainment")
    assert detect_day_and_category("Еда и колыбы по пути") == (0, "meal")
    assert detect_day_and_category("Опционально / Запасной план") == (0, "attraction")
    assert detect_day_and_category("Ночлег и отели") == (0, "hotel")


def test_analyze_place_semantics_categories_and_durations():
    """Проверяет семантический классификатор точек маршрута по ключевым корням RU/SK/EN и <styleUrl>."""
    # Старт / Аэропорт / Машина -> 0 мин
    sem_start = analyze_place_semantics("1.1. [СТАРТ] Аэропорт Братиславы (Letisko BTS)")
    assert sem_start["planned_duration_min"] == 0
    assert sem_start["requires_daylight"] is False
    assert sem_start["layer_category"] == "logistics"

    # Транзит / трасса -> 0 мин (проезд без остановки), световой день, waypoint
    sem_road = analyze_place_semantics(
        "1.3. [ТРАССА 507] Проезд через Пьештяни",
        style_url="#icon-1538-0F9D58",
    )
    assert sem_road["planned_duration_min"] == 0
    assert sem_road["requires_daylight"] is True
    assert sem_road["layer_category"] == "waypoint"
    assert sem_road["transport_mode"] == "pass_through"

    # Парковка -> 0 мин, без требования светового дня
    sem_park = analyze_place_semantics(
        "Бесплатная парковка Parkovisko",
        style_url="#icon-1644-0288D1",
    )
    assert sem_park["planned_duration_min"] == 0
    assert sem_park["requires_daylight"] is False
    assert sem_park["layer_category"] == "parking"

    # Фото-стоп / смотровая / виадук -> 20 мин, световой день
    sem_view = analyze_place_semantics(
        "Смотровая площадка и Чмарошский виадук",
        style_url="#icon-1535-FFEA00",
    )
    assert sem_view["planned_duration_min"] == 20
    assert sem_view["requires_daylight"] is True
    assert sem_view["layer_category"] == "viewpoint"

    # Перекус / сыроварня -> 35 мин, snack, не требует светового дня
    sem_food = analyze_place_semantics(
        "Перекус в Salaš Kľak (сыр korbáčiky)",
        style_url="#icon-1567-F57C00",
    )
    assert sem_food["planned_duration_min"] == 35
    assert sem_food["layer_category"] == "snack"
    assert sem_food["requires_daylight"] is False

    # Ужин и ночевка -> 60 мин (ужин) и 0 мин (ночевка), не требуют светового дня
    sem_dinner = analyze_place_semantics(
        "Ужин в Попраде — Minipivovar",
        style_url="#icon-1577-E65100",
    )
    assert sem_dinner["planned_duration_min"] == 60
    assert sem_dinner["layer_category"] == "meal"
    assert sem_dinner["requires_daylight"] is False

    sem_sleep = analyze_place_semantics(
        "Ночевка в Кошице (Отель)",
        style_url="#icon-1602-795548",
    )
    assert sem_sleep["planned_duration_min"] == 0
    assert sem_sleep["layer_category"] == "hotel"
    assert sem_sleep["requires_daylight"] is False

    # Опциональная точка -> is_optional=True, сохраняет истинный слой attraction
    sem_opt = analyze_place_semantics("2.9. [ОПЦ] Деревня Влколинец")
    assert sem_opt["layer_category"] == "attraction"
    assert sem_opt["is_optional"] is True
    assert sem_opt["is_active_in_route"] is False

    # Крупная локация (замок) -> 60 мин, световой день, без выдуманного рейтинга/цены
    sem_castle = analyze_place_semantics("Оравский Град (Oravský hrad)")
    assert sem_castle["planned_duration_min"] == 60
    assert sem_castle["requires_daylight"] is True
    assert sem_castle["rating"] is None
    assert sem_castle["price_level"] is None

    # Гравитационная аномалия (бесплатная лесная дорога) НЕ получает фейковую цену замка Бойнице
    sem_anom = analyze_place_semantics(
        "2.1в. [ОПЦ] Zliechovská anomália (Гравитационная аномалия)",
        "Выезд из Бойнице через Nitrianske Rudno и Valaská Belá - оптическая гравитационная аномалия",
    )
    assert sem_anom["layer_category"] == "viewpoint"
    assert sem_anom["rating"] is None
    assert sem_anom["reviews_count"] is None
    assert sem_anom["price_level"] is None

    # Торговый центр / супермаркет -> слой shopping ("Покупки")
    sem_shop = analyze_place_semantics(
        "8.5. [ОПЦИЯ ЗА СЫРАМИ] ТЦ Avion Shopping Park (Kaufland по пути в аэропорт)"
    )
    assert sem_shop["layer_category"] == "shopping"
    assert sem_shop["planned_duration_min"] == 45


def test_import_kml_parking_walk_chain_and_branches():
    """Проверяет связку Парковка (driving) -> Пешком -> Замок (walking), Аэропорт -> EDENcars (walking) и ветки ОПЦ 1 vs ОПЦ 2."""
    trip_dir = get_trip_dir("slovakia-2026")
    branch_kml = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Словакия 2026</name>
    <Folder>
      <name>День 1 - Замки и горы</name>
      <Placemark>
        <name>1.1. [СТАРТ] Аэропорт Братиславы (Letisko BTS)</name>
        <styleUrl>#icon-1504-0288D1</styleUrl>
        <Point><coordinates>17.2127,48.1702,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>1.1a. [МАШИНА] EDENcars</name>
        <styleUrl>#icon-1741-0288D1</styleUrl>
        <Point><coordinates>17.2130,48.1705,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>1.9а. [ПАРКОВКА] Замок Бойнице</name>
        <styleUrl>#icon-1644-0288D1</styleUrl>
        <Point><coordinates>18.5770,48.7795,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>1.9б. [ПАРК / ДВОР] Замок Бойнице</name>
        <styleUrl>#icon-1598-9C27B0</styleUrl>
        <description><![CDATA[<a href="https://bojnicecastle.sk">Официальный сайт</a><br/>Красивый замок Вход 15 €.]]></description>
        <Point><coordinates>18.5775,48.7799,0</coordinates></Point>
      </Placemark>
    </Folder>
    <Folder>
      <name>День 2 - Злихов и Долны Кубин</name>
      <Placemark>
        <name>2.5а. [ОПЦ 1 / ТРАССА 517] Поворот на Пovažска-Бистрицу</name>
        <styleUrl>#icon-1538-0F9D58</styleUrl>
        <Point><coordinates>18.4500,49.1150,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>2.5в. [ОПЦ 1 / ПРОГУЛКА] Манинское ущелье</name>
        <styleUrl>#icon-1596-0F9D58</styleUrl>
        <Point><coordinates>18.5060,49.1390,0</coordinates></Point>
      </Placemark>
      <Placemark>
        <name>2.6. [ОПЦ 2 / ПРОГУЛКА] Озеро в Раецке-Теплице</name>
        <styleUrl>#icon-1598-9C27B0</styleUrl>
        <Point><coordinates>18.6810,49.1270,0</coordinates></Point>
      </Placemark>
    </Folder>
  </Document>
</kml>"""
    with create_session_for_trip("slovakia-2026") as db:
        demo = Place(
            slug="d1_cicmany_village",
            name="Деревня Чичманы (Čičmany)",
            lat=48.9565,
            lng=18.5169,
            day_number=1,
            sort_order=2,
            layer_category="attraction",
        )
        db.add(demo)
        db.commit()

        stats1 = import_kml_to_trip(db, trip_dir, branch_kml.encode("utf-8"), "Марина")
        assert stats1 == {"created": 7, "updated": 0, "total_parsed": 7}

        # Старт (1.1) и EDENcars (1.1a): оба активны, а к EDENcars идем пешком (walking)
        start_pt = db.query(Place).filter(Place.name.contains("Аэропорт Братиславы")).first()
        car_subpt = db.query(Place).filter(Place.name.contains("EDENcars")).first()
        assert start_pt is not None and start_pt.is_active_in_route is True
        assert car_subpt is not None and car_subpt.is_active_in_route is True
        assert car_subpt.transport_mode == "walking"

        # Связка Парковка (1.9а) -> Пешком -> Замок Бойнице (1.9б)
        castle_park = db.query(Place).filter(Place.name == "1.9а. [ПАРКОВКА] Замок Бойнице").first()
        castle_main = db.query(Place).filter(Place.name == "1.9б. [ПАРК / ДВОР] Замок Бойнице").first()
        assert castle_park is not None and castle_park.is_active_in_route is True
        assert castle_park.transport_mode == "driving"
        assert castle_main is not None and castle_main.is_active_in_route is True
        assert castle_main.transport_mode == "walking"
        assert castle_main.linked_place_id == castle_park.id
        # Без ИИ-проверки рейтинг не выдумывается, а явная цена из KML ("Вход 15 €") форматируется на 1 взрослого человека
        assert castle_main.rating is None
        assert castle_main.price_level == "Вход 15 € / чел."

        # Ветка альтернатив Дня 2: ОПЦ 1 (2.5а и 2.5в) ВКЛЮЧЕНА по умолчанию, ОПЦ 2 (2.6) ВЫКЛЮЧЕНА по умолчанию
        opt1_road = db.query(Place).filter(Place.name.contains("2.5а")).first()
        opt1_gorge = db.query(Place).filter(Place.name.contains("2.5в")).first()
        opt2_lake = db.query(Place).filter(Place.name.contains("2.6")).first()
        assert opt1_road is not None and opt1_road.branch_option == 1 and opt1_road.is_active_in_route is True
        assert opt1_gorge is not None and opt1_gorge.branch_option == 1 and opt1_gorge.is_active_in_route is True
        assert opt2_lake is not None and opt2_lake.branch_option == 2 and opt2_lake.is_active_in_route is False
        assert opt1_road.branch_group == opt2_lake.branch_group

        # Повторный импорт не затирает пользовательский отзыв и перенос
        castle_main.status = "postponed"
        castle_main.day_number = 4
        castle_main.user_review = "Потрясающий замок!"
        db.commit()

        stats2 = import_kml_to_trip(db, trip_dir, branch_kml.encode("utf-8"), "Дима")
        assert stats2 == {"created": 0, "updated": 7, "total_parsed": 7}

        db.refresh(castle_main)
        assert castle_main.day_number == 4
        assert castle_main.user_review == "Потрясающий замок!"
        assert castle_main.updated_by == "Дима"


async def test_batch_ai_enrichment_and_price_per_person(monkeypatch):
    """Проверяет пакетное ИИ-обогащение (`enrich_places_batch_with_ai`) и форматирование цен на 1 человека."""
    from app.services.gemini_agent import AIResponse
    from app.services.place_metadata import enrich_places_batch_with_ai, format_price_per_person

    assert format_price_per_person("12 €", "attraction") == "Вход: 12 € / чел."
    assert format_price_per_person("14–18 €", "meal") == "Чек: 14–18 € / чел."
    assert format_price_per_person("Бесплатно", "viewpoint") == "Бесплатно"

    trip_dir = get_trip_dir("slovakia-2026")
    with create_session_for_trip("slovakia-2026") as db:
        p1 = Place(
            slug="d2_anom",
            name="2.1в. [ОПЦ] Zliechovská anomália (Гравитационная аномалия)",
            lat=48.8878,
            lng=18.4368,
            day_number=2,
            sort_order=1,
            layer_category="attraction",
        )
        p2 = Place(
            slug="d2_bojnice",
            name="1.9б. Замок Бойнице (Bojnický zámok)",
            lat=48.7799,
            lng=18.5775,
            day_number=2,
            sort_order=2,
            layer_category="attraction",
        )
        db.add_all([p1, p2])
        db.commit()

        async def _fake_ai(*args, **kwargs):
            _ = (args, kwargs)
            return AIResponse(
                text=f"""```json
[
  {{
    "id": {p1.id},
    "layer_category": "viewpoint",
    "rating": 4.4,
    "reviews_count": 85,
    "price_per_person": "Бесплатно",
    "recommended_duration_min": 15
  }},
  {{
    "id": {p2.id},
    "layer_category": "attraction",
    "rating": 4.8,
    "reviews_count": 14500,
    "price_per_person": "15 €",
    "recommended_duration_min": 90
  }}
]
```""",
                model_used="gemini-2.5-flash",
                is_error=False,
            )

        monkeypatch.setattr("app.services.place_metadata.ask_ai_navigator_with_meta", _fake_ai)

        res = await enrich_places_batch_with_ai(db, trip_dir, day_number=2, force_refresh=True)
        assert res["processed_count"] >= 2
        assert res["updated_count"] == 2
        assert res["model_used"] == "gemini-2.5-flash"

        db.refresh(p1)
        db.refresh(p2)
        assert p1.layer_category == "viewpoint"
        assert p1.price_level == "Бесплатно"
        assert p1.rating == 4.4
        assert p1.reviews_count == 85
        assert p1.metadata_verified_at is not None

        assert p2.layer_category == "attraction"
        assert p2.price_level == "Вход: 15 € / чел."
        assert p2.rating == 4.8
        assert p2.reviews_count == 14500
        assert p2.metadata_verified_at is not None

