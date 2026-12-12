/**
 * Модульная двухшаговая панель импорта расписания по дням (`Preview -> Apply`) из текста,
 * файлов (`.txt`, `.md`, `.docx`, `.pdf`) и публичных ссылок Google Docs (`ScheduleImportPanel`).
 *
 * Гарантирует:
 * - Кросс-языковой матчинг с уже загруженными точками карты (`0` лишних запросов Places API);
 * - Приоритет подтвержденных броней и купленных билетов (наглядный показ всех сработавших переносов и закрепленных слотов);
 * - Выбор режима применения (`append` — «Дополнить дни» или `rebuild` — «Пересобрать порядок по документу с сохранением всех купленных слотов»);
 * - Блокировку повторного нажатия (`disabled`), спиннер со статусом и человекочитаемый вывод ошибок (`extractApiErrorMessage`).
 */
import React, { useState } from "react";
import {
  AlertTriangle,
  CalendarDays,
  CheckCircle2,
  FileText,
  Link2,
  Loader2,
  Lock,
  RotateCcw,
  Sparkles,
  X,
} from "lucide-react";
import {
  applyTripScheduleImport,
  previewTripScheduleImport,
  resetTripScheduleImportApi,
} from "../../services/ticketsAndImportsApi";
import { ScheduleImportPreviewResponse } from "../../types/cityMode";
import { extractApiErrorMessage } from "../../utils/apiError";
import {
  compressImageForUpload,
  extractFileFromDragData,
  extractImageFromClipboardEvent,
} from "../../utils/imagePasteAndCompress";
import { ScreenshotAttachmentBar } from "./ScreenshotAttachmentBar";

export interface ScheduleImportPanelProps {
  tripSlug: string;
  activeDayNumber?: number;
  externalBusy?: boolean;
  onScheduleApplied: (summaryText: string) => Promise<void>;
  onError?: (errText: string) => void;
}

/**
 * Рендерит форму загрузки расписания, сводку предпросмотра по дням и кнопку применения к маршруту.
 */
