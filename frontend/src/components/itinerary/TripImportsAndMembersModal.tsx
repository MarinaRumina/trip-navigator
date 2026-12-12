/**
 * Компактная модалка импорта данных, броней, настроек карты и участников поездки (`TripImportsAndMembersModal`).
 *
 * Соблюдает стандарты `.antigravityrules`:
 * - Контекстные подписи кнопок: «Загрузить список» vs «Обновить список» и «Загрузить брони» vs «Обновить брони»;
 * - Прямой серверный поток OAuth (`consent-url` -> `GET /api/auth/google/callback` -> возврат во фронтенд)
 *   с явным бейджем подключения и блокировкой кнопки синхронизации броней до подключения аккаунта;
 * - Блокировка повторной отправки (`disabled`) + спиннер и статус процесса + человекочитаемые ошибки;
 * - Управление ролями и удаление участников поездки (`trip_members`).
 */
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarCheck,
  CheckCircle2,
  FileUp,
  Link2,
  Loader2,
  Map,
  Plus,
  RefreshCw,
  Settings,
  Sparkles,
  Trash2,
  Upload,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { importKmlFile } from "../../api";
import {
  addTripMemberByEmail,
  createTripBookingManual,
  deduplicateTripBookings,
  deleteTripBooking,
  fetchGoogleOfflineConsentUrl,
  fetchTripMembersList,
  importTripBookingDocument,
  patchTripBooking,
  reconcileTripIntegrityApi,
  removeTripMemberById,
  resolveTripBookingImport,
  syncGoogleMapsSavedList,
  syncTripBookingsFromGoogle,
  updateTripMemberRole,
} from "../../services/ticketsAndImportsApi";
import { TripSettings, UserAccount } from "../../types";
import {
  BookingConflictItem,
  BookingItem,
  MapProviderId,
  TripMemberItem,
} from "../../types/cityMode";
import { extractApiErrorMessage } from "../../utils/apiError";
import {
  compressImageForUpload,
  extractFileFromDragData,
  extractImageFromClipboardEvent,
} from "../../utils/imagePasteAndCompress";
import { BookingCardRow } from "./BookingCardRow";
import { BookingConflictResolutionModal } from "./BookingConflictResolutionModal";
import { BookingEditModal } from "./BookingEditModal";
import { ScheduleImportPanel } from "./ScheduleImportPanel";
import { ScreenshotAttachmentBar } from "./ScreenshotAttachmentBar";

export interface TripImportsAndMembersModalProps {
  isOpen: boolean;
  tripSlug: string;
  activeDayNumber?: number;
  trip?: TripSettings | null;
  userAccount?: UserAccount | null;
  activeUserName?: string;
  hasGoogleListPlaces?: boolean;
  initialSavedListUrl?: string | null;
  mapProvider: MapProviderId;
  bookings: BookingItem[];
  bookingConflicts: BookingConflictItem[];
  onClose: () => void;
  onChangeMapProvider: (provider: MapProviderId) => Promise<void>;
  onOpenTripSettingsModal?: () => void;
  onDataSynced: () => Promise<void>;
  onNotify: (msg: string) => void;
}

/**
 * Рендерит модальное окно импорта списков, броней и управления участниками поездки.
 */
export const TripImportsAndMembersModal: React.FC<
  TripImportsAndMembersModalProps
