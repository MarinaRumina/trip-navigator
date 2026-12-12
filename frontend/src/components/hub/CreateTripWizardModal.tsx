/**
 * Двухшаговый модальный Визард создания новой поездки (`CreateTripWizardModal`) с контролем дубликатов `409 Conflict`:
 * - Шаг 1 (Параметры): название, базовый город (живой автопоиск `base_lat/lng` и `timezone`),
 *   даты `start_date..end_date`, режим (`Городской / City` по умолчанию или `Автомаршрут / Roadtrip`),
 *   валюта и приглашение участников `trip_members`.
 *   При `HTTP 409 Conflict` показывает диалог выбора: «Открыть существующую поездку» или «Создать еще одну с таким же именем».
 * - Шаг 2 (Импорт данных):
 *   1) Публичная ссылка на список сохраненных мест Google Maps (`sync-google-list`);
 *   2) Файл `.kml` / `.kmz` (сохраняет точки в пул опций с `user_notes` за 0 платных вызовов);
 *   3) Подключение и импорт подтвержденных броней из Gmail / Google Calendar (`sync-google`) или PDF/текста ваучера.
 */
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarCheck,
  CalendarDays,
  Car,
  CheckCircle2,
  FileUp,
  FolderPlus,
  Landmark,
  Link2,
  Loader2,
  MapPin,
  Upload,
  Users,
  X,
} from "lucide-react";
import { createNewTrip, importKmlFile } from "../../api";
import { fetchCityPresets } from "../../services/cityModeApi";
import {
  fetchGoogleOfflineConsentUrl,
  importTripBookingDocument,
  syncGoogleMapsSavedList,
  syncTripBookingsFromGoogle,
} from "../../services/ticketsAndImportsApi";
import { CurrencyCode, TripSettings, UserAccount } from "../../types";
import { CityPresetItem } from "../../types/cityMode";
import {
  ApiHttpError,
  extractApiErrorMessage,
  resolveBrowserTimezone,
} from "../../utils/apiError";
import { getLocalTodayIso } from "../../utils/tripSelection";
import {
  compressImageForUpload,
  extractFileFromDragData,
  extractImageFromClipboardEvent,
} from "../../utils/imagePasteAndCompress";
import { ScheduleImportPanel } from "../itinerary/ScheduleImportPanel";
import { ScreenshotAttachmentBar } from "../itinerary/ScreenshotAttachmentBar";

export interface CreateTripWizardModalProps {
  isOpen: boolean;
  activeUserName: string;
  activeUserEmail?: string | null;
  userAccount?: UserAccount | null;
  onClose: () => void;
  onTripCreatedAndReady: (created: TripSettings) => Promise<void>;
  onOpenExistingTrip?: (existingSlug: string) => void;
  onNotify: (msg: string) => void;
}

function addDaysIso(baseIso: string, addDays: number): string {
  const [y, m, d] = baseIso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, (m || 1) - 1, (d || 1) + addDays));
  return dt.toISOString().slice(0, 10);
}

/**
 * Рендерит 2-шаговый модальный визард «Новая поездка».
 */
