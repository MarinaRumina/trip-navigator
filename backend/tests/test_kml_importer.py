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
    assert detect_day_and_category("День 3 - Высокие Татры") == (3, "main")
    assert detect_day_and_category("2 день: Развлечения и термы") == (2, "entertainment")
    assert detect_day_and_category("Еда и колыбы по пути") == (0, "food")
    assert detect_day_and_category("Опционально / Запасной план") == (0, "optional")
    assert detect_day_and_category("Ночлег и отели") == (0, "hotel")


def test_analyze_place_semantics_categories_and_durations():
    """Проверяет семантический классификатор точек маршрута по ключевым корням RU/SK/EN."""
    # Старт / Аэропорт / Машина -> 0 мин
    sem_start = analyze_place_semantics("1.1. [СТАРТ] Аэропорт Братиславы (Letisko BTS)")
    assert sem_start["planned_duration_min"] == 0
    assert sem_start["requires_daylight"] is False

    # Транзит / трасса -> 5 мин, световой день
    sem_road = analyze_place_semantics("1.3. [ТРАССА 507] Проезд через Пьештяни")
    assert sem_road["planned_duration_min"] == 5
    assert sem_road["requires_daylight"] is True

    # Парковка -> 0 мин, без требования светового дня
    sem_park = analyze_place_semantics("Бесплатная парковка Parkovisko")
    assert sem_park["planned_duration_min"] == 0
    assert sem_park["requires_daylight"] is False

    # Фото-стоп / смотровая / виадук -> 20 мин, световой день
    sem_view = analyze_place_semantics("Смотровая площадка и Чмарошский виадук")
    assert sem_view["planned_duration_min"] == 20
    assert sem_view["requires_daylight"] is True

    # Еда / колыба / перекус -> 45 мин, food, не требует светового дня
    sem_food = analyze_place_semantics("Перекус в Salaš Kľak (сыр korbáčiky)")
    assert sem_food["planned_duration_min"] == 45
    assert sem_food["layer_category"] == "food"
    assert sem_food["requires_daylight"] is False

    # Ужин и ночевка -> 60 мин (ужин) и 0 мин (ночевка), не требуют светового дня
    sem_dinner = analyze_place_semantics("Ужин в Попраде — Minipivovar")
    assert sem_dinner["planned_duration_min"] == 60
    assert sem_dinner["requires_daylight"] is False

    sem_sleep = analyze_place_semantics("Ночевка в Кошице (Отель)")
    assert sem_sleep["planned_duration_min"] == 0
    assert sem_sleep["layer_category"] == "hotel"
    assert sem_sleep["requires_daylight"] is False

    # Опциональная точка -> optional, is_active_in_route=False
    sem_opt = analyze_place_semantics("2.9. [ОПЦ] Деревня Влколинец")
    assert sem_opt["layer_category"] == "optional"
    assert sem_opt["is_active_in_route"] is False

    # Крупная локация (замок) -> 60 мин, световой день
    sem_castle = analyze_place_semantics("Оравский Град (Oravský hrad)")
    assert sem_castle["planned_duration_min"] == 60
    assert sem_castle["requires_daylight"] is True


def test_import_kml_deduplicates_subpoints_and_parkings():
    """Проверяет деактивацию буквенных подпунктов (1.1a, 1.9а парковка) и сохранение главного объекта (1.9б)."""
    trip_dir = get_trip_dir("slovakia-2026")
    with create_session_for_trip("slovakia-2026") as db:
        demo = Place(
            slug="d1_cicmany_village",
            name="Деревня Чичманы (Čičmany)",
            lat=48.9565,
            lng=18.5169,
            day_number=1,
            sort_order=2,
            layer_category="main",
        )
        db.add(demo)
        db.commit()

        stats1 = import_kml_to_trip(db, trip_dir, SAMPLE_KML.encode("utf-8"), "Марина")
        assert stats1 == {"created": 7, "updated": 0, "total_parsed": 7}

        # Старт (1.1) имеет 0 мин и активен, а его подпункт 1.1a деактивирован
        start_pt = (
            db.query(Place)
            .filter(Place.name.contains("Аэропорт Братиславы"))
            .first()
        )
        car_subpt = db.query(Place).filter(Place.name.contains("EDENcars")).first()
        assert start_pt is not None and start_pt.planned_duration_min == 0
        assert start_pt.is_active_in_route is True
        assert car_subpt is not None and car_subpt.is_active_in_route is False

        # Из пары 1.9а (Парковка) и 1.9б (Замок Бойнице) активен только сам замок 1.9б (60 мин)
        castle_park = (
            db.query(Place)
            .filter(Place.name == "1.9а. [ПАРКОВКА] Замок Бойнице")
            .first()
        )
        castle_main = (
            db.query(Place)
            .filter(Place.name == "1.9б. [ПАРК / ДВОР] Замок Бойнице")
            .first()
        )
        assert castle_park is not None and castle_park.is_active_in_route is False
        assert castle_main is not None and castle_main.is_active_in_route is True
        assert castle_main.planned_duration_min == 60

        # Пользователь перенес точку на День 4 и оставил отзыв — повторный импорт не должен затереть это
        castle_main.status = "postponed"
        castle_main.day_number = 4
        castle_main.user_review = "Потрясающий замок!"
        db.commit()

        stats2 = import_kml_to_trip(db, trip_dir, SAMPLE_KML.encode("utf-8"), "Дима")
        assert stats2 == {"created": 0, "updated": 7, "total_parsed": 7}

        db.refresh(castle_main)
        assert castle_main.day_number == 4
        assert castle_main.user_review == "Потрясающий замок!"
        assert castle_main.updated_by == "Дима"
