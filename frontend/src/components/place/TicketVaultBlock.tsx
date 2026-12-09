/**
 * Блок хранилища билетов и QR-кодов (`TicketVaultBlock`) с офлайн-кэшированием
 * через браузерный `Cache Storage API` (`useOfflineTicketsCache`).
 *
 * Позволяет:
 * - Задавать статус билета (`not_required`, `need_to_buy`, `purchased`), дату и `slot_time`
 *   (автоматически синхронизируется в `day_stops.fixed_time_slot` на бэкенде);
 * - Указывать стоимость с галочкой `sync_to_expenses` для автозаписи в расходы поездки;
 * - Загружать `PDF` или изображение QR-кода (`PNG`/`JPG`/`WEBP`), мгновенно сохраняя файл
 *   в `Cache Storage` для гарантированного открытия на смартфоне в авиарежиме.
 */
import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Eye,
  FileUp,
  Plus,
  QrCode,
  Ticket,
  Trash2,
  WifiOff,
  X,
} from "lucide-react";
import { useOfflineTicketsCache } from "../../hooks/useOfflineTicketsCache";
import {
  createPlaceTicket,
  fetchPlaceTickets,
  getTicketFileDownloadUrl,
  removePlaceTicket,
  uploadTicketAttachment,
} from "../../services/ticketsAndImportsApi";
import { TicketItem } from "../../types/cityMode";

export interface TicketVaultBlockProps {
  tripSlug: string;
  placeId: number;
  defaultCurrency?: string;
  onTicketsChanged?: () => Promise<void>;
  onNotify?: (msg: string) => void;
}

/**
 * Рендерит блок управления билетами и офлайн-просмотра PDF/QR внутри карточки места.
 */
