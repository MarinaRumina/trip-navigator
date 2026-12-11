/**
 * Единая карточка места `PlaceDetailSheet` для городского режима TripPilot 2.0.
 *
 * Открывается поверх панели/шторки без размонтирования карты (`0` лишних `Map Load`) и обеспечивает
 * строгую изоляцию 4 блоков данных:
 * 1) Мультивыбор категорий (`categories` + главная) и неприкосновенные `Мои заметки` (`user_notes`);
 * 2) Расписание, `last_entry_offset_min`, цены и ограничения (`logistics`) с визуальными замками `locked_fields`
 *    и возможностью разблокировать поле (`unlock_fields`);
 * 3) Принудительное ИИ-обогащение (`POST /places/{id}/enrich`) для ЛЮБОЙ точки (включая `via` и транспорт):
 *    «Проверить расписание и ограничения» и «Загрузить историю и советы»;
 * 4) Блоки `Шпаргалка` (`ai_practical_tips`), `История гида` (`ai_story` с TTS-озвучкой) и офлайн `TicketVaultBlock`.
 */
import React, { useEffect, useState } from "react";
import {
  BookOpen,
  Clock,
  Loader2,
  Lock,
  RefreshCw,
  Save,
  Sparkles,
  Square,
  Star,
  Trash2,
  Unlock,
  Volume2,
  X,
} from "lucide-react";
import { useSpeechGuide } from "../../hooks/useSpeechGuide";
import { forceEnrichCityPlace, patchCityPlace } from "../../services/cityModeApi";
import { Place } from "../../types";
import { PlaceCategoryCode } from "../../types/cityMode";
import { extractPlaceCategories } from "../../utils/cityLayerFilters";
import {
  ALL_CITY_CATEGORY_CODES,
  CITY_CATEGORIES_META,
  CategorySvgIcon,
} from "../map/CategoryIconBadge";
import { TicketVaultBlock } from "./TicketVaultBlock";

export interface PlaceDetailSheetProps {
  tripSlug: string;
  place: Place | null;
  baseCurrency?: string;
  activeDayNumber?: number;
  scheduledDays?: number[];
  onClose: () => void;
  onPlaceUpdated: (updated: Place) => void;
  onRemoveFromActiveDay?: (place: Place) => Promise<void>;
  onSoftDeletePlace?: (place: Place) => Promise<void>;
  onTimelineRefreshNeeded: () => Promise<void>;
  onNotify: (msg: string) => void;
}

/**
 * Рендерит выдвижную карточку места поверх боковой панели без сброса состояния карты.
 */