> = ({
  isOpen,
  tripSlug,
  activeDayNumber = 1,
  trip,
  userAccount,
  activeUserName = "Путешественник",
  hasGoogleListPlaces = false,
  initialSavedListUrl,
  mapProvider,
  bookings,
  bookingConflicts,
  onClose,
  onChangeMapProvider,
  onOpenTripSettingsModal,
  onDataSynced,
  onNotify,
}) => {
  const [savedListUrl, setSavedListUrl] = useState(initialSavedListUrl || "");
  const [kmlFile, setKmlFile] = useState<File | null>(null);
  const [voucherText, setVoucherText] = useState("");
  const [voucherFile, setVoucherFile] = useState<File | null>(null);
  const [localBookings, setLocalBookings] = useState<BookingItem[]>(bookings);
  const [editingBooking, setEditingBooking] = useState<BookingItem | null>(null);
  const [isCreateBookingOpen, setIsCreateBookingOpen] = useState(false);
  const [conflictResolution, setConflictResolution] = useState<{
    existingCandidates: BookingItem[];
    proposedBooking: Record<string, unknown>;
    changedFieldsSummary: string[];
  } | null>(null);
  const [editFocusField, setEditFocusField] = useState<"checkin_time" | null>(null);
  const [members, setMembers] = useState<TripMemberItem[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"editor" | "viewer">("editor");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [lastFeedback, setLastFeedback] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);
  const [syncedListInSession, setSyncedListInSession] = useState(false);
  const [syncedBookingsInSession, setSyncedBookingsInSession] = useState(false);

  useEffect(() => {
    setLocalBookings(bookings);
  }, [bookings]);

  useEffect(() => {
    setSavedListUrl(initialSavedListUrl || "");
  }, [initialSavedListUrl]);

  useEffect(() => {
    if (!isOpen) return;
    setStatusMessage(null);
    setLastFeedback(null);
    fetchTripMembersList(tripSlug)
      .then(setMembers)
      .catch(() => setMembers([]));
  }, [isOpen, tripSlug]);

  if (!isOpen) return null;

  const isGoogleConnected = Boolean(userAccount?.has_google_sync_token);
  const hasPreviousListSync = Boolean(
    syncedListInSession || trip?.last_list_sync_at || hasGoogleListPlaces
  );
  const hasPreviousBookingSync = Boolean(
    syncedBookingsInSession ||
      trip?.last_booking_sync_at ||
      bookings.length > 0
  );

  const listButtonLabel = hasPreviousListSync
    ? "Обновить список"
    : "Загрузить список";
  const bookingsButtonLabel = hasPreviousBookingSync
    ? "Обновить брони"
    : "Загрузить брони";

  const handleSyncSavedList = async () => {
    if (!savedListUrl.trim()) return;
    setBusyKey("list");
    setStatusMessage("Загружаем места из списка Google Maps...");
    try {
      const res = await syncGoogleMapsSavedList(tripSlug, savedListUrl.trim());
      setSyncedListInSession(true);
      const msg =
        res.created_count > 0
          ? `Список загружен: новых мест ${res.created_count}, уже были в поездке ${res.skipped_existing_count}`
          : `Новых мест нет: все точки из списка (${res.skipped_existing_count}) уже есть в поездке`;
      setLastFeedback({ tone: "success", text: msg });
      onNotify(msg);
      await onDataSynced();
    } catch (e) {
      const errText = `Не удалось загрузить список: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleOpenConsent = async () => {
    setBusyKey("consent");
    setStatusMessage("Открываем экран подключения Google OAuth...");
    try {
      const res = await fetchGoogleOfflineConsentUrl({
        loginHint: userAccount?.email || undefined,
        frontendOrigin: window.location.origin,
        tripSlug,
      });
      window.location.assign(res.authorization_url);
    } catch (e) {
      onNotify(
        `Не удалось получить ссылку Google OAuth: ${extractApiErrorMessage(e)}`
      );
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleSyncGoogleBookings = async () => {
    setBusyKey("bookings");
    setStatusMessage("Проверяем письма Gmail, билеты и события Google Calendar...");
    try {
      const res = await syncTripBookingsFromGoogle(tripSlug);
      setSyncedBookingsInSession(true);
      const ticketsCount = res.imported_tickets_count ?? 0;
      const ticketsSuffix =
        ticketsCount > 0 ? `, входных билетов в Ticket Vault: ${ticketsCount}` : "";
      const msg =
        res.imported_count > 0 || ticketsCount > 0
          ? `Загружено броней: ${res.imported_count}${ticketsSuffix} (склеено/пропущено дублей: ${res.skipped_duplicates})`
          : res.skipped_duplicates > 0
          ? `Новых броней нет (ранее загружено/склеено: ${res.skipped_duplicates})`
          : "Новых писем или событий бронирования на даты поездки не найдено";
      setLastFeedback({ tone: "success", text: msg });
      onNotify(msg);
      await onDataSynced();
    } catch (e) {
      const errText = `Ошибка загрузки броней: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleDeduplicateBookings = async () => {
    setBusyKey("dedup");
    setStatusMessage("Склеиваем дубли броней и синхронизируем точки жилья/узлов на карте...");
    try {
      const res = await deduplicateTripBookings(tripSlug);
      const msg =
        res.merged_duplicates_count > 0
          ? `Склеено дублей броней: ${res.merged_duplicates_count}`
          : "Дубликатов среди броней не обнаружено (жилье и узлы синхронизированы с картой)";
      setLastFeedback({ tone: "success", text: msg });
      onNotify(msg);
      await onDataSynced();
    } catch (e) {
      const errText = `Не удалось очистить дубли броней: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleImportVoucher = async () => {
    if (!voucherFile && !voucherText.trim()) return;
    setBusyKey("voucher");
    setStatusMessage("Распознаем бронь из документа или скриншота...");
    try {
      const preparedFile = voucherFile
        ? await compressImageForUpload(voucherFile)
        : null;
      const res = await importTripBookingDocument(tripSlug, {
        file: preparedFile,
        rawText: voucherText,
      });
      if (res.resolution_required && res.proposed_booking && res.existing_candidates) {
        setConflictResolution({
          existingCandidates: res.existing_candidates,
          proposedBooking: res.proposed_booking,
          changedFieldsSummary: res.changed_fields_summary || [],
        });
        setBusyKey(null);
        setStatusMessage(null);
        return;
      }
      setVoucherFile(null);
      setVoucherText("");
      if (res.booking) {
        setLocalBookings((prev) => {
          const exists = prev.some((b) => b.id === res.booking!.id);
          return exists
            ? prev.map((b) => (b.id === res.booking!.id ? res.booking! : b))
            : [...prev, res.booking!];
        });
      }
      const extendedNote = res.dates_extended
        ? " (даты поездки автоматически расширены под новую бронь)"
        : "";
      const bookingTitle = res.booking?.title || "Бронь";
      const okMsg = res.ticket_ingested
        ? `Входной билет «${bookingTitle}» сохранен в Ticket Vault, добавлен в расходы и поставлен в слот нужного дня`
        : `Бронь «${bookingTitle}» сохранена и привязана к дням${extendedNote}`;
      setLastFeedback({ tone: "success", text: okMsg });
      onNotify(okMsg);
      await onDataSynced();
    } catch (e) {
      const errText = `Ошибка разбора ваучера: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleResolveImportConflict = async (params: {
    keepExistingIds: number[];
    removeExistingIds: number[];
    cancelExistingIds?: number[];
    includeNew: boolean;
  }) => {
    if (!conflictResolution) return;
    setBusyKey("resolve-import");
    try {
      const res = await resolveTripBookingImport(tripSlug, {
        keep_existing_ids: params.keepExistingIds,
        remove_existing_ids: params.removeExistingIds,
        cancel_existing_ids: params.cancelExistingIds || [],
        include_new: params.includeNew,
        proposed_booking: conflictResolution.proposedBooking,
      });
      setLocalBookings(res.items);
      setConflictResolution(null);
      setVoucherFile(null);
      setVoucherText("");
      const okMsg = res.booking
        ? `Выбор применен: «${res.booking.title}» обновлен в маршруте и бронях`
        : "Выбор броней применен";
      setLastFeedback({ tone: "success", text: okMsg });
      onNotify(okMsg);
      await onDataSynced();
    } catch (e) {
      const errText = `Не удалось применить выбор броней: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
    }
  };

  const handleReconcileIntegrity = async () => {
    setBusyKey("reconcile");
    setStatusMessage("Сверяем логистику, склеиваем дубли мест и обновляем слоты...");
    try {
      const res = await reconcileTripIntegrityApi(tripSlug);
      const msg = `Сверка завершена: склеено дублей мест ${res.merged_duplicate_places}, убрано лишних слотов ${res.removed_duplicate_stops}, отменено старых рейсов ${res.cancelled_old_flights}`;
      setLastFeedback({ tone: "success", text: msg });
      onNotify(msg);
      await onDataSynced();
    } catch (e) {
      const errText = `Ошибка сверки логистики: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
      setStatusMessage(null);
    }
  };

  const handleSaveEditedBooking = async (
    bookingId: number | null,
    payload: Record<string, unknown>
  ) => {
    setBusyKey(bookingId ? `edit-booking-${bookingId}` : "create-booking");
    try {
      if (bookingId === null) {
        const res = await createTripBookingManual(tripSlug, payload);
        setLocalBookings((prev) => [...prev, res.booking]);
        setIsCreateBookingOpen(false);
        const okMsg = `Бронь «${res.booking.title}» добавлена и привязана к дням`;
        setLastFeedback({ tone: "success", text: okMsg });
        onNotify(okMsg);
      } else {
        const res = await patchTripBooking(tripSlug, bookingId, payload);
        setLocalBookings((prev) =>
          prev.map((b) => (b.id === bookingId ? res.booking : b))
        );
        setEditingBooking(null);
        setEditFocusField(null);
        const okMsg = "Бронь обновлена, якоря и слоты пересчитаны";
        setLastFeedback({ tone: "success", text: okMsg });
        onNotify(okMsg);
      }
      await onDataSynced();
    } catch (e) {
      const errText = `Не удалось сохранить бронь: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
    }
  };

  const handleDeleteBooking = async (bookingId: number) => {
    setBusyKey(`delete-booking-${bookingId}`);
    try {
      await deleteTripBooking(tripSlug, bookingId);
      setLocalBookings((prev) => prev.filter((b) => b.id !== bookingId));
      const okMsg = "Бронь удалена, календарь дней обновлен";
      setLastFeedback({ tone: "success", text: okMsg });
      onNotify(okMsg);
      await onDataSynced();
    } catch (e) {
      const errText = `Не удалось удалить бронь: ${extractApiErrorMessage(e)}`;
      setLastFeedback({ tone: "error", text: errText });
      onNotify(errText);
    } finally {
      setBusyKey(null);
    }
  };

  const handleResolveDraftConflict = async (draftBookingId: number) => {
    setBusyKey(`conflict-${draftBookingId}`);
    try {
      await patchTripBooking(tripSlug, draftBookingId, { status: "cancelled" });
      onNotify("Черновой отель скрыт в пользу подтвержденной брони");
      await onDataSynced();
    } catch (e) {
      onNotify(`Не удалось обновить бронь: ${extractApiErrorMessage(e)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleInviteMember = async () => {
    if (!inviteEmail.trim()) return;
    setBusyKey("invite");
    try {
      const added = await addTripMemberByEmail(
        tripSlug,
        inviteEmail.trim(),
        inviteRole
      );
      setMembers((prev) => {
        const exists = prev.some((m) => m.user_id === added.user_id);
        return exists
          ? prev.map((m) => (m.user_id === added.user_id ? added : m))
          : [...prev, added];
      });
      setInviteEmail("");
      onNotify(`Участник ${added.email} добавлен (${added.role})`);
    } catch (e) {
      onNotify(`Не удалось добавить участника: ${extractApiErrorMessage(e)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRoleChange = async (
    targetUserId: number,
    nextRole: "owner" | "editor" | "viewer"
  ) => {
    setBusyKey(`role-${targetUserId}`);
    try {
      const updated = await updateTripMemberRole(
        tripSlug,
        targetUserId,
        nextRole
      );
      setMembers((prev) =>
        prev.map((m) => (m.user_id === targetUserId ? updated : m))
      );
      onNotify(`Роль участника ${updated.name} изменена на ${updated.role}`);
    } catch (e) {
      onNotify(`Не удалось сменить роль: ${extractApiErrorMessage(e)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRemoveMember = async (member: TripMemberItem) => {
    setBusyKey(`remove-${member.user_id}`);
    try {
      await removeTripMemberById(tripSlug, member.user_id);
      setMembers((prev) => prev.filter((m) => m.user_id !== member.user_id));
      onNotify(`Участник ${member.name} удален из поездки`);
    } catch (e) {
      onNotify(`Не удалось удалить участника: ${extractApiErrorMessage(e)}`);
    } finally {
      setBusyKey(null);
    }
  };

  const isAnyBusy = busyKey !== null;

  return (
    <div
      data-testid="trip-imports-members-modal"
      className="fixed inset-0 z-[1200] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-xl max-h-[88vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-xl p-4 space-y-4 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-2.5 gap-2">
          <h2 className="text-sm font-bold text-foreground">
            Импорт данных, Брони и Участники поездки
          </h2>
          <div className="flex items-center gap-1.5 flex-wrap">
            {onOpenTripSettingsModal && (
              <button
                type="button"
                data-testid="open-trip-edit-from-imports-btn"
                onClick={() => {
                  onClose();
                  onOpenTripSettingsModal();
                }}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-semibold"
              >
                <Settings className="w-3.5 h-3.5 text-primary" />
                <span>Настройки поездки</span>
              </button>
            )}
            <button
              type="button"
              aria-label="Закрыть окно импорта"
              onClick={onClose}
              className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {statusMessage && (
          <div
            role="status"
            data-testid="imports-async-status-banner"
            className="p-2.5 rounded-xl bg-surface border border-border inline-flex items-center gap-2 text-primary font-semibold w-full"
          >
            <Loader2 className="w-4 h-4 animate-spin shrink-0" />
            <span>{statusMessage}</span>
          </div>
        )}

        {lastFeedback && !statusMessage && (
          <div
            data-testid="imports-inline-feedback-block"
            data-tone={lastFeedback.tone}
            className={`p-3 rounded-xl border flex items-start justify-between gap-2 ${
              lastFeedback.tone === "error"
                ? "bg-red-500/10 border-red-500/50 text-foreground"
                : "bg-surface border-primary/50 text-foreground"
            }`}
          >
            <div className="flex items-start gap-2 min-w-0 flex-1">
              {lastFeedback.tone === "error" ? (
                <AlertTriangle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
              ) : (
                <CheckCircle2 className="w-4 h-4 text-green-500 shrink-0 mt-0.5" />
              )}
              <div className="whitespace-pre-wrap break-words leading-relaxed font-medium">
                {lastFeedback.text}
              </div>
            </div>
            <button
              type="button"
              aria-label="Скрыть сообщение импорта"
              onClick={() => setLastFeedback(null)}
              className="p-0.5 text-muted-foreground hover:text-foreground shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* 1. Провайдер карты поездки */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
              <Map className="w-3.5 h-3.5 text-primary" />
              <span>Движок карты по умолчанию</span>
            </span>
            <div className="inline-flex rounded-lg bg-card border border-border p-0.5">
              {(["google", "leaflet"] as MapProviderId[]).map((prov) => (
                <button
                  key={prov}
                  type="button"
                  disabled={isAnyBusy}
                  onClick={() => void onChangeMapProvider(prov)}
                  className={`px-2.5 py-1 rounded-md font-semibold ${
                    mapProvider === prov
                      ? "bg-accent text-accent-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {prov === "google" ? "Google Maps" : "Leaflet / OSM"}
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* 2. Папка сохраненных мест Google Maps + KML/KMZ */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2">
          <div className="inline-flex items-center gap-1.5 font-bold text-foreground">
            <Link2 className="w-3.5 h-3.5 text-primary" />
            <span>Папка сохраненных мест Google Maps</span>
          </div>
          <div className="flex items-center gap-1.5">
            <input
              type="url"
              data-testid="google-saved-list-url-input"
              value={savedListUrl}
              onChange={(e) => setSavedListUrl(e.target.value)}
              placeholder="https://maps.app.goo.gl/... (Поделиться списком)"
              className="flex-1 bg-card text-foreground border border-border rounded-xl px-2.5 py-1.5"
            />
            <button
              type="button"
              data-testid="sync-google-list-submit-btn"
              disabled={isAnyBusy || !savedListUrl.trim()}
              onClick={handleSyncSavedList}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
            >
              {busyKey === "list" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : hasPreviousListSync ? (
                <RefreshCw className="w-3.5 h-3.5" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              <span>{listButtonLabel}</span>
            </button>
          </div>

          <div className="pt-2 border-t border-border flex flex-wrap items-center justify-between gap-2">
            <input
              type="file"
              data-testid="modal-kml-kmz-input"
              accept=".kml,.kmz"
              onChange={(e) => setKmlFile(e.target.files?.[0] || null)}
              className="text-[11px] text-muted-foreground"
            />
            <button
              type="button"
              disabled={isAnyBusy || !kmlFile}
              onClick={async () => {
                if (!kmlFile) return;
                setBusyKey("kml");
                setStatusMessage(`Импортируем точки из «${kmlFile.name}»...`);
                try {
                  const res = await importKmlFile(
                    tripSlug,
                    kmlFile,
                    activeUserName
                  );
                  setKmlFile(null);
                  const okMsg = `KML/KMZ импортирован в пул опций: новых ${res.created}, обновлено ${res.updated}`;
                  setLastFeedback({ tone: "success", text: okMsg });
                  onNotify(okMsg);
                  await onDataSynced();
                } catch (err) {
                  const errText = `Ошибка KML/KMZ: ${extractApiErrorMessage(err)}`;
                  setLastFeedback({ tone: "error", text: errText });
                  onNotify(errText);
                } finally {
                  setBusyKey(null);
                  setStatusMessage(null);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-border font-semibold disabled:opacity-50"
            >
              {busyKey === "kml" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              <span>Импорт KML / KMZ</span>
            </button>
          </div>
        </section>

        {/* 3. Брони жилья и рейсов (Gmail / Calendar / PDF ваучер) */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="space-y-0.5">
              <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
                <CalendarCheck className="w-3.5 h-3.5 text-primary" />
                <span>Подтвержденные брони (жилье, перелеты, поезда)</span>
              </span>
              <div data-testid="google-oauth-connection-badge">
                {isGoogleConnected ? (
                  <span className="inline-flex items-center gap-1 text-[11px] text-green-500 font-semibold">
                    <CheckCircle2 className="w-3 h-3 shrink-0" />
                    <span>Подключено: {userAccount?.email}</span>
                  </span>
                ) : (
                  <span className="text-[11px] text-muted-foreground">
                    Подключите аккаунт Google, чтобы автоматически загрузить брони из писем и календаря.
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                data-testid="connect-google-oauth-btn"
                disabled={isAnyBusy}
                onClick={handleOpenConsent}
                className="px-2.5 py-1.5 rounded-lg bg-card hover:bg-muted text-foreground border border-border font-semibold disabled:opacity-50"
              >
                {isGoogleConnected
                  ? "Переподключить Google"
                  : "Подключить Gmail/Calendar"}
              </button>
              <button
                type="button"
                data-testid="sync-google-bookings-btn"
                disabled={isAnyBusy || !isGoogleConnected}
                title={
                  isGoogleConnected
                    ? bookingsButtonLabel
                    : "Сначала подключите Gmail и Google Calendar"
                }
                onClick={handleSyncGoogleBookings}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-accent text-accent-foreground font-semibold disabled:opacity-50"
              >
                {busyKey === "bookings" ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : hasPreviousBookingSync ? (
                  <RefreshCw className="w-3.5 h-3.5" />
                ) : (
                  <Upload className="w-3.5 h-3.5" />
                )}
                <span>{bookingsButtonLabel}</span>
              </button>
            </div>
          </div>

          {/* Ручная загрузка PDF, скриншота (Cmd+V) или текста ваучера */}
          <div
            data-testid="voucher-import-dropzone"
            onPaste={(e) => {
              const pastedImg = extractImageFromClipboardEvent(
                e.nativeEvent as ClipboardEvent
              );
              if (pastedImg) {
                e.preventDefault();
                setVoucherFile(pastedImg);
              }
            }}
            onDragOver={(e) => {
              e.preventDefault();
            }}
            onDrop={(e) => {
              const dropped = extractFileFromDragData(e.dataTransfer, [
                "pdf",
                "txt",
                "eml",
                "html",
              ]);
              if (dropped) {
                e.preventDefault();
                setVoucherFile(dropped);
              }
            }}
            className="space-y-2 pt-2 border-t border-border"
          >
            <textarea
              rows={2}
              data-testid="voucher-raw-text-input"
              value={voucherText}
              onChange={(e) => setVoucherText(e.target.value)}
              placeholder="Вставьте текст подтверждения брони, перетащите файл или нажмите Cmd+V / Ctrl+V со скриншотом..."
              className="w-full bg-card text-foreground border border-border rounded-xl p-2"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <ScreenshotAttachmentBar
                file={voucherFile}
                accept=".pdf,.txt,.png,.jpg,.jpeg,.webp,.gif"
                disabled={isAnyBusy}
                testIdPrefix="voucher"
                onSelectFile={setVoucherFile}
              />
              <button
                type="button"
                data-testid="voucher-import-submit-btn"
                disabled={isAnyBusy || (!voucherFile && !voucherText.trim())}
                onClick={handleImportVoucher}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold disabled:opacity-50"
              >
                {busyKey === "voucher" ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <FileUp className="w-3.5 h-3.5" />
                )}
                <span>Разобрать ваучер</span>
              </button>
            </div>
          </div>

          {/* Конфликты черновых отелей */}
          {bookingConflicts.map((cf, idx) => (
            <div
              key={idx}
              data-testid={`booking-conflict-${idx}`}
              className="p-2 rounded-xl bg-card border border-amber-500/60 flex items-center justify-between gap-2"
            >
              <div className="flex items-start gap-1.5 text-amber-500">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span>
                  Конфликт жилья ({cf.overlap_dates}): черновик «{cf.draft_title}» пересекается с подтвержденной бронью «{cf.confirmed_title}»
                </span>
              </div>
              {cf.draft_booking_id && (
                <button
                  type="button"
                  disabled={isAnyBusy}
                  onClick={() =>
                    handleResolveDraftConflict(cf.draft_booking_id!)
                  }
                  className="px-2 py-1 rounded-lg bg-accent text-accent-foreground font-semibold shrink-0 disabled:opacity-50"
                >
                  Скрыть черновик
                </button>
              )}
            </div>
          ))}

          {/* Список активных и исторических броней с профильными иконками и сверкой целостности */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <button
              type="button"
              data-testid="add-manual-booking-btn"
              disabled={isAnyBusy}
              onClick={() => setIsCreateBookingOpen(true)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border text-[11px] font-semibold disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Добавить бронь / переезд вручную</span>
            </button>
            <button
              type="button"
              data-testid="reconcile-trip-integrity-btn"
              disabled={isAnyBusy}
              onClick={() => void handleReconcileIntegrity()}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border text-[11px] font-semibold disabled:opacity-50"
            >
              <Sparkles className="w-3.5 h-3.5 text-primary" />
              <span>Сверить логистику и убрать дубли</span>
            </button>
          </div>
          {localBookings.length > 0 && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold text-muted-foreground">
                  Активные брони и история ({localBookings.filter((b) => b.status !== "cancelled").length} активн.)
                </span>
                {localBookings.filter((b) => b.status !== "cancelled").length > 1 && (
                  <button
                    type="button"
                    data-testid="deduplicate-bookings-btn"
                    disabled={isAnyBusy}
                    onClick={handleDeduplicateBookings}
                    className="px-2 py-0.5 rounded-md bg-card hover:bg-muted text-primary border border-border text-[11px] font-semibold disabled:opacity-50"
                  >
                    Склеить дубли
                  </button>
                )}
              </div>
              <div className="space-y-1.5 max-h-60 overflow-y-auto">
                {[...localBookings]
                  .sort((a, b) => (a.status === "cancelled" ? 1 : 0) - (b.status === "cancelled" ? 1 : 0))
                  .map((b) => (
                    <BookingCardRow
                      key={b.id}
                      booking={b}
                      disabled={isAnyBusy}
                      onEdit={(bk, focusField) => {
                        setEditingBooking(bk);
                        setEditFocusField(focusField ?? null);
                      }}
                      onDelete={handleDeleteBooking}
                    />
                  ))}
              </div>
            </div>
          )}
        </section>

        {/* 3.5. Автораспределение расписания по дням (Текст, .txt, .docx, .pdf, Google Docs) с приоритетом броней */}
        <ScheduleImportPanel
          tripSlug={tripSlug}
          activeDayNumber={activeDayNumber}
          externalBusy={isAnyBusy}
          onScheduleApplied={async (summaryText) => {
            setLastFeedback({ tone: "success", text: summaryText });
            onNotify(summaryText);
            await onDataSynced();
          }}
          onError={(errText) => {
            setLastFeedback({ tone: "error", text: errText });
            onNotify(errText);
          }}
        />

        {/* 4. Участники поездки (trip_members): роли и удаление */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2">
          <div className="inline-flex items-center gap-1.5 font-bold text-foreground">
            <Users className="w-3.5 h-3.5 text-primary" />
            <span>Участники поездки ({members.length})</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              type="email"
              value={inviteEmail}
              onChange={(e) => setInviteEmail(e.target.value)}
              placeholder="email@gmail.com"
              className="flex-1 min-w-[160px] bg-card text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
            <select
              value={inviteRole}
              onChange={(e) =>
                setInviteRole(e.target.value as "editor" | "viewer")
              }
              className="bg-card text-foreground border border-border rounded-lg px-2 py-1.5"
            >
              <option value="editor">Редактор</option>
              <option value="viewer">Просмотр</option>
            </select>
            <button
              type="button"
              disabled={isAnyBusy || !inviteEmail.trim()}
              onClick={handleInviteMember}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-accent text-accent-foreground font-semibold disabled:opacity-50"
            >
              {busyKey === "invite" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <UserPlus className="w-3.5 h-3.5" />
              )}
              <span>Добавить</span>
            </button>
          </div>
          {members.length > 0 && (
            <div className="space-y-1 pt-1">
              {members.map((m) => (
                <div
                  key={m.user_id}
                  className="px-2.5 py-1.5 rounded-lg bg-card border border-border flex items-center justify-between gap-2"
                >
                  <div className="min-w-0 truncate">
                    <span className="font-semibold text-foreground">
                      {m.name}
                    </span>{" "}
                    <span className="text-muted-foreground">({m.email})</span>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <select
                      value={m.role}
                      disabled={isAnyBusy}
                      onChange={(e) =>
                        void handleRoleChange(
                          m.user_id,
                          e.target.value as "owner" | "editor" | "viewer"
                        )
                      }
                      className="bg-surface text-foreground border border-border rounded-md px-1.5 py-0.5 text-[11px]"
                    >
                      <option value="owner">Владелец</option>
                      <option value="editor">Редактор</option>
                      <option value="viewer">Просмотр</option>
                    </select>
                    <button
                      type="button"
                      aria-label={`Удалить ${m.name}`}
                      disabled={isAnyBusy}
                      onClick={() => void handleRemoveMember(m)}
                      className="p-1 rounded-md bg-surface hover:bg-muted text-red-500 border border-border disabled:opacity-50"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <BookingEditModal
        booking={editingBooking}
        isCreateOpen={isCreateBookingOpen}
        defaultDate={trip?.start_date || ""}
        initialFocusField={editFocusField}
        isSaving={
          busyKey === "create-booking" ||
          (editingBooking ? busyKey === `edit-booking-${editingBooking.id}` : false)
        }
        onClose={() => {
          setEditingBooking(null);
          setIsCreateBookingOpen(false);
          setEditFocusField(null);
        }}
        onSave={handleSaveEditedBooking}
      />

      <BookingConflictResolutionModal
        isOpen={conflictResolution !== null}
        existingCandidates={conflictResolution?.existingCandidates || []}
        proposedBooking={conflictResolution?.proposedBooking || null}
        changedFieldsSummary={conflictResolution?.changedFieldsSummary || []}
        isResolving={busyKey === "resolve-import"}
        onClose={() => setConflictResolution(null)}
        onResolve={handleResolveImportConflict}
      />
    </div>
  );
};