export const TicketVaultBlock: React.FC<TicketVaultBlockProps> = ({
  tripSlug,
  placeId,
  defaultCurrency = "EUR",
  onTicketsChanged,
  onNotify,
}) => {
  const [tickets, setTickets] = useState<TicketItem[]>([]);
  const [isAdding, setIsAdding] = useState(false);
  const [status, setStatus] = useState<
    "not_required" | "need_to_buy" | "purchased"
  >("purchased");
  const [slotDate, setSlotDate] = useState("");
  const [slotTime, setSlotTime] = useState("");
  const [costAmount, setCostAmount] = useState("");
  const [syncToExpenses, setSyncToExpenses] = useState(true);
  const [qrPayload, setQrPayload] = useState("");
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const {
    cachedUrls,
    activeViewerUrl,
    activeViewerMime,
    checkCached,
    cacheTicket,
    openTicketOfflineFirst,
    closeViewer,
  } = useOfflineTicketsCache();

  useEffect(() => {
    fetchPlaceTickets(tripSlug, placeId)
      .then((list) => {
        setTickets(list);
        list.forEach((tk) => {
          if (tk.file_path) {
            void checkCached(getTicketFileDownloadUrl(tripSlug, tk.id));
          }
        });
      })
      .catch(() => setTickets([]));
  }, [tripSlug, placeId, checkCached]);

  const handleCreateTicket = async () => {
    setIsSubmitting(true);
    try {
      const numericCost = costAmount.trim() ? Number(costAmount) : null;
      let created = await createPlaceTicket(tripSlug, {
        place_id: placeId,
        status,
        slot_date: slotDate || null,
        slot_time: slotTime || null,
        cost_amount: numericCost,
        cost_currency: defaultCurrency,
        sync_to_expenses: syncToExpenses && Boolean(numericCost && numericCost > 0),
        qr_payload: qrPayload.trim() || null,
      });

      if (pendingFile) {
        created = await uploadTicketAttachment(
          tripSlug,
          created.id,
          pendingFile,
          qrPayload
        );
        const fileUrl = getTicketFileDownloadUrl(tripSlug, created.id);
        await cacheTicket(fileUrl, pendingFile);
      }

      setTickets((prev) => [created, ...prev]);
      setIsAdding(false);
      setSlotDate("");
      setSlotTime("");
      setCostAmount("");
      setQrPayload("");
      setPendingFile(null);
      onNotify?.("Билет сохранен в Ticket Vault (доступен офлайн)");
      await onTicketsChanged?.();
    } catch (e) {
      onNotify?.(`Ошибка сохранения билета: ${(e as Error).message}`);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleUploadForExisting = async (ticketId: number, file: File) => {
    try {
      const updated = await uploadTicketAttachment(tripSlug, ticketId, file);
      const fileUrl = getTicketFileDownloadUrl(tripSlug, ticketId);
      await cacheTicket(fileUrl, file);
      setTickets((prev) =>
        prev.map((t) => (t.id === updated.id ? updated : t))
      );
      onNotify?.("Файл билета загружен и сохранен в офлайн-кэш");
    } catch (e) {
      onNotify?.(`Не удалось загрузить файл: ${(e as Error).message}`);
    }
  };

  const handleDelete = async (ticketId: number) => {
    try {
      await removePlaceTicket(tripSlug, ticketId);
      setTickets((prev) => prev.filter((t) => t.id !== ticketId));
      await onTicketsChanged?.();
    } catch (e) {
      onNotify?.(`Не удалось удалить билет: ${(e as Error).message}`);
    }
  };

  return (
    <div
      data-testid="ticket-vault-block"
      className="p-3 rounded-2xl bg-surface border border-border space-y-2.5 text-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
          <Ticket className="w-3.5 h-3.5 text-primary" />
          <span>Билеты и QR-коды (Ticket Vault)</span>
        </span>
        {!isAdding && (
          <button
            type="button"
            data-testid="add-ticket-toggle-btn"
            onClick={() => setIsAdding(true)}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-card hover:bg-muted text-primary border border-border font-semibold"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>Добавить билет</span>
          </button>
        )}
      </div>

      {isAdding && (
        <div className="p-2.5 rounded-xl bg-card border border-border space-y-2">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <select
              aria-label="Статус билета"
              value={status}
              onChange={(e) =>
                setStatus(
                  e.target.value as "not_required" | "need_to_buy" | "purchased"
                )
              }
              className="bg-surface text-foreground border border-border rounded-lg px-2 py-1.5 font-semibold"
            >
              <option value="purchased">Куплен</option>
              <option value="need_to_buy">Нужно купить</option>
              <option value="not_required">Не требуется</option>
            </select>
            <input
              type="date"
              aria-label="Дата слота билета"
              value={slotDate}
              onChange={(e) => setSlotDate(e.target.value)}
              className="bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
            />
            <input
              type="time"
              aria-label="Время слота билета"
              value={slotTime}
              onChange={(e) => setSlotTime(e.target.value)}
              className="bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="number"
              min={0}
              step="0.01"
              placeholder={`Цена (${defaultCurrency})`}
              value={costAmount}
              onChange={(e) => setCostAmount(e.target.value)}
              className="w-28 bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
            />
            <label className="inline-flex items-center gap-1.5 text-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={syncToExpenses}
                onChange={(e) => setSyncToExpenses(e.target.checked)}
              />
              <span>Записать в расходы</span>
            </label>
          </div>

          <input
            type="text"
            placeholder="Код брони или текст QR (опционально)"
            value={qrPayload}
            onChange={(e) => setQrPayload(e.target.value)}
            className="w-full bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
          />

          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              type="file"
              data-testid="ticket-file-input"
              accept=".pdf,.png,.jpg,.jpeg,.webp"
              onChange={(e) => setPendingFile(e.target.files?.[0] || null)}
              className="text-[11px] text-muted-foreground"
            />
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={isSubmitting}
                data-testid="save-ticket-btn"
                onClick={handleCreateTicket}
                className="px-3 py-1.5 rounded-lg bg-accent text-accent-foreground font-semibold"
              >
                Сохранить
              </button>
              <button
                type="button"
                onClick={() => setIsAdding(false)}
                className="px-2 py-1.5 text-muted-foreground hover:text-foreground"
              >
                Отмена
              </button>
            </div>
          </div>
        </div>
      )}

      {tickets.length === 0 && !isAdding && (
        <p className="text-[11px] text-muted-foreground">
          Нет сохраненных билетов. Загрузите PDF или QR-код, чтобы открыть его на турникете без интернета.
        </p>
      )}

      <div className="space-y-2">
        {tickets.map((tk) => {
          const fileUrl = getTicketFileDownloadUrl(tripSlug, tk.id);
          const isOfflineReady = Boolean(cachedUrls[fileUrl]);
          return (
            <div
              key={tk.id}
              data-testid={`ticket-item-${tk.id}`}
              className="p-2.5 rounded-xl bg-card border border-border space-y-1.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                  <CheckCircle2 className="w-3.5 h-3.5 text-green-500" />
                  <span>
                    {tk.status === "purchased"
                      ? "Куплен"
                      : tk.status === "need_to_buy"
                        ? "Нужно купить"
                        : "Вход свободный"}
                  </span>
                  {tk.slot_time && (
                    <span className="px-1.5 py-0.5 rounded bg-surface border border-border text-primary">
                      {tk.slot_date ? `${tk.slot_date} ` : ""}
                      {tk.slot_time}
                    </span>
                  )}
                  {tk.cost_amount ? (
                    <span className="text-muted-foreground">
                      • {tk.cost_amount} {tk.cost_currency}
                    </span>
                  ) : null}
                </span>

                <div className="flex items-center gap-1.5">
                  {isOfflineReady && (
                    <span
                      data-testid={`ticket-offline-badge-${tk.id}`}
                      title="Файл сохранен в Cache Storage для офлайн-доступа"
                      className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-surface border border-border text-green-500 text-[10px] font-semibold"
                    >
                      <WifiOff className="w-3 h-3" />
                      <span>Офлайн</span>
                    </span>
                  )}
                  <button
                    type="button"
                    aria-label="Удалить билет"
                    onClick={() => handleDelete(tk.id)}
                    className="p-1 text-muted-foreground hover:text-red-500"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {tk.qr_payload && (
                <div className="px-2 py-1 rounded-lg bg-surface border border-border font-mono text-[11px] text-foreground flex items-center gap-1.5">
                  <QrCode className="w-3.5 h-3.5 text-primary shrink-0" />
                  <span className="break-all">{tk.qr_payload}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                {tk.file_path ? (
                  <button
                    type="button"
                    data-testid={`open-ticket-file-${tk.id}`}
                    onClick={() => openTicketOfflineFirst(fileUrl)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-accent text-accent-foreground font-semibold"
                  >
                    <Eye className="w-3.5 h-3.5" />
                    <span>Открыть PDF / QR</span>
                  </button>
                ) : (
                  <label className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-semibold cursor-pointer">
                    <FileUp className="w-3.5 h-3.5" />
                    <span>Прикрепить PDF / QR</span>
                    <input
                      type="file"
                      accept=".pdf,.png,.jpg,.jpeg,.webp"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void handleUploadForExisting(tk.id, f);
                      }}
                    />
                  </label>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Встроенный просмотрщик закэшированного PDF или изображения QR */}
      {activeViewerUrl && (
        <div
          data-testid="ticket-offline-viewer-modal"
          className="fixed inset-0 z-[1300] bg-background/90 backdrop-blur-sm flex items-center justify-center p-3"
        >
          <div className="w-full max-w-2xl rounded-2xl bg-card border border-border shadow-xl p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-foreground">
                Просмотр билета (из локального офлайн-кэша)
              </span>
              <button
                type="button"
                onClick={closeViewer}
                className="p-1 rounded-lg bg-surface text-foreground"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {activeViewerMime.includes("pdf") ? (
              <iframe
                title="PDF билет"
                src={activeViewerUrl}
                className="w-full h-[70vh] rounded-xl border border-border bg-surface"
              />
            ) : (
              <img
                src={activeViewerUrl}
                alt="QR-код билета"
                className="max-h-[70vh] mx-auto rounded-xl border border-border object-contain"
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
};
