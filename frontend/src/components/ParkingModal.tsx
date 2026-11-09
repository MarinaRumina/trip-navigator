/**
 * Модальное окно сохранения парковки, пешеходного возврата к автомобилю и таймера паркомата (`ParkingModal`).
 * Открывается по клику на кнопку `Где [Car]?` в `HeaderBar`:
 * - Если активная точка парковки уже сохранена — сразу наверху показывает крупную заметную кнопку
 *   `[Пешком к машине]` и ряд кнопок выбора навигатора (`NavigatorLinksRow` в режиме `walking`),
 *   статус таймера паркомата, а также возможность обновить точку («Припарковались здесь заново») или сбросить её.
 * - Если парковка еще не сохранена — позволяет в 1 клик зафиксировать текущую геопозицию и выбрать время паркомата
 *   (`[+30 мин]`, `[+1 час]`, `[+2 часа]`, `[+3 часа]`, `[Бесплатная]`).
 */
import React, { useEffect, useRef, useState } from "react";
import {
  Car,
  Clock,
  Footprints,
  MapPin,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { Place } from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";
import { NavigatorLinksRow } from "./NavigatorLogo";

export interface ParkingModalProps {
  isOpen: boolean;
  parkingPlace: Place | null;
  countdownLabel?: string | null;
  onClose: () => void;
  onSaveParkingWithTimer: (
    note: string,
    durationMin: number | null
  ) => Promise<void>;
  onClearParking?: () => Promise<void> | void;
}

const PARKING_DURATION_PRESETS: Array<{
  label: string;
  durationMin: number | null;
  testId: string;
}> = [
  { label: "+30 мин", durationMin: 30, testId: "parking-preset-30" },
  { label: "+1 час", durationMin: 60, testId: "parking-preset-60" },
  { label: "+2 часа", durationMin: 120, testId: "parking-preset-120" },
  { label: "+3 часа", durationMin: 180, testId: "parking-preset-180" },
  { label: "Бесплатная", durationMin: 0, testId: "parking-preset-free" },
];

/**
 * Отображает модальное окно управления парковкой, пешеходной навигации к автомобилю и таймера паркомата.
 *
 * @param props Свойства `ParkingModalProps`.
 * @returns JSX-элемент модального окна парковки или `null`, если закрыто.
 */
export const ParkingModal: React.FC<ParkingModalProps> = ({
  isOpen,
  parkingPlace,
  countdownLabel,
  onClose,
  onSaveParkingWithTimer,
  onClearParking,
}) => {
  const [note, setNote] = useState("Парковка группы");
  const [saving, setSaving] = useState(false);
  const [localCleared, setLocalCleared] = useState(false);
  const dialogCardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      setLocalCleared(false);
    }
  }, [isOpen, parkingPlace?.id]);

  if (!isOpen) return null;

  const activeParking = localCleared ? null : parkingPlace;
  const parkingWalkUrl = activeParking
    ? buildNavigationLinks(activeParking.lat, activeParking.lng).googleWalking
    : null;

  const handleBackdropClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!dialogCardRef.current) return;
    const rect = dialogCardRef.current.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      const clickedInDialog =
        rect.top <= e.clientY &&
        e.clientY <= rect.top + rect.height &&
        rect.left <= e.clientX &&
        e.clientX <= rect.left + rect.width;
      if (!clickedInDialog) {
        onClose();
      }
    } else if (e.target === e.currentTarget) {
      onClose();
    }
  };

  const handleSelectPreset = async (durationMin: number | null) => {
    setSaving(true);
    try {
      setLocalCleared(false);
      await onSaveParkingWithTimer(
        note.trim() || "Парковка группы",
        durationMin
      );
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const handleClearParkingClick = async () => {
    setLocalCleared(true);
    if (onClearParking) {
      await onClearParking();
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Где мы припарковались и маршрут к машине"
      data-testid="parking-modal"
      onClick={handleBackdropClick}
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div
        ref={dialogCardRef}
        className="w-full max-w-md bg-card text-foreground border border-border rounded-2xl shadow-2xl overflow-hidden"
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-surface">
          <div className="flex items-center gap-2">
            <Car className="w-4 h-4 text-primary shrink-0" />
            <h3 className="font-bold text-sm text-foreground">
              Где мы припарковались (Паркомат)
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть окно парковки"
            className="p-1 rounded-lg bg-card hover:bg-muted border border-border"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3.5 text-xs">
          {/* Блок активной сохраненной парковки наверху модального окна */}
          {activeParking && (
            <div
              data-testid="active-parking-card"
              className="bg-surface border-2 border-primary/50 rounded-xl p-3 space-y-2.5"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-0.5 min-w-0">
                  <div className="font-bold text-foreground flex items-center gap-1.5">
                    <MapPin className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span className="truncate">{activeParking.name}</span>
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    Координаты: {activeParking.lat.toFixed(5)},{" "}
                    {activeParking.lng.toFixed(5)}
                  </div>
                </div>
                <button
                  type="button"
                  data-testid="parking-reset-btn"
                  onClick={() => void handleClearParkingClick()}
                  title="Сбросить сохраненную точку парковки"
                  className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-red-500 border border-border text-[11px] font-semibold shrink-0"
                >
                  <Trash2 className="w-3 h-3 shrink-0" />
                  <span>Сбросить</span>
                </button>
              </div>

              {countdownLabel && (
                <div className="flex items-center gap-1.5 bg-card border border-primary/40 rounded-lg px-2.5 py-1.5 font-bold text-primary">
                  <Clock className="w-3.5 h-3.5 shrink-0" />
                  <span>{countdownLabel}</span>
                </div>
              )}

              {/* Крупная заметная кнопка Пешком к машине + выбор навигатора */}
              {parkingWalkUrl && (
                <a
                  href={parkingWalkUrl}
                  target="_blank"
                  rel="noreferrer"
                  data-testid="parking-modal-walk-btn"
                  className="w-full flex items-center justify-center gap-2 bg-accent hover:opacity-95 text-primary-foreground rounded-xl px-4 py-2.5 text-sm font-bold shadow-sm transition-opacity"
                >
                  <Footprints className="w-4 h-4 shrink-0" />
                  <span>Пешком к машине</span>
                </a>
              )}

              <div className="flex flex-wrap items-center justify-between gap-1.5 pt-0.5">
                <span className="text-[11px] text-muted-foreground font-medium">
                  Открыть маршрут в навигаторе:
                </span>
                <NavigatorLinksRow
                  lat={activeParking.lat}
                  lng={activeParking.lng}
                  transportMode="walking"
                />
              </div>
            </div>
          )}

          {/* Секция фиксации новой точки или обновления («Припарковались здесь заново») */}
          <div className="space-y-2.5">
            {activeParking && (
              <div className="flex items-center gap-1.5 font-bold text-foreground pt-1 border-t border-border">
                <RotateCcw className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>Припарковались здесь заново (обновить геопозицию):</span>
              </div>
            )}

            <div>
              <label
                htmlFor="parking-note-input"
                className="block font-semibold text-foreground mb-1"
              >
                Ориентир или сектор парковки:
              </label>
              <input
                id="parking-note-input"
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Например: Сектор B2 у кассы замка"
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2 text-xs"
              />
            </div>

            <div className="space-y-1.5">
              <div className="font-semibold text-foreground flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>Сохранить пин и запустить таймер в 1 клик:</span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {PARKING_DURATION_PRESETS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    disabled={saving}
                    data-testid={preset.testId}
                    onClick={() => handleSelectPreset(preset.durationMin)}
                    className={`px-3 py-2 rounded-xl border text-xs font-bold transition-colors ${
                      preset.durationMin && preset.durationMin > 0
                        ? "bg-surface hover:bg-muted text-primary border-primary/40"
                        : "bg-surface hover:bg-muted text-foreground border-border"
                    }`}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
              <p className="text-[11px] text-muted-foreground">
                За 15 минут до окончания оплаченного времени приложение покажет
                постоянное уведомление с кнопкой «Пешком к машине».
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