export const ScheduleImportPanel: React.FC<ScheduleImportPanelProps> = ({
  tripSlug,
  activeDayNumber = 1,
  externalBusy = false,
  onScheduleApplied,
  onError,
}) => {
  const [rawText, setRawText] = useState("");
  const [googleDocUrl, setGoogleDocUrl] = useState("");
  const [scheduleFile, setScheduleFile] = useState<File | null>(null);
  const [applyMode, setApplyMode] = useState<"append" | "rebuild">("rebuild");
  const [preview, setPreview] = useState<ScheduleImportPreviewResponse | null>(
    null
  );
  const [busyStage, setBusyStage] = useState<
    "preview" | "apply" | "reset" | null
  >(null);
  const [statusText, setStatusText] = useState<string | null>(null);
  const [inlineError, setInlineError] = useState<string | null>(null);
  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  const isLocked = externalBusy || busyStage !== null;
  const hasAnySource = Boolean(
    rawText.trim() || googleDocUrl.trim() || scheduleFile
  );

  const handleRunPreview = async () => {
    if (!hasAnySource || isLocked) return;
    setBusyStage("preview");
    setInlineError(null);
    setPreview(null);
    setStatusText(
      "Разбираем расписание, сопоставляем точки на карте и проверяем купленные билеты..."
    );
    try {
      const preparedFile = scheduleFile
        ? await compressImageForUpload(scheduleFile)
        : null;
      const effectiveRaw = rawText.trim();
      const res = await previewTripScheduleImport(tripSlug, {
        rawText: effectiveRaw,
        googleDocUrl: effectiveRaw ? "" : googleDocUrl,
        file: preparedFile,
      });
      setPreview(res);
    } catch (e) {
      const errMsg = `Не удалось разобрать расписание: ${extractApiErrorMessage(
        e
      )}`;
      setInlineError(errMsg);
      onError?.(errMsg);
    } finally {
      setBusyStage(null);
      setStatusText(null);
    }
  };

  const handleApplyToRoute = async () => {
    if (!preview || isLocked) return;
    setBusyStage("apply");
    setInlineError(null);
    setStatusText(
      "Распределяем точки по дням в черновом режиме (0 вызовов Routes API)..."
    );
    try {
      const res = await applyTripScheduleImport(tripSlug, {
        items: preview.items,
        apply_mode: applyMode,
        active_day_number: activeDayNumber,
        intro_logistics_notes: preview.intro_logistics_notes || null,
        day_titles: preview.day_titles,
      });
      const overridesInfo =
        res.booking_overrides_applied > 0
          ? `, учтено приоритетов броней: ${res.booking_overrides_applied}`
          : "";
      const summary = `Расписание применено: добавлено остановок ${res.assigned_stops_count}, сопоставлено мест на карте ${res.matched_places_count}, создано новых ${res.created_places_count}${overridesInfo}`;
      setPreview(null);
      setRawText("");
      setGoogleDocUrl("");
      setScheduleFile(null);
      await onScheduleApplied(summary);
    } catch (e) {
      const errMsg = `Не удалось применить расписание: ${extractApiErrorMessage(
        e
      )}`;
      setInlineError(errMsg);
      onError?.(errMsg);
    } finally {
      setBusyStage(null);
      setStatusText(null);
    }
  };

  return (
    <div
      data-testid="schedule-import-panel"
      onPaste={(e) => {
        const pastedImg = extractImageFromClipboardEvent(
          e.nativeEvent as ClipboardEvent
        );
        if (pastedImg) {
          e.preventDefault();
          setScheduleFile(pastedImg);
          setPreview(null);
        }
      }}
      onDragOver={(e) => {
        e.preventDefault();
      }}
      onDrop={(e) => {
        const dropped = extractFileFromDragData(e.dataTransfer, [
          "txt",
          "md",
          "docx",
          "pdf",
        ]);
        if (dropped) {
          e.preventDefault();
          setScheduleFile(dropped);
          setPreview(null);
        }
      }}
      className="p-3 rounded-xl bg-surface border border-border space-y-2.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex items-center gap-1.5 font-bold text-foreground">
          <CalendarDays className="w-3.5 h-3.5 text-primary shrink-0" />
          <span>Расписание по дням (Текст, .docx, .pdf, Скриншот, Google Docs)</span>
        </div>
        <div className="flex items-center gap-1.5">
          {hasAnySource && (
            <button
              type="button"
              disabled={isLocked}
              data-testid="schedule-clear-inputs-btn"
              onClick={() => {
                setRawText("");
                setGoogleDocUrl("");
                setScheduleFile(null);
                setPreview(null);
                setInlineError(null);
              }}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border text-[11px] font-semibold disabled:opacity-50"
            >
              <X className="w-3 h-3" />
              <span>Очистить</span>
            </button>
          )}
          <button
            type="button"
            disabled={isLocked}
            data-testid="schedule-reset-open-btn"
            onClick={() => setConfirmResetOpen((v) => !v)}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border text-[11px] font-semibold disabled:opacity-50"
          >
            <RotateCcw className="w-3 h-3" />
            <span>Сбросить импорт расписания</span>
          </button>
        </div>
      </div>

      {confirmResetOpen && (
        <div
          data-testid="schedule-reset-confirm-box"
          className="p-2.5 rounded-xl bg-card border border-amber-500/40 space-y-2"
        >
          <p className="text-[11px] text-foreground leading-snug">
            Очистить черновые остановки расписания во всех днях и удалить точки,
            созданные только из текста расписания? Оригинальный список Google
            Maps, подтвержденные отели и купленные билеты сохранятся.
          </p>
          <div className="flex items-center justify-end gap-1.5">
            <button
              type="button"
              disabled={isLocked}
              onClick={() => setConfirmResetOpen(false)}
              className="px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-semibold text-[11px]"
            >
              Отмена
            </button>
            <button
              type="button"
              disabled={isLocked}
              data-testid="schedule-reset-confirm-btn"
              onClick={async () => {
                setBusyStage("reset");
                setInlineError(null);
                setStatusText("Очищаем черновой импорт расписания...");
                try {
                  const res = await resetTripScheduleImportApi(tripSlug, {
                    delete_imported_places: true,
                    keep_purchased_tickets: true,
                    active_day_number: activeDayNumber,
                  });
                  setConfirmResetOpen(false);
                  setPreview(null);
                  await onScheduleApplied(
                    `Импорт расписания сброшен: убрано остановок ${res.removed_stops_count}, удалено текстовых точек ${res.removed_places_count} (купленные билеты и точки карты сохранены)`
                  );
                } catch (e) {
                  const errMsg = `Не удалось сбросить импорт расписания: ${extractApiErrorMessage(
                    e
                  )}`;
                  setInlineError(errMsg);
                  onError?.(errMsg);
                } finally {
                  setBusyStage(null);
                  setStatusText(null);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-red-500 text-primary-foreground font-bold text-[11px] disabled:opacity-50"
            >
              {busyStage === "reset" ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <RotateCcw className="w-3 h-3" />
              )}
              <span>Подтвердить сброс</span>
            </button>
          </div>
        </div>
      )}

      <p className="text-[11px] text-muted-foreground leading-snug">
        Вставьте план по дням, ссылку на документ Google Docs или загрузите файл{" "}
        <strong>.txt / .md / .docx / .pdf</strong>. Точки автоматически
        сопоставятся с загруженной картой, а подтвержденные брони и купленные
        билеты сохранят свой день и фиксированный слот.
      </p>

      {/* Ссылка на Google Docs */}
      <div className="flex items-center gap-1.5">
        <Link2 className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
        <input
          type="url"
          data-testid="schedule-gdoc-url-input"
          value={googleDocUrl}
          onChange={(e) => {
            setGoogleDocUrl(e.target.value);
            setPreview(null);
          }}
          placeholder="https://docs.google.com/document/d/... (доступ по ссылке)"
          className="flex-1 bg-card text-foreground border border-border rounded-xl px-2.5 py-1.5"
        />
      </div>

      {/* Произвольный текст расписания */}
      <textarea
        rows={3}
        data-testid="schedule-raw-text-input"
        value={rawText}
        onChange={(e) => {
          const nextVal = e.target.value;
          setRawText(nextVal);
          if (nextVal.trim() && googleDocUrl) {
            setGoogleDocUrl("");
          }
          setPreview(null);
          setInlineError(null);
        }}
        placeholder="Вставьте текст плана (День 1: ... День 2: ...), перетащите файл или вставьте скриншот (Cmd+V / Ctrl+V)"
        className="w-full bg-card text-foreground border border-border rounded-xl p-2"
      />

      <ScreenshotAttachmentBar
        file={scheduleFile}
        disabled={isLocked}
        testIdPrefix="schedule"
        onSelectFile={(f) => {
          setScheduleFile(f);
          setPreview(null);
        }}
      />

      {/* Выбор файла + кнопка «Разобрать расписание» */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <input
          type="file"
          data-testid="schedule-file-input"
          accept=".txt,.md,.docx,.pdf,.png,.jpg,.jpeg,.webp,.gif"
          onChange={(e) => {
            setScheduleFile(e.target.files?.[0] || null);
            setPreview(null);
          }}
          className="text-[11px] text-muted-foreground"
        />

        <button
          type="button"
          data-testid="schedule-preview-btn"
          disabled={isLocked || !hasAnySource}
          onClick={() => void handleRunPreview()}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
        >
          {busyStage === "preview" ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
          ) : (
            <Sparkles className="w-3.5 h-3.5 shrink-0" />
          )}
          <span>Разобрать расписание</span>
        </button>
      </div>

      {statusText && (
        <div
          role="status"
          data-testid="schedule-import-status"
          className="p-2 rounded-xl bg-card border border-border inline-flex items-center gap-2 text-primary font-semibold w-full"
        >
          <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
          <span>{statusText}</span>
        </div>
      )}

      {inlineError && !statusText && (
        <div
          data-testid="schedule-import-error"
          className="p-2.5 rounded-xl bg-red-500/10 border border-red-500/50 text-foreground flex items-start gap-2"
        >
          <AlertTriangle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
          <div className="whitespace-pre-wrap break-words leading-snug">
            {inlineError}
          </div>
        </div>
      )}

      {/* Шаг 2: Карточка предпросмотра (Preview -> Apply) */}
      {preview && (
        <div
          data-testid="schedule-preview-summary"
          className="p-3 rounded-xl bg-card border border-primary/40 space-y-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
            <span className="font-bold text-foreground inline-flex items-center gap-1.5">
              <FileText className="w-3.5 h-3.5 text-primary" />
              <span>Предпросмотр распределения по дням</span>
            </span>
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="px-2 py-0.5 rounded-md bg-surface border border-border font-semibold text-foreground">
                Найдено на карте: {preview.matched_existing_count}
              </span>
              <span className="px-2 py-0.5 rounded-md bg-surface border border-border font-semibold text-foreground">
                Новых мест: {preview.new_places_to_create_count}
              </span>
              {preview.optional_pool_count > 0 && (
                <span className="px-2 py-0.5 rounded-md bg-surface border border-border font-semibold text-muted-foreground">
                  В пул опций: {preview.optional_pool_count}
                </span>
              )}
            </div>
          </div>

          {/* Уведомления о сработавших приоритетах купленных билетов и броней */}
          {preview.booking_overrides.length > 0 && (
            <div
              data-testid="schedule-preview-booking-overrides"
              className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/40 space-y-1.5"
            >
              <div className="inline-flex items-center gap-1.5 font-bold text-amber-500">
                <Lock className="w-3.5 h-3.5 shrink-0" />
                <span>
                  Приоритет подтвержденных броней и билетов (
                  {preview.booking_overrides.length}):
                </span>
              </div>
              {preview.booking_overrides.map((ov) => (
                <div
                  key={ov.id}
                  className="text-[11px] text-foreground leading-snug"
                >
                  • {ov.message}
                </div>
              ))}
            </div>
          )}

          {/* Краткая раскладка по дням */}
          <div className="space-y-1.5 max-h-44 overflow-y-auto">
            {preview.days_preview
              .filter((d) => d.items_count > 0 || d.notices.length > 0)
              .map((d) => (
                <div
                  key={d.day_number}
                  data-testid={`schedule-preview-day-${d.day_number}`}
                  className="p-2 rounded-lg bg-surface border border-border space-y-1"
                >
                  <div className="flex items-center justify-between gap-2 font-bold text-foreground">
                    <span>
                      День {d.day_number} ({d.trip_date})
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      Точек: {d.items_count} (на карте:{" "}
                      {d.existing_matched_count}, новых: {d.new_places_count})
                    </span>
                  </div>
                  {d.items.length > 0 && (
                    <div className="text-[11px] text-muted-foreground break-words">
                      {d.items
                        .map(
                          (it) =>
                            `${
                              it.fixed_time_slot ? `[${it.fixed_time_slot}] ` : ""
                            }${it.display_title}`
                        )
                        .join(" -> ")}
                    </div>
                  )}
                </div>
              ))}
          </div>

          {/* Выбор режима применения */}
          <div className="space-y-1.5 pt-1 border-t border-border">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="radio"
                name={`schedule-apply-mode-${tripSlug}`}
                checked={applyMode === "rebuild"}
                onChange={() => setApplyMode("rebuild")}
              />
              <span className="font-semibold text-foreground">
                Заменить расписание дней новым (с сохранением отелей, рейсов и купленных слотов)
              </span>
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="radio"
                name={`schedule-apply-mode-${tripSlug}`}
                checked={applyMode === "append"}
                onChange={() => setApplyMode("append")}
              />
              <span className="font-semibold text-foreground">
                Дополнить текущие дни (добавить новые точки к уже выбранным)
              </span>
            </label>
          </div>

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              disabled={isLocked}
              onClick={() => setPreview(null)}
              className="px-2.5 py-1.5 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold"
            >
              Отмена
            </button>
            <button
              type="button"
              data-testid="schedule-apply-btn"
              disabled={isLocked}
              onClick={() => void handleApplyToRoute()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary text-primary-foreground font-bold disabled:opacity-50"
            >
              {busyStage === "apply" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
              ) : (
                <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              )}
              <span>Применить к маршруту</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
