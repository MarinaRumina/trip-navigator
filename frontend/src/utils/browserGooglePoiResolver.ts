/**
 * Клиентский резолвер деталей нативного POI через уже загруженный в браузере `window.google.maps.places`.
 *
 * Зачем нужен:
 * Если серверный ключ `GOOGLE_MAPS_SERVER_API_KEY` ограничен по IP продакшен-сервера и отклоняет запросы
 * с локальной машины разработчика (`HTTP 403`), браузерный ключ карты уже авторизован для текущего домена / `localhost`
 * и мгновенно отдает название, адрес, часы работы (включая окна сиесты), рейтинг и ссылки объекта.
 */
import { NativeMapPoiDetails, PlaceCategoryCode } from "../types/cityMode";

const DAY_IDX_TO_CODE: Record<number, string> = {
  0: "sun",
  1: "mon",
  2: "tue",
  3: "wed",
  4: "thu",
  5: "fri",
  6: "sat",
};

const ALL_WEEKDAY_CODES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

/** Сопоставляет массив `types` из Google Places с категорией TripPilot v2. */
export function inferCategoryFromGoogleTypes(
  typesList: string[] | undefined | null
): PlaceCategoryCode {
  const tset = new Set((typesList || []).map((t) => String(t).toLowerCase()));
  if (
    ["lodging", "hotel", "hostel", "guest_house", "resort_hotel"].some((k) =>
      tset.has(k)
    )
  ) {
    return "accommodation";
  }
  if (
    ["cafe", "bakery", "ice_cream_shop", "coffee_shop", "bar"].some((k) =>
      tset.has(k)
    )
  ) {
    return "food_snack";
  }
  if (
    ["restaurant", "meal_takeaway", "meal_delivery", "food"].some((k) =>
      tset.has(k)
    )
  ) {
    return "food_meal";
  }
  if (
    [
      "train_station",
      "subway_station",
      "transit_station",
      "bus_station",
      "airport",
      "ferry_terminal",
      "light_rail_station",
      "parking",
    ].some((k) => tset.has(k))
  ) {
    return "transport";
  }
  if (
    [
      "shopping_mall",
      "store",
      "clothing_store",
      "supermarket",
      "market",
      "book_store",
    ].some((k) => tset.has(k))
  ) {
    return "shopping";
  }
  if (
    [
      "amusement_park",
      "night_club",
      "movie_theater",
      "spa",
      "performing_arts_theater",
    ].some((k) => tset.has(k))
  ) {
    return "entertainment";
  }
  return "sight";
}

function pad2(n: number): string {
  return String(Math.max(0, Math.min(59, Math.trunc(n || 0)))).padStart(2, "0");
}

function buildWeeklyHoursFromJsPeriods(
  periods: any[] | undefined | null
): {
  weekly_hours: Record<string, Array<{ open_time: string; close_time: string }>>;
  closed_weekdays: string[];
} | null {
  if (!Array.isArray(periods) || periods.length === 0) return null;
  const weekly: Record<
    string,
    Array<{ open_time: string; close_time: string }>
  > = {};
  ALL_WEEKDAY_CODES.forEach((d) => {
    weekly[d] = [];
  });

  for (const p of periods) {
    const openObj = p?.open;
    if (!openObj || typeof openObj.day !== "number") continue;
    const closeObj = p?.close;
    const openHour = openObj.hour ?? openObj.hours ?? 0;
    const openMin = openObj.minute ?? openObj.minutes ?? 0;

    if (!closeObj && openHour === 0 && openMin === 0) {
      ALL_WEEKDAY_CODES.forEach((d) => {
        weekly[d] = [{ open_time: "00:00", close_time: "23:59" }];
      });
      return { weekly_hours: weekly, closed_weekdays: [] };
    }

    const dayCode = DAY_IDX_TO_CODE[openObj.day];
    if (!dayCode) continue;
    const openTime = `${String(Math.min(23, Math.max(0, openHour))).padStart(
      2,
      "0"
    )}:${pad2(openMin)}`;

    let closeTime = "23:59";
    if (closeObj) {
      const closeDay =
        typeof closeObj.day === "number" ? closeObj.day : openObj.day;
      if (closeDay === openObj.day) {
        const cHour = closeObj.hour ?? closeObj.hours ?? 23;
        const cMin = closeObj.minute ?? closeObj.minutes ?? 59;
        closeTime = `${String(Math.min(23, Math.max(0, cHour))).padStart(
          2,
          "0"
        )}:${pad2(cMin)}`;
      }
    }
    weekly[dayCode].push({ open_time: openTime, close_time: closeTime });
  }

  ALL_WEEKDAY_CODES.forEach((d) => {
    weekly[d].sort((a, b) => a.open_time.localeCompare(b.open_time));
  });
  const closed = ALL_WEEKDAY_CODES.filter((d) => weekly[d].length === 0);
  return { weekly_hours: weekly, closed_weekdays: closed };
}

/**
 * Запрашивает детали места по `googlePlaceId` через браузерный SDK `window.google.maps.places`
 * (сначала современный класс `Place.fetchFields`, затем резерв `PlacesService.getDetails`).
 */