export const CreateTripWizardModal: React.FC<CreateTripWizardModalProps> = ({
  isOpen,
  activeUserName,
  activeUserEmail,
  userAccount,
  onClose,
  onTripCreatedAndReady,
  onOpenExistingTrip,
  onNotify,
}) => {
  const defaultStart = addDaysIso(getLocalTodayIso(), 14);
  const defaultEnd = addDaysIso(defaultStart, 4);

  const [step, setStep] = useState<1 | 2>(1);
  const [createdTrip, setCreatedTrip] = useState<TripSettings | null>(null);

  // Поля Шага 1
  const [name, setName] = useState("");
  const [tripMode, setTripMode] = useState<"city" | "roadtrip">("city");
  const [cityQuery, setCityQuery] = useState("");
  const [cityPresets, setCityPresets] = useState<CityPresetItem[]>([]);
  const [selectedCity, setSelectedCity] = useState<CityPresetItem | null>(null);
  const [startDate, setStartDate] = useState(defaultStart);
  const [endDate, setEndDate] = useState(defaultEnd);
  const [currency, setCurrency] = useState<CurrencyCode>("EUR");
  const [memberEmailsRaw, setMemberEmailsRaw] = useState("");
  const [isCreating, setIsCreating] = useState(false);
  const [duplicateConflictTrip, setDuplicateConflictTrip] =
    useState<TripSettings | null>(null);
  const [duplicateConflictMessage, setDuplicateConflictMessage] = useState("");

  // Поля Шага 2 (Импорт)
  const [importTab, setImportTab] = useState<
    "google_list" | "kml" | "bookings" | "schedule"
  >("google_list");
  const [googleListUrl, setGoogleListUrl] = useState("");
  const [kmlFile, setKmlFile] = useState<File | null>(null);
  const [voucherText, setVoucherText] = useState("");
  const [voucherFile, setVoucherFile] = useState<File | null>(null);
  const [importBusyStatus, setImportBusyStatus] = useState<string | null>(null);
  const [hasLoadedListInWizard, setHasLoadedListInWizard] = useState(false);
  const [hasLoadedBookingsInWizard, setHasLoadedBookingsInWizard] =
    useState(false);
  const [importLog, setImportLog] = useState<string[]>([]);
  const [wizardErrorText, setWizardErrorText] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setStep(1);
    setCreatedTrip(null);
    setImportLog([]);
    setWizardErrorText(null);
    setDuplicateConflictTrip(null);
    setDuplicateConflictMessage("");
    setHasLoadedListInWizard(false);
    setHasLoadedBookingsInWizard(false);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || step !== 1) return;
    let cancelled = false;
    fetchCityPresets(cityQuery)
      .then((list) => {
        if (!cancelled) setCityPresets(list);
      })
      .catch(() => {
        if (!cancelled) setCityPresets([]);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, step, cityQuery]);

  if (!isOpen) return null;

  const isGoogleConnected = Boolean(userAccount?.has_google_sync_token);

  const handlePickCityPreset = (preset: CityPresetItem) => {
    setSelectedCity(preset);
    setCityQuery(`${preset.city}, ${preset.country}`);
    if (!name.trim()) {
      setName(`${preset.city} ${startDate.slice(0, 4)}`);
    }
  };

  const submitCreateTrip = async (confirmDuplicate: boolean) => {
    if (!name.trim()) return;
    setIsCreating(true);
    try {
      const emails = memberEmailsRaw
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter((s) => s.includes("@"));

      const created = await createNewTrip({
        name: name.trim(),
        trip_mode: tripMode,
        map_provider: tripMode === "city" ? "google" : "leaflet",
        base_city_name: selectedCity?.city || cityQuery.trim() || null,
        base_lat: selectedCity?.lat ?? null,
        base_lng: selectedCity?.lng ?? null,
        timezone: selectedCity?.timezone || resolveBrowserTimezone(),
        base_currency: currency,
        start_date: startDate,
        end_date: endDate < startDate ? startDate : endDate,
        creator_email: activeUserEmail || null,
        member_emails: emails,
        confirm_duplicate: confirmDuplicate,
      });

      setDuplicateConflictTrip(null);
      setDuplicateConflictMessage("");
      setCreatedTrip(created);
      setStep(2);
      onNotify(
        `Поездка «${created.name}» создана. Теперь можно загрузить места и брони.`
      );
    } catch (err) {
      if (err instanceof ApiHttpError && err.status === 409) {
        const detailRec =
          err.detail && typeof err.detail === "object"
            ? (err.detail as Record<string, unknown>)
            : {};
        const existing = detailRec.existing_trip as TripSettings | undefined;
        setDuplicateConflictTrip(existing || null);
        setDuplicateConflictMessage(err.message);
        return;
      }
      const errMsg = `Ошибка создания поездки: ${extractApiErrorMessage(err)}`;
      setWizardErrorText(errMsg);
      onNotify(errMsg);
    } finally {
      setIsCreating(false);
    }
  };

  const handleStep1Create = async (e: React.FormEvent) => {
    e.preventDefault();
    await submitCreateTrip(false);
  };

  const handleImportGoogleList = async () => {
    if (!createdTrip || !googleListUrl.trim()) return;
    setImportBusyStatus("Загружаем места из списка Google Maps...");
    try {
      const res = await syncGoogleMapsSavedList(
        createdTrip.slug,
        googleListUrl.trim()
      );
      setHasLoadedListInWizard(true);
      const summary =
        res.created_count > 0
          ? `Список Google Maps: добавлено ${res.created_count} мест (пропущено существующих: ${res.skipped_existing_count})`
          : `Все места из списка (${res.skipped_existing_count}) уже присутствуют в поездке`;
      setWizardErrorText(null);
      setImportLog((prev) => [...prev, summary]);
      onNotify(summary);
      setGoogleListUrl("");
    } catch (err) {
      const errMsg = `Не удалось загрузить список: ${extractApiErrorMessage(err)}`;
      setWizardErrorText(errMsg);
      onNotify(errMsg);
    } finally {
      setImportBusyStatus(null);
    }
  };

  const handleImportKmlOrKmz = async () => {
    if (!createdTrip || !kmlFile) return;
    setImportBusyStatus(`Разбираем файл «${kmlFile.name}»...`);
    try {
      const res = await importKmlFile(
        createdTrip.slug,
        kmlFile,
        activeUserName
      );
      const summary = `Файл ${kmlFile.name}: добавлено ${res.created} новых и обновлено ${res.updated} точек (0 платных вызовов)`;
      setWizardErrorText(null);
      setImportLog((prev) => [...prev, summary]);
      onNotify(summary);
      setKmlFile(null);
    } catch (err) {
      const errMsg = `Ошибка импорта KML/KMZ: ${extractApiErrorMessage(err)}`;
      setWizardErrorText(errMsg);
      onNotify(errMsg);
    } finally {
      setImportBusyStatus(null);
    }
  };

  const handleConnectGoogleOAuth = async () => {
    if (!createdTrip) return;
    setImportBusyStatus("Переходим к подключению Google...");
    try {
      const res = await fetchGoogleOfflineConsentUrl({
        loginHint: userAccount?.email || activeUserEmail || undefined,
        frontendOrigin: window.location.origin,
        tripSlug: createdTrip.slug,
      });
      window.location.assign(res.authorization_url);
    } catch (err) {
      onNotify(
        `Не удалось открыть авторизацию Google: ${extractApiErrorMessage(err)}`
      );
      setImportBusyStatus(null);
    }
  };

  const handleSyncGmailBookings = async () => {
    if (!createdTrip) return;
    setImportBusyStatus("Проверяем письма Gmail и события Google Calendar...");
    try {
      const res = await syncTripBookingsFromGoogle(createdTrip.slug);
      setHasLoadedBookingsInWizard(true);
      const summary =
        res.imported_count > 0
          ? `Gmail / Calendar: загружено новых броней ${res.imported_count}`
          : res.skipped_duplicates > 0
          ? `Новых броней нет (ранее загружено: ${res.skipped_duplicates})`
          : "Подтвержденных писем или событий бронирования на даты поездки не найдено";
      setWizardErrorText(null);
      setImportLog((prev) => [...prev, summary]);
      onNotify(summary);
    } catch (err) {
      const errMsg = `Ошибка загрузки броней: ${extractApiErrorMessage(err)}`;
      setWizardErrorText(errMsg);
      onNotify(errMsg);
    } finally {
      setImportBusyStatus(null);
    }
  };

  const handleImportVoucherDoc = async () => {
    if (!createdTrip || (!voucherFile && !voucherText.trim())) return;
    setImportBusyStatus("Распознаем данные ваучера...");
    try {
      const preparedFile = voucherFile
        ? await compressImageForUpload(voucherFile)
        : null;
      const res = await importTripBookingDocument(createdTrip.slug, {
        file: preparedFile,
        rawText: voucherText,
      });
      const bkTitle = res.booking?.title || "Бронь";
      const summary = res.ticket_ingested
        ? `Входной билет «${bkTitle}» сохранен в Ticket Vault, добавлен в расходы и поставлен в слот дня`
        : `Ваучер «${bkTitle}» сохранен и привязан к календарю дней`;
      setWizardErrorText(null);
      setImportLog((prev) => [...prev, summary]);
      onNotify(summary);
      setVoucherFile(null);
      setVoucherText("");
    } catch (err) {
      const errMsg = `Ошибка разбора ваучера: ${extractApiErrorMessage(err)}`;
      setWizardErrorText(errMsg);
      onNotify(errMsg);
    } finally {
      setImportBusyStatus(null);
    }
  };

  const handleFinishWizard = async () => {
    if (createdTrip) {
      await onTripCreatedAndReady(createdTrip);
    }
    onClose();
  };

  const isBusy = importBusyStatus !== null;

  return (
    <div
      data-testid="create-trip-wizard-modal"
      className="fixed inset-0 z-[1250] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-xl max-h-[90vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-2xl p-4 sm:p-5 space-y-4 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div className="inline-flex items-center gap-2 text-sm font-bold text-foreground">
            <FolderPlus className="w-4 h-4 text-primary" />
            <span>
              {step === 1
                ? "Новая поездка — Шаг 1 из 2: Параметры"
                : `Шаг 2 из 2: Импорт мест и броней («${createdTrip?.name}»)`}
            </span>
          </div>
          <button
            type="button"
            aria-label="Закрыть визард"
            onClick={() => (createdTrip ? void handleFinishWizard() : onClose())}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {step === 1 ? (
          <form onSubmit={handleStep1Create} className="space-y-3.5">
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                data-testid="wizard-mode-city"
                onClick={() => setTripMode("city")}
                className={`p-3 rounded-xl border text-start space-y-1 transition-colors ${
                  tripMode === "city"
                    ? "bg-accent text-accent-foreground border-border shadow-sm"
                    : "bg-surface text-foreground border-border hover:bg-muted"
                }`}
              >
                <div className="inline-flex items-center gap-1.5 font-bold">
                  <Landmark className="w-4 h-4 shrink-0" />
                  <span>Городской / City</span>
                </div>
                <p className="text-[11px] opacity-85">
                  Пешком, транспорт и такси, пул опций, сиеста и офлайн-билеты
                </p>
              </button>

              <button
                type="button"
                data-testid="wizard-mode-roadtrip"
                onClick={() => setTripMode("roadtrip")}
                className={`p-3 rounded-xl border text-start space-y-1 transition-colors ${
                  tripMode === "roadtrip"
                    ? "bg-accent text-accent-foreground border-border shadow-sm"
                    : "bg-surface text-foreground border-border hover:bg-muted"
                }`}
              >
                <div className="inline-flex items-center gap-1.5 font-bold">
                  <Car className="w-4 h-4 shrink-0" />
                  <span>Автомаршрут / Roadtrip</span>
                </div>
                <p className="text-[11px] opacity-85">
                  Линейный маршрут на авто (OSRM), связки с парковками и пит-стопы
                </p>
              </button>
            </div>

            <div className="space-y-1.5">
              <label className="font-bold text-foreground block">
                Базовый город (автопоиск координат и часового пояса)
              </label>
              <input
                type="text"
                data-testid="wizard-base-city-input"
                value={cityQuery}
                onChange={(e) => {
                  setCityQuery(e.target.value);
                  setSelectedCity(null);
                }}
                placeholder="Введите город на любом языке (RU / EN / עברית)..."
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2"
              />
              {cityPresets.length > 0 && !selectedCity && (
                <div className="flex flex-wrap gap-1.5 pt-0.5">
                  {cityPresets.slice(0, 6).map((pr) => (
                    <button
                      key={`${pr.city}-${pr.lat}`}
                      type="button"
                      data-testid={`wizard-city-preset-${pr.city}`}
                      onClick={() => handlePickCityPreset(pr)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-surface hover:bg-muted text-foreground border border-border text-[11px] font-semibold"
                    >
                      <MapPin className="w-3 h-3 text-primary" />
                      <span>
                        {pr.city} ({pr.timezone})
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="space-y-1">
              <label className="font-bold text-foreground block">
                Название поездки *
              </label>
              <input
                type="text"
                required
                data-testid="wizard-trip-name-input"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  setDuplicateConflictMessage("");
                }}
                placeholder="Введите название путешествия..."
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2 font-semibold"
              />
            </div>

            {/* Диалог подтверждения при HTTP 409 Conflict (дубликат имени поездки) */}
            {duplicateConflictMessage && (
              <div
                data-testid="wizard-duplicate-conflict-dialog"
                className="p-3 rounded-xl bg-surface border border-amber-500/70 space-y-2.5"
              >
                <div className="flex items-start gap-2 text-amber-500 font-semibold">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <span>
                    {duplicateConflictMessage} Открыть существующую поездку или создать еще одну с таким же именем?
                  </span>
                </div>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {duplicateConflictTrip && onOpenExistingTrip && (
                    <button
                      type="button"
                      data-testid="wizard-open-existing-trip-btn"
                      disabled={isCreating}
                      onClick={() => {
                        onOpenExistingTrip(duplicateConflictTrip.slug);
                        onClose();
                      }}
                      className="px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-border font-bold"
                    >
                      Открыть существующую
                    </button>
                  )}
                  <button
                    type="button"
                    data-testid="wizard-confirm-duplicate-btn"
                    disabled={isCreating}
                    onClick={() => void submitCreateTrip(true)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
                  >
                    {isCreating && (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    )}
                    <span>Создать еще одну с таким же именем</span>
                  </button>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <label className="space-y-1">
                <span className="font-bold text-foreground block">
                  Дата начала
                </span>
                <input
                  type="date"
                  data-testid="wizard-start-date-input"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="font-bold text-foreground block">
                  Дата окончания
                </span>
                <input
                  type="date"
                  data-testid="wizard-end-date-input"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="font-bold text-foreground block">Валюта</span>
                <select
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value as CurrencyCode)}
                  className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-2 font-semibold"
                >
                  <option value="EUR">EUR</option>
                  <option value="USD">USD</option>
                  <option value="ILS">ILS</option>
                </select>
              </label>
            </div>

            <div className="space-y-1">
              <label className="inline-flex items-center gap-1.5 font-bold text-foreground">
                <Users className="w-3.5 h-3.5 text-primary" />
                <span>
                  Участники поездки (email через запятую, опционально)
                </span>
              </label>
              <input
                type="text"
                value={memberEmailsRaw}
                onChange={(e) => setMemberEmailsRaw(e.target.value)}
                placeholder="partner@gmail.com, friend@gmail.com"
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border">
              <button
                type="button"
                disabled={isCreating}
                onClick={onClose}
                className="px-3 py-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold disabled:opacity-50"
              >
                Отмена
              </button>
              <button
                type="submit"
                disabled={isCreating || !name.trim()}
                data-testid="wizard-submit-step1-btn"
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
              >
                {isCreating && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>
                  {isCreating
                    ? "Создаем поездку..."
                    : "Далее: Импорт мест и броней"}
                </span>
              </button>
            </div>
          </form>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-1 p-1 rounded-xl bg-surface border border-border font-bold">
              <button
                type="button"
                data-testid="wizard-import-tab-list"
                onClick={() => setImportTab("google_list")}
                className={`inline-flex items-center justify-center gap-1 py-1.5 px-2 rounded-lg ${
                  importTab === "google_list"
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Link2 className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>Список Google</span>
              </button>
              <button
                type="button"
                data-testid="wizard-import-tab-kml"
                onClick={() => setImportTab("kml")}
                className={`inline-flex items-center justify-center gap-1 py-1.5 px-2 rounded-lg ${
                  importTab === "kml"
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Upload className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>KML / KMZ</span>
              </button>
              <button
                type="button"
                data-testid="wizard-import-tab-bookings"
                onClick={() => setImportTab("bookings")}
                className={`inline-flex items-center justify-center gap-1 py-1.5 px-2 rounded-lg ${
                  importTab === "bookings"
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <CalendarCheck className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>Отели и Рейсы</span>
              </button>
              <button
                type="button"
                data-testid="wizard-import-tab-schedule"
                onClick={() => setImportTab("schedule")}
                className={`inline-flex items-center justify-center gap-1 py-1.5 px-2 rounded-lg ${
                  importTab === "schedule"
                    ? "bg-card text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <CalendarDays className="w-3.5 h-3.5 text-primary shrink-0" />
                <span>Расписание</span>
              </button>
            </div>

            {importBusyStatus && (
              <div
                role="status"
                className="p-2.5 rounded-xl bg-surface border border-border inline-flex items-center gap-2 text-primary font-semibold w-full"
              >
                <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                <span>{importBusyStatus}</span>
              </div>
            )}

            {importTab === "google_list" && (
              <div className="p-3 rounded-xl bg-surface border border-border space-y-2">
                <p className="text-muted-foreground">
                  Вставьте публичную ссылку «Поделиться списком» из Google Maps — точки и ваши комментарии попадут в пул опций.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    type="url"
                    value={googleListUrl}
                    onChange={(e) => setGoogleListUrl(e.target.value)}
                    placeholder="https://maps.app.goo.gl/..."
                    className="flex-1 bg-card text-foreground border border-border rounded-xl px-3 py-2"
                  />
                  <button
                    type="button"
                    disabled={isBusy || !googleListUrl.trim()}
                    onClick={handleImportGoogleList}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
                  >
                    {isBusy ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Upload className="w-3.5 h-3.5" />
                    )}
                    <span>
                      {hasLoadedListInWizard
                        ? "Обновить список"
                        : "Загрузить список"}
                    </span>
                  </button>
                </div>
              </div>
            )}

            {importTab === "kml" && (
              <div className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
                <p className="text-muted-foreground">
                  Загрузите файл <strong>.kml</strong> или <strong>.kmz</strong> из Google My Maps / Organic Maps — точки сохранятся в пул опций с вашими заметками за 0 платных вызовов API.
                </p>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <input
                    type="file"
                    data-testid="wizard-kml-file-input"
                    accept=".kml,.kmz"
                    onChange={(e) => setKmlFile(e.target.files?.[0] || null)}
                    className="text-muted-foreground"
                  />
                  <button
                    type="button"
                    data-testid="wizard-import-kml-btn"
                    disabled={isBusy || !kmlFile}
                    onClick={handleImportKmlOrKmz}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
                  >
                    {isBusy ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Upload className="w-3.5 h-3.5" />
                    )}
                    <span>Загрузить KML / KMZ</span>
                  </button>
                </div>
              </div>
            )}

            {importTab === "bookings" && (
              <div className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-0.5">
                    <span className="font-semibold text-foreground block">
                      Автоимпорт из Gmail и Google Calendar
                    </span>
                    <span className="text-[11px] text-muted-foreground block">
                      {isGoogleConnected
                        ? `Подключено: ${userAccount?.email}`
                        : "Сначала подключите Google аккаунт для автоматического чтения писем и календаря."}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={handleConnectGoogleOAuth}
                      className="px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-foreground border border-border font-semibold disabled:opacity-50"
                    >
                      {isGoogleConnected
                        ? "Переподключить Google"
                        : "Подключить Gmail/Calendar"}
                    </button>
                    <button
                      type="button"
                      disabled={isBusy || !isGoogleConnected}
                      onClick={handleSyncGmailBookings}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
                    >
                      {isBusy && (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      )}
                      <span>
                        {hasLoadedBookingsInWizard
                          ? "Обновить брони"
                          : "Загрузить брони"}
                      </span>
                    </button>
                  </div>
                </div>
                <div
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
                  className="border-t border-border pt-2 space-y-2"
                >
                  <textarea
                    rows={2}
                    value={voucherText}
                    onChange={(e) => setVoucherText(e.target.value)}
                    placeholder="Вставьте текст подтверждения отеля/авиабилета, перетащите PDF/картинку или вставьте скриншот (Cmd+V / Ctrl+V)..."
                    className="w-full bg-card text-foreground border border-border rounded-xl p-2"
                  />
                  <ScreenshotAttachmentBar
                    file={voucherFile}
                    disabled={isBusy}
                    testIdPrefix="wizard-voucher"
                    onSelectFile={setVoucherFile}
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <input
                      type="file"
                      accept=".pdf,.txt,.png,.jpg,.jpeg,.webp,.gif"
                      onChange={(e) =>
                        setVoucherFile(e.target.files?.[0] || null)
                      }
                      className="text-muted-foreground"
                    />
                    <button
                      type="button"
                      disabled={
                        isBusy || (!voucherFile && !voucherText.trim())
                      }
                      onClick={handleImportVoucherDoc}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-border font-semibold disabled:opacity-50"
                    >
                      <FileUp className="w-3.5 h-3.5" />
                      <span>Разобрать ваучер</span>
                    </button>
                  </div>
                </div>
              </div>
            )}

            {importTab === "schedule" && createdTrip && (
              <ScheduleImportPanel
                tripSlug={createdTrip.slug}
                activeDayNumber={1}
                externalBusy={isBusy}
                onScheduleApplied={async (summaryText) => {
                  setWizardErrorText(null);
                  setImportLog((prev) => [...prev, summaryText]);
                  onNotify(summaryText);
                }}
                onError={(errText) => {
                  setWizardErrorText(errText);
                  onNotify(errText);
                }}
              />
            )}

            {wizardErrorText && !importBusyStatus && (
              <div
                data-testid="wizard-inline-error-block"
                className="p-3 rounded-xl bg-red-500/10 border border-red-500/50 text-foreground flex items-start justify-between gap-2"
              >
                <div className="flex items-start gap-2 min-w-0 flex-1">
                  <AlertTriangle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
                  <div className="whitespace-pre-wrap break-words leading-relaxed font-medium">
                    {wizardErrorText}
                  </div>
                </div>
                <button
                  type="button"
                  aria-label="Скрыть ошибку импорта"
                  onClick={() => setWizardErrorText(null)}
                  className="p-0.5 text-muted-foreground hover:text-foreground shrink-0"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {importLog.length > 0 && (
              <div className="p-2.5 rounded-xl bg-surface border border-border space-y-1">
                {importLog.map((line, i) => (
                  <div
                    key={i}
                    className="inline-flex items-center gap-1.5 text-green-500 font-semibold block"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 shrink-0 inline me-1" />
                    <span>{line}</span>
                  </div>
                ))}
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border">
              <button
                type="button"
                disabled={isBusy}
                data-testid="wizard-finish-open-trip-btn"
                onClick={handleFinishWizard}
                className="px-4 py-2 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
              >
                Открыть поездку и перейти к распределению точек
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