export const PlaceDetailSheet: React.FC<PlaceDetailSheetProps> = ({
  tripSlug,
  place,
  baseCurrency = "EUR",
  activeDayNumber = 1,
  scheduledDays = [],
  onClose,
  onPlaceUpdated,
  onRemoveFromActiveDay,
  onSoftDeletePlace,
  onTimelineRefreshNeeded,
  onNotify,
}) => {
  const speech = useSpeechGuide();
  const [notesDraft, setNotesDraft] = useState("");
  const [selectedCats, setSelectedCats] = useState<PlaceCategoryCode[]>(["sight"]);
  const [primaryCat, setPrimaryCat] = useState<PlaceCategoryCode>("sight");
  const [lastEntryOffset, setLastEntryOffset] = useState<number>(0);
  const [adultPrice, setAdultPrice] = useState<string>("");
  const [closedWeekdaysStr, setClosedWeekdaysStr] = useState<string>("");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  useEffect(() => {
    setConfirmDeleteOpen(false);
    if (!place) return;
    setNotesDraft(place.user_notes || "");
    const cats = extractPlaceCategories(place);
    setSelectedCats(cats);
    setPrimaryCat(cats[0] || "sight");
    setLastEntryOffset(place.logistics?.last_entry_offset_min ?? 0);
    setAdultPrice(place.logistics?.adult_ticket_price || "");
    setClosedWeekdaysStr((place.logistics?.closed_weekdays || []).join(", "));
  }, [place]);

  if (!place) return null;

  const lockedFields = new Set(place.locked_fields || []);

  const handleToggleCategory = async (cat: PlaceCategoryCode) => {
    let next = selectedCats.includes(cat)
      ? selectedCats.filter((c) => c !== cat)
      : [...selectedCats, cat];
    if (next.length === 0) next = [cat];
    const nextPrimary = next.includes(primaryCat) ? primaryCat : next[0];
    setSelectedCats(next);
    setPrimaryCat(nextPrimary);
    try {
      const updated = await patchCityPlace(tripSlug, place.id, {
        categories: next,
        primary_category: nextPrimary,
      });
      onPlaceUpdated(updated);
      await onTimelineRefreshNeeded();
    } catch (e) {
      onNotify(`Не удалось обновить категории: ${(e as Error).message}`);
    }
  };

  const handleMakePrimary = async (cat: PlaceCategoryCode) => {
    const next = selectedCats.includes(cat) ? selectedCats : [cat, ...selectedCats];
    setSelectedCats(next);
    setPrimaryCat(cat);
    try {
      const updated = await patchCityPlace(tripSlug, place.id, {
        categories: next,
        primary_category: cat,
      });
      onPlaceUpdated(updated);
      await onTimelineRefreshNeeded();
    } catch (e) {
      onNotify(`Не удалось сменить основную категорию: ${(e as Error).message}`);
    }
  };

  const handleSaveUserNotes = async () => {
    setBusyAction("notes");
    try {
      const updated = await patchCityPlace(tripSlug, place.id, {
        user_notes: notesDraft,
      });
      onPlaceUpdated(updated);
      onNotify("Личные заметки сохранены (защищены от перезаписи ИИ)");
    } catch (e) {
      onNotify(`Ошибка сохранения заметок: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveLogistics = async () => {
    setBusyAction("logistics");
    try {
      const closedList = closedWeekdaysStr
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);
      const updated = await patchCityPlace(tripSlug, place.id, {
        logistics: {
          ...(place.logistics || {}),
          last_entry_offset_min: Math.max(0, Number(lastEntryOffset) || 0),
          adult_ticket_price: adultPrice.trim() || null,
          closed_weekdays: closedList,
        },
      });
      onPlaceUpdated(updated);
      await onTimelineRefreshNeeded();
      onNotify("Расписание обновлено и защищено замком от авто-перезаписи");
    } catch (e) {
      onNotify(`Ошибка сохранения логистики: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleUnlockField = async (fieldName: string) => {
    try {
      const updated = await patchCityPlace(tripSlug, place.id, {
        unlock_fields: [fieldName],
      });
      onPlaceUpdated(updated);
      onNotify(`Поле «${fieldName}» разблокировано для обновлений ИИ`);
    } catch (e) {
      onNotify(`Не удалось снять замок: ${(e as Error).message}`);
    }
  };

  const handleForceEnrich = async (mode: "logistics" | "story") => {
    setBusyAction(mode);
    try {
      const updated = await forceEnrichCityPlace(tripSlug, place.id, {
        enrich_logistics: mode === "logistics",
        enrich_practical_tips: mode === "story",
        enrich_story: mode === "story",
        promote_via_to_place: mode === "story",
      });
      onPlaceUpdated(updated);
      await onTimelineRefreshNeeded();
      onNotify(
        mode === "logistics"
          ? "Расписание и путевые ограничения проверены через ИИ"
          : "Шпаргалка и история гида загружены"
      );
    } catch (e) {
      onNotify(`Ошибка ИИ-обогащения: ${(e as Error).message}`);
    } finally {
      setBusyAction(null);
    }
  };

  const fullSpeechText = [place.ai_practical_tips, place.ai_story]
    .filter(Boolean)
    .join("\n\n");

  return (
    <div
      data-testid="place-detail-sheet"
      className="fixed inset-y-0 end-0 z-[1150] w-full max-w-lg bg-card border-s border-border shadow-2xl flex flex-col overflow-hidden"
    >
      {/* Шапка карточки: ТОЛЬКО заголовок места и кнопка закрытия X (без кнопки удаления рядом с крестиком!) */}
      <header
        data-testid="place-detail-header"
        className="px-4 py-3 border-b border-border flex items-start justify-between gap-2 bg-card"
      >
        <div className="min-w-0">
          <h2 className="text-base font-bold text-foreground leading-snug break-words">
            {place.name}
          </h2>
          {place.address && (
            <p className="text-xs text-muted-foreground break-words mt-0.5">
              {place.address}
            </p>
          )}
        </div>
        <button
          type="button"
          data-testid="close-place-detail-btn"
          aria-label="Закрыть карточку места"
          onClick={() => {
            speech.stopSpeech();
            onClose();
          }}
          className="p-1.5 rounded-xl bg-surface hover:bg-muted text-muted-foreground hover:text-foreground shrink-0"
        >
          <X className="w-4 h-4" />
        </button>
      </header>

      <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
        {/* 1. Мультивыбор категорий */}
        <section className="space-y-2">
          <div className="font-bold text-foreground">
            Категории и слои отображения (звездочка — основная)
          </div>
          <div className="flex flex-wrap gap-1.5">
            {ALL_CITY_CATEGORY_CODES.map((cat) => {
              const active = selectedCats.includes(cat);
              const isPrimary = primaryCat === cat;
              return (
                <div
                  key={cat}
                  className={`inline-flex items-center gap-1 px-2 py-1 rounded-full border ${
                    active
                      ? "bg-accent text-accent-foreground border-border"
                      : "bg-surface text-muted-foreground border-border"
                  }`}
                >
                  <button
                    type="button"
                    data-testid={`place-cat-toggle-${cat}`}
                    onClick={() => handleToggleCategory(cat)}
                    className="inline-flex items-center gap-1 font-semibold"
                  >
                    <CategorySvgIcon category={cat} className="w-3 h-3" />
                    <span>{CITY_CATEGORIES_META[cat].labelRu}</span>
                  </button>
                  {active && (
                    <button
                      type="button"
                      title="Сделать главной категорией"
                      onClick={() => handleMakePrimary(cat)}
                      className={isPrimary ? "text-amber-500" : "opacity-50 hover:opacity-100"}
                    >
                      <Star className="w-3 h-3" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </section>

        {/* 2. Неприкосновенные личные заметки user_notes */}
        <section className="p-3 rounded-2xl bg-surface border border-border space-y-2">
          <div className="flex items-center justify-between">
            <span className="font-bold text-foreground">
              Мои заметки (неприкосновенны для ИИ)
            </span>
            <button
              type="button"
              data-testid="save-user-notes-btn"
              disabled={busyAction === "notes"}
              onClick={handleSaveUserNotes}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold"
            >
              <Save className="w-3.5 h-3.5" />
              <span>Сохранить</span>
            </button>
          </div>
          <textarea
            rows={3}
            data-testid="place-user-notes-input"
            value={notesDraft}
            onChange={(e) => setNotesDraft(e.target.value)}
            placeholder="Пароль от двери, какую пиццу заказать, рекомендации друзей..."
            className="w-full bg-card text-foreground border border-border rounded-xl p-2"
          />
        </section>

        {/* 3. Кнопки принудительного ИИ-обогащения для ЛЮБОЙ точки (включая via и транспорт) */}
        <section className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="force-enrich-logistics-btn"
            disabled={busyAction !== null}
            onClick={() => handleForceEnrich("logistics")}
            className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 text-primary ${busyAction === "logistics" ? "animate-spin" : ""}`}
            />
            <span>Проверить расписание и ограничения</span>
          </button>
          <button
            type="button"
            data-testid="force-enrich-story-btn"
            disabled={busyAction !== null}
            onClick={() => handleForceEnrich("story")}
            className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-accent text-accent-foreground font-semibold"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>Загрузить историю и советы</span>
          </button>
        </section>

        {/* 4. Редактор расписания, last_entry и замков locked_fields */}
        <section className="p-3 rounded-2xl bg-surface border border-border space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
              <Clock className="w-3.5 h-3.5 text-primary" />
              <span>Расписание, последний вход и ограничения</span>
            </span>
            <button
              type="button"
              data-testid="save-place-logistics-btn"
              onClick={handleSaveLogistics}
              className="px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold"
            >
              Применить
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="inline-flex items-center gap-1 text-muted-foreground">
                <span>Последний вход за (мин до закр.):</span>
                {lockedFields.has("last_entry_offset_min") && (
                  <button
                    type="button"
                    data-testid="unlock-last-entry-btn"
                    title="Поле защищено замком. Нажмите для разблокировки"
                    onClick={() => handleUnlockField("last_entry_offset_min")}
                    className="text-amber-500 inline-flex items-center gap-0.5"
                  >
                    <Lock className="w-3 h-3" />
                  </button>
                )}
              </span>
              <input
                type="number"
                min={0}
                max={180}
                value={lastEntryOffset}
                onChange={(e) => setLastEntryOffset(Number(e.target.value))}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1.5"
              />
            </label>

            <label className="space-y-1">
              <span className="inline-flex items-center gap-1 text-muted-foreground">
                <span>Цена взрослого билета:</span>
                {lockedFields.has("adult_ticket_price") && (
                  <button
                    type="button"
                    onClick={() => handleUnlockField("adult_ticket_price")}
                    className="text-amber-500"
                  >
                    <Lock className="w-3 h-3" />
                  </button>
                )}
              </span>
              <input
                type="text"
                value={adultPrice}
                onChange={(e) => setAdultPrice(e.target.value)}
                placeholder="Напр. 18 EUR"
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1.5"
              />
            </label>
          </div>

          <label className="block space-y-1">
            <span className="inline-flex items-center gap-1 text-muted-foreground">
              <span>Выходные дни (mon, tue, wed...):</span>
              {lockedFields.has("closed_weekdays") && (
                <button
                  type="button"
                  onClick={() => handleUnlockField("closed_weekdays")}
                  className="text-amber-500"
                >
                  <Unlock className="w-3 h-3" />
                </button>
              )}
            </span>
            <input
              type="text"
              value={closedWeekdaysStr}
              onChange={(e) => setClosedWeekdaysStr(e.target.value)}
              placeholder="tue"
              className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1.5"
            />
          </label>

          {(place.logistics?.access_restrictions || []).length > 0 && (
            <div className="text-[11px] text-amber-500 space-y-0.5">
              {(place.logistics?.access_restrictions || []).map((r, i) => (
                <div key={i}>• {r}</div>
              ))}
            </div>
          )}
        </section>

        {/* 5. Ticket Vault с офлайн-кэшем Cache Storage */}
        <TicketVaultBlock
          tripSlug={tripSlug}
          placeId={place.id}
          defaultCurrency={baseCurrency}
          onTicketsChanged={onTimelineRefreshNeeded}
          onNotify={onNotify}
        />

        {/* 6. Шпаргалка и История гида с озвучкой */}
        {(place.ai_practical_tips || place.ai_story) && (
          <section className="p-3 rounded-2xl bg-surface border border-border space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
                <BookOpen className="w-3.5 h-3.5 text-primary" />
                <span>Шпаргалка и Аудио-гид</span>
              </span>
              {fullSpeechText && (
                <button
                  type="button"
                  data-testid="place-audio-guide-btn"
                  onClick={() =>
                    speech.isPlaying
                      ? speech.stopSpeech()
                      : speech.playText(fullSpeechText)
                  }
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold"
                >
                  {speech.isPlaying ? (
                    <>
                      <Square className="w-3 h-3" />
                      <span>Стоп</span>
                    </>
                  ) : (
                    <>
                      <Volume2 className="w-3.5 h-3.5" />
                      <span>Слушать</span>
                    </>
                  )}
                </button>
              )}
            </div>

            {place.ai_practical_tips && (
              <div
                data-testid="place-practical-tips"
                className="p-2.5 rounded-xl bg-card border border-border text-foreground whitespace-pre-line leading-relaxed"
              >
                {place.ai_practical_tips}
              </div>
            )}

            {place.ai_story && (
              <div
                data-testid="place-ai-story"
                className="text-foreground whitespace-pre-line leading-relaxed"
              >
                {place.ai_story}
              </div>
            )}
          </section>
        )}
      </div>

      {/* Нижний футер удаления (визуально и физически отделен от верхнего крестика закрытия X) */}
      {(Boolean(scheduledDays.includes(activeDayNumber) && onRemoveFromActiveDay) ||
        Boolean(onSoftDeletePlace)) && (
        <footer
          data-testid="place-detail-delete-footer"
          className="px-4 py-3 border-t border-border bg-surface text-xs space-y-2"
        >
          {!confirmDeleteOpen ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              {scheduledDays.includes(activeDayNumber) && onRemoveFromActiveDay && (
                <button
                  type="button"
                  disabled={busyAction !== null}
                  data-testid={`detail-remove-from-day-${activeDayNumber}-btn`}
                  onClick={async () => {
                    setBusyAction("remove_day");
                    try {
                      await onRemoveFromActiveDay(place);
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-foreground hover:text-red-500 border border-border font-semibold disabled:opacity-50 whitespace-nowrap shrink-0"
                >
                  {busyAction === "remove_day" ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                  ) : (
                    <Trash2 className="w-3.5 h-3.5 shrink-0" />
                  )}
                  <span>Убрать из маршрута Д{activeDayNumber}</span>
                </button>
              )}

              {onSoftDeletePlace && (
                <button
                  type="button"
                  disabled={busyAction !== null}
                  data-testid="detail-soft-delete-place-btn"
                  onClick={() => setConfirmDeleteOpen(true)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-card hover:bg-red-500/10 text-red-500 border border-border font-semibold disabled:opacity-50 ms-auto whitespace-nowrap shrink-0"
                >
                  <Trash2 className="w-3.5 h-3.5 shrink-0" />
                  <span>Удалить место из поездки</span>
                </button>
              )}
            </div>
          ) : (
            onSoftDeletePlace && (
              <div
                data-testid="detail-confirm-delete-banner"
                className="flex flex-wrap items-center justify-between gap-2"
              >
                <span className="text-foreground font-semibold">
                  Точно удалить
                  {scheduledDays.length > 0
                    ? ` (уберется и из ${scheduledDays.map((d) => `Д${d}`).join(", ")})`
                    : ""}
                  ?
                </span>
                <div className="inline-flex items-center gap-1.5 ms-auto">
                  <button
                    type="button"
                    disabled={busyAction === "delete"}
                    data-testid="detail-confirm-delete-yes-btn"
                    onClick={async () => {
                      setBusyAction("delete");
                      try {
                        speech.stopSpeech();
                        await onSoftDeletePlace(place);
                        onClose();
                      } finally {
                        setBusyAction(null);
                        setConfirmDeleteOpen(false);
                      }
                    }}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-red-500 text-primary-foreground font-bold disabled:opacity-50"
                  >
                    {busyAction === "delete" && (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    )}
                    <span>Да, удалить</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyAction === "delete"}
                    data-testid="detail-confirm-delete-cancel-btn"
                    onClick={() => setConfirmDeleteOpen(false)}
                    className="px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-foreground border border-border font-semibold"
                  >
                    Отмена
                  </button>
                </div>
              </div>
            )
          )}
        </footer>
      )}
    </div>
  );
};
