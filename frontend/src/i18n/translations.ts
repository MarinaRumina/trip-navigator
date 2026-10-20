/**
 * Модуль локализации (i18n) для поддержки русского языка (`ltr`) и иврита (`rtl`).
 * Обеспечивает мгновенное переключение направления интерфейса (`dir="ltr"` / `dir="rtl"`)
 * и переводы всех ключевых элементов навигатора TripPilot.
 */
import { SupportedLocale } from "../types";

export interface TranslationDictionary {
  appTitle: string;
  allDays: string;
  dayPrefix: string;
  nearMe: string;
  saveParking: string;
  walkToCar: string;
  importKml: string;
  newTrip: string;
  aiCoPilot: string;
  statsReport: string;
  layerMain: string;
  layerOptional: string;
  layerEntertainment: string;
  layerFood: string;
  layerHotel: string;
  dimPrimaryRoute: string;
  fixGpsPosition: string;
  tryInRoute: string;
  showSkipped: string;
  findEveningHotel: string;
  unplannedStopsBanner: string;
  tabGuide: string;
  tabReviews: string;
  tabExpenses: string;
  generateGeminiGuide: string;
  enrichGeminiGuide: string;
  editManually: string;
  listenAudioGuide: string;
  forceKeep: string;
  skipPlace: string;
  postponePlace: string;
  addUnplannedStop: string;
  driveHereNow: string;
}

export const TRANSLATIONS: Record<SupportedLocale, TranslationDictionary> = {
  ru: {
    appTitle: "TripPilot",
    allDays: "Все дни",
    dayPrefix: "День",
    nearMe: "Рядом со мной",
    saveParking: "📌 Где мы припарковались",
    walkToCar: "🚶 Пешком к машине",
    importKml: "Импорт KML",
    newTrip: "Новая поездка",
    aiCoPilot: "ИИ-Штурман",
    statsReport: "Отчет",
    layerMain: "🏰 Основной план",
    layerOptional: "🌿 Опционально",
    layerEntertainment: "🧀 Развлечения / Мастер-классы",
    layerFood: "🥟 Еда и перекусы",
    layerHotel: "🛏️ Ночлег",
    dimPrimaryRoute: "Приглушить основной план (40%)",
    fixGpsPosition: "🎯 Поправить геопозицию",
    tryInRoute: "Примерить в маршрут",
    showSkipped: "Показать пропущенные (Skipped)",
    findEveningHotel: "🛏️ Поиск ночлега на вечер",
    unplannedStopsBanner: "📍 Замечены незапланированные остановки",
    tabGuide: "📖 Гид",
    tabReviews: "⭐ Впечатления и Тайминг",
    tabExpenses: "💶 Расходы",
    generateGeminiGuide: "✨ Сгенерировать живой гид через Gemini",
    enrichGeminiGuide: "✨ Дополнить через Gemini",
    editManually: "✏️ Редактировать вручную",
    listenAudioGuide: "🔊 Слушать рассказ",
    forceKeep: "Всё равно едем",
    skipPlace: "Пропускаем",
    postponePlace: "Переносим",
    addUnplannedStop: "+ Добавить в маршрут (Unplanned)",
    driveHereNow: "🚗 Сразу поехать сюда (Waze / Google Maps)",
  },
  he: {
    appTitle: "TripPilot",
    allDays: "כל הימים",
    dayPrefix: "יום",
    nearMe: "קרוב אליי",
    saveParking: "📌 איפה חנינו",
    walkToCar: "🚶 הליכה לרכב",
    importKml: "ייבוא KML",
    newTrip: "טיול חדש",
    aiCoPilot: "נווט AI",
    statsReport: "דוח טיול",
    layerMain: "🏰 מסלול ראשי",
    layerOptional: "🌿 אופציונלי",
    layerEntertainment: "🧀 אטרקציות וסדנאות",
    layerFood: "🥟 אוכל ומסעדות",
    layerHotel: "🛏️ לינה",
    dimPrimaryRoute: "עמעום מסלול ראשי (40%)",
    fixGpsPosition: "🎯 תיקון מיקום GPS",
    tryInRoute: "נסה במסלול (What-If)",
    showSkipped: "הצג מקומות שדולגו (Skipped)",
    findEveningHotel: "🛏️ חיפוש מלון לערב",
    unplannedStopsBanner: "📍 זוהו עצירות לא מתוכננות",
    tabGuide: "📖 מדריך",
    tabReviews: "⭐ חוויות וזמנים",
    tabExpenses: "💶 הוצאות",
    generateGeminiGuide: "✨ צור מדריך חי עם Gemini",
    enrichGeminiGuide: "✨ הרחב עם Gemini",
    editManually: "✏️ עריכה ידנית",
    listenAudioGuide: "🔊 האזן לסיפור",
    forceKeep: "נוסעים בכל זאת",
    skipPlace: "מדלגים",
    postponePlace: "דוחים ליום אחר",
    addUnplannedStop: "+ הוסף למסלול (Unplanned)",
    driveHereNow: "🚗 סע לכאן עכשיו (Waze / Google Maps)",
  },
};

/**
 * Возвращает направление текста (`ltr` или `rtl`) для выбранной локали.
 *
 * @param locale Код языка (`"ru"` или `"he"`).
 * @returns Строка `"ltr"` для русского и `"rtl"` для иврита.
 */
export function getDirectionForLocale(locale: SupportedLocale): "ltr" | "rtl" {
  return locale === "he" ? "rtl" : "ltr";
}
