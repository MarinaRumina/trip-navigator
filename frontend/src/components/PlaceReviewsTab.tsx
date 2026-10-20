/**
 * Подкомпонент вкладки «⭐ Впечатления и Тайминг» (`PlaceReviewsTab`) для `PlaceCardModal`.
 * Отвечает за редактирование статуса посещения, причины пропуска, фактического времени
 * прибытия/выезда (`arrived_at`, `departed_at`), оценки 1–5 звезд, отзыва и загрузку фото.
 */
import React from "react";
import { Star, Upload } from "lucide-react";
import { PlaceStatus } from "../types";

export interface PlaceReviewsTabProps {
  status: PlaceStatus;
  onChangeStatus: (s: PlaceStatus) => void;
  skipReason: string;
  onChangeSkipReason: (v: string) => void;
  arrivedAt: string;
  onChangeArrivedAt: (v: string) => void;
  departedAt: string;
  onChangeDepartedAt: (v: string) => void;
  rating: number;
  onChangeRating: (r: number) => void;
  review: string;
  onChangeReview: (v: string) => void;
  onPhotoUpload: (e: React.ChangeEvent<HTMLInputElement>) => Promise<void>;
  onSaveReviews: (e: React.FormEvent) => Promise<void>;
}

/**
 * Отображает форму редактирования таймингов визита, оценки, отзыва и прикрепления фото.
 *
 * @param props Свойства `PlaceReviewsTabProps`.
 * @returns JSX-элемент формы впечатлений.
 */
export const PlaceReviewsTab: React.FC<PlaceReviewsTabProps> = ({
  status,
  onChangeStatus,
  skipReason,
  onChangeSkipReason,
  arrivedAt,
  onChangeArrivedAt,
  departedAt,
  onChangeDepartedAt,
  rating,
  onChangeRating,
  review,
  onChangeReview,
  onPhotoUpload,
  onSaveReviews,
}) => {
  return (
    <form onSubmit={onSaveReviews} className="space-y-3 text-xs">
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <label className="flex flex-col gap-1">
          <span className="font-semibold">Статус посещения:</span>
          <select
            value={status}
            onChange={(e) => onChangeStatus(e.target.value as PlaceStatus)}
            className="bg-surface text-foreground border border-border rounded-lg p-2"
          >
            <option value="planned">Запланировано (Planned)</option>
            <option value="visited">Посещено (Visited)</option>
            <option value="skipped">Пропущено (Skipped)</option>
            <option value="postponed">Перенесено (Postponed)</option>
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="font-semibold">Причина пропуска (если Skipped):</span>
          <input
            type="text"
            value={skipReason}
            onChange={(e) => onChangeSkipReason(e.target.value)}
            placeholder="Не успели до закрытия / Устали / Погода"
            className="bg-surface text-foreground border border-border rounded-lg p-2"
          />
        </label>

        <label className="flex flex-col gap-1">
          <span className="font-semibold">Время прибытия (Check-in):</span>
          <input
            type="datetime-local"
            value={arrivedAt}
            onChange={(e) => onChangeArrivedAt(e.target.value)}
            className="bg-surface text-foreground border border-border rounded-lg p-2"
          />
        </label>

        <label className="flex flex-col gap-1">
          <span className="font-semibold">Время выезда (Check-out):</span>
          <input
            type="datetime-local"
            value={departedAt}
            onChange={(e) => onChangeDepartedAt(e.target.value)}
            className="bg-surface text-foreground border border-border rounded-lg p-2"
          />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <span className="font-semibold">Оценка:</span>
        {[1, 2, 3, 4, 5].map((star) => (
          <button
            key={star}
            type="button"
            onClick={() => onChangeRating(star)}
            className="p-1"
          >
            <Star
              className={`w-5 h-5 ${
                star <= rating
                  ? "text-amber-500 fill-amber-500"
                  : "text-muted-foreground"
              }`}
            />
          </button>
        ))}
      </div>

      <label className="flex flex-col gap-1">
        <span className="font-semibold">Отзыв и впечатления семьи:</span>
        <textarea
          rows={3}
          value={review}
          onChange={(e) => onChangeReview(e.target.value)}
          placeholder="Что особенно понравилось, где лучше парковаться..."
          className="bg-surface text-foreground border border-border rounded-lg p-2"
        />
      </label>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-1.5 bg-surface hover:bg-muted border border-border rounded-lg px-3 py-1.5 cursor-pointer font-medium">
          <Upload className="w-3.5 h-3.5" />
          <span>Прикрепить фото</span>
          <input
            type="file"
            accept="image/*"
            onChange={onPhotoUpload}
            className="hidden"
          />
        </label>

        <button
          type="submit"
          className="bg-accent text-primary-foreground px-4 py-1.5 rounded-lg font-semibold"
        >
          Сохранить впечатления
        </button>
      </div>
    </form>
  );
};