export async function fetchNativePoiViaBrowserGoogleSdk(
  googlePlaceId: string,
  fallbackCoords?: { lat: number; lng: number } | null
): Promise<NativeMapPoiDetails | null> {
  if (typeof window === "undefined" || !window.google?.maps) {
    return null;
  }
  const gmaps = window.google.maps;

  let placesLib: any = gmaps.places;
  if (!placesLib && typeof gmaps.importLibrary === "function") {
    try {
      placesLib = await gmaps.importLibrary("places");
    } catch {
      placesLib = null;
    }
  }
  if (!placesLib) return null;

  // 1. Современный API Google Maps JS: new Place({ id }).fetchFields(...)
  if (typeof placesLib.Place === "function") {
    try {
      const placeObj = new placesLib.Place({ id: googlePlaceId });
      if (typeof placeObj.fetchFields === "function") {
        await placeObj.fetchFields({
          fields: [
            "displayName",
            "formattedAddress",
            "location",
            "types",
            "rating",
            "userRatingCount",
            "regularOpeningHours",
            "websiteURI",
            "googleMapsURI",
            "editorialSummary",
          ],
        });
        const nameVal = String(placeObj.displayName || "").trim();
        if (nameVal) {
          const loc = placeObj.location;
          const lat =
            typeof loc?.lat === "function"
              ? loc.lat()
              : typeof loc?.lat === "number"
              ? loc.lat
              : fallbackCoords?.lat ?? null;
          const lng =
            typeof loc?.lng === "function"
              ? loc.lng()
              : typeof loc?.lng === "number"
              ? loc.lng
              : fallbackCoords?.lng ?? null;
          const regH = placeObj.regularOpeningHours;
          const parsedHours = buildWeeklyHoursFromJsPeriods(regH?.periods);
          let openNow: boolean | null = null;
          if (typeof placeObj.isOpen === "function") {
            try {
              const isOp = await placeObj.isOpen();
              if (typeof isOp === "boolean") openNow = isOp;
            } catch {
              /* optional */
            }
          }
          const typesArr: string[] = Array.isArray(placeObj.types)
            ? placeObj.types
            : [];
          return {
            google_place_id: googlePlaceId,
            name: nameVal,
            address: placeObj.formattedAddress || null,
            lat,
            lng,
            official_website: placeObj.websiteURI || null,
            google_maps_url:
              placeObj.googleMapsURI ||
              `https://www.google.com/maps/place/?q=place_id:${googlePlaceId}`,
            rating:
              typeof placeObj.rating === "number"
                ? Number(placeObj.rating.toFixed(1))
                : null,
            user_rating_count:
              typeof placeObj.userRatingCount === "number"
                ? placeObj.userRatingCount
                : null,
            open_now: openNow,
            weekday_descriptions: Array.isArray(regH?.weekdayDescriptions)
              ? regH.weekdayDescriptions
              : [],
            editorial_summary: placeObj.editorialSummary || null,
            logistics: parsedHours
              ? {
                  ...parsedHours,
                  official_ticket_url: placeObj.websiteURI || null,
                }
              : null,
            types: typesArr,
            suggested_category: inferCategoryFromGoogleTypes(typesArr),
            data_source: "browser_google_sdk",
            existing_place_id: null,
          };
        }
      }
    } catch {
      /* переход на классический PlacesService */
    }
  }

  // 2. Классический резерв: PlacesService.getDetails
  if (typeof placesLib.PlacesService === "function") {
    return new Promise<NativeMapPoiDetails | null>((resolve) => {
      try {
        const dummyDiv = document.createElement("div");
        const svc = new placesLib.PlacesService(dummyDiv);
        svc.getDetails(
          {
            placeId: googlePlaceId,
            fields: [
              "name",
              "formatted_address",
              "geometry",
              "types",
              "rating",
              "user_ratings_total",
              "opening_hours",
              "website",
              "url",
            ],
          },
          (res: any, status: any) => {
            const okStatus = placesLib.PlacesServiceStatus?.OK || "OK";
            if (status !== okStatus || !res?.name) {
              resolve(null);
              return;
            }
            const gLoc = res.geometry?.location;
            const lat =
              typeof gLoc?.lat === "function"
                ? gLoc.lat()
                : fallbackCoords?.lat ?? null;
            const lng =
              typeof gLoc?.lng === "function"
                ? gLoc.lng()
                : fallbackCoords?.lng ?? null;
            const oh = res.opening_hours;
            const parsedHours = buildWeeklyHoursFromJsPeriods(oh?.periods);
            let openNow: boolean | null = null;
            if (typeof oh?.isOpen === "function") {
              try {
                const v = oh.isOpen();
                if (typeof v === "boolean") openNow = v;
              } catch {
                /* ignore */
              }
            } else if (typeof oh?.open_now === "boolean") {
              openNow = oh.open_now;
            }
            const typesArr: string[] = Array.isArray(res.types)
              ? res.types
              : [];
            resolve({
              google_place_id: googlePlaceId,
              name: String(res.name).trim(),
              address: res.formatted_address || null,
              lat,
              lng,
              official_website: res.website || null,
              google_maps_url:
                res.url ||
                `https://www.google.com/maps/place/?q=place_id:${googlePlaceId}`,
              rating:
                typeof res.rating === "number"
                  ? Number(res.rating.toFixed(1))
                  : null,
              user_rating_count:
                typeof res.user_ratings_total === "number"
                  ? res.user_ratings_total
                  : null,
              open_now: openNow,
              weekday_descriptions: Array.isArray(oh?.weekday_text)
                ? oh.weekday_text
                : [],
              editorial_summary: null,
              logistics: parsedHours
                ? {
                    ...parsedHours,
                    official_ticket_url: res.website || null,
                  }
                : null,
              types: typesArr,
              suggested_category: inferCategoryFromGoogleTypes(typesArr),
              data_source: "browser_google_sdk",
              existing_place_id: null,
            });
          }
        );
      } catch {
        resolve(null);
      }
    });
  }

  return null;
}
