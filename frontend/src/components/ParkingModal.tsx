/**
 * Модальное окно сохранения парковки и запуска таймера паркомата (`ParkingModal`).
 * Позволяет в 1 клик указать время окончания оплаченной парковки:
 * `[+30 мин]`, `[+1 час]`, `[+2 часа]`, `[+3 часа]` или `[Бесплатная]`.
 */
import React, { useRef, useState } from "react";
import { Car, Clock, Navigation, X } from "lucide-react";
import { Place } from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";

export interface ParkingModalProps {
  isOpen: boolean;
  parkingPlace: Place | null;
  countdownLabel?: string | null;
  onClose: () => void;
  onSaveParkingWithTimer: (
    note: string,
    durationMin: number | null
  ) => Promise<void>;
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
 * Отображает окно сохранения гео-пина парковки и выбора длительности паркомата в 1 клик.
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
}) => {
  const [note, setNote] = useState("Парковка группы");
  const [saving, setSaving] = useState(false);
  const dialogCardRef = useRef<HTMLDivElement | null>(null);

  if (!isOpen) return null;

  const parkingWalkUrl = parkingPlace
    ? buildNavigationLinks(parkingPlace.lat, parkingPlace.lng).googleWalking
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
      await onSaveParkingWithTimer(note.trim() || "Парковка группы", durationMin);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Где мы припарковались и таймер паркомата"
      data-testid="parking-modal"
      onClick={handleBackdropClick}
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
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

        <div className="p-4 space-y-3 text-xs">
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

          {countdownLabel && (
            <div className="flex items-center justify-between gap-2 bg-surface border border-primary/40 rounded-xl px-3 py-2">
              <span className="font-bold text-primary flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5 shrink-0" />
                <span>{countdownLabel}</span>
              </span>
              {parkingWalkUrl && (
                <a
                  href={parkingWalkUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-primary underline font-semibold"
                >
                  <Navigation className="w-3 h-3" />
                  <span>Пешком к машине</span>
                </a>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
