/**
 * Двухшаговый модальный Визард создания новой поездки (`CreateTripWizardModal`) с мгновенным импортом:
 * - Шаг 1 (Параметры): название, базовый город (живой автопоиск `base_lat/lng` и `timezone` за 0 платных квот),
 *   даты `start_date..end_date`, режим (`Городской / City` по умолчанию или `Автомаршрут / Roadtrip`),
 *   валюта и приглашение участников `trip_members`.
 * - Шаг 2 (Импорт данных за 0 лишних шагов):
 *   1) Публичная ссылка на список сохраненных мест Google Maps (`sync-google-list`);
 *   2) Файл `.kml` / `.kmz` (сохраняет точки в пул опций с `user_notes` за 0 платных вызовов);
 *   3) Импорт подтвержденных броней из Gmail / Google Calendar (`sync-google`) или текста/PDF ваучера (`import-document`).
 */
import React, { useEffect, useState } from "react";
import {
  CalendarCheck,
  Car,
  CheckCircle2,
  FileUp,
  FolderPlus,
  Landmark,
  Link2,
  MapPin,
  RefreshCw,
  Upload,
  Users,
  X,
} from "lucide-react";
import { createNewTrip, importKmlFile } from "../../api";
import { fetchCityPresets } from "../../services/cityModeApi";
import {
  addTripMemberByEmail,
  importTripBookingDocument,
  syncGoogleMapsSavedList,
  syncTripBookingsFromGoogle,
} from "../../services/ticketsAndImportsApi";
import { CurrencyCode, TripSettings } from "../../types";
import { CityPresetItem } from "../../types/cityMode";
import { getLocalTodayIso } from "../../utils/tripSelection";

export interface CreateTripWizardModalProps {
  isOpen: boolean;
  activeUserName: string;
  onClose: () => void;
  onTripCreatedAndReady: (created: TripSettings) => Promise<void>;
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
  onClose,
  onTripCreatedAndReady,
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

  // Поля Шага 2 (Импорт)
  const [importTab, setImportTab] = useState<"google_list" | "kml" | "bookings">(
    "google_list"
  );
  const [googleListUrl, setGoogleListUrl] = useState("");
  const [kmlFile, setKmlFile] = useState<File | null>(null);
  const [voucherText, setVoucherText] = useState("");
  const [voucherFile, setVoucherFile] = useState<File | null>(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importLog, setImportLog] = useState<string[]>([]);

  useEffect(() => {
    if (!isOpen) return;
    setStep(1);
    setCreatedTrip(null);
    setImportLog([]);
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

  const handlePickCityPreset = (preset: CityPresetItem) => {
    setSelectedCity(preset);
    setCityQuery(`${preset.city}, ${preset.country}`);
    if (!name.trim()) {
      setName(`${preset.city} ${startDate.slice(0, 4)}`);
    }
  };

  const handleStep1Create = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setIsCreating(true);
    try {
      const created = await createNewTrip({
        name: name.trim(),
        trip_mode: tripMode,
        map_provider: tripMode === "city" ? "google" : "leaflet",
        base_city_name: selectedCity?.city || cityQuery.trim() || null,
        base_lat: selectedCity?.lat ?? null,
        base_lng: selectedCity?.lng ?? null,
        timezone:
          selectedCity?.timezone ||
          (tripMode === "city" ? "Europe/Rome" : "Europe/Bratislava"),
        base_currency: currency,
        start_date: startDate,
        end_date: endDate < startDate ? startDate : endDate,
      });

      const emails = memberEmailsRaw
        .split(",")
        .map((s) => s.trim())
        .filter((s) => s.includes("@"));
      for (const email of emails) {
        try {
          await addTripMemberByEmail(created.slug, email, "editor");
        } catch {
          /* пользователь еще не зарегистрирован — можно добавить позже */
        }
      }

      setCreatedTrip(created);
      setStep(2);
      onNotify(`Поездка «${created.name}» создана. Теперь можно импортировать точки и брони.`);
    } catch (err) {
      onNotify(`Ошибка создания поездки: ${(err as Error).message}`);
    } finally {
      setIsCreating(false);
    }
  };

  const handleImportGoogleList = async () => {
    if (!createdTrip || !googleListUrl.trim()) return;
    setImportBusy(true);
    try {
      const res = await syncGoogleMapsSavedList(
        createdTrip.slug,
        googleListUrl.trim()
      );
      setImportLog((prev) => [
        ...prev,
        `Список Google Maps: добавлено ${res.created_count} мест (пропущено дубликатов: ${res.skipped_existing_count})`,
      ]);
      setGoogleListUrl("");
    } catch (err) {
      onNotify(`Ошибка синхронизации списка: ${(err as Error).message}`);
    } finally {
      setImportBusy(false);
    }
  };

  const handleImportKmlOrKmz = async () => {
    if (!createdTrip || !kmlFile) return;
    setImportBusy(true);
    try {
      const res = await importKmlFile(createdTrip.slug, kmlFile, activeUserName);
      setImportLog((prev) => [
        ...prev,
        `Файл ${kmlFile.name}: импортировано ${res.created} новых и обновлено ${res.updated} точек (0 платных вызовов)`,
      ]);
      setKmlFile(null);
    } catch (err) {
      onNotify(`Ошибка импорта KML/KMZ: ${(err as Error).message}`);
    } finally {
      setImportBusy(false);
    }
  };

  const handleSyncGmailBookings = async () => {
    if (!createdTrip) return;
    setImportBusy(true);
    try {
      const res = await syncTripBookingsFromGoogle(createdTrip.slug);
      setImportLog((prev) => [
        ...prev,
        `Gmail / Calendar: импортировано броней ${res.imported_count}`,
      ]);
    } catch (err) {
      onNotify(`Ошибка импорта Gmail/Calendar: ${(err as Error).message}`);
    } finally {
      setImportBusy(false);
    }
  };

  const handleImportVoucherDoc = async () => {
    if (!createdTrip || (!voucherFile && !voucherText.trim())) return;
    setImportBusy(true);
    try {
      const res = await importTripBookingDocument(createdTrip.slug, {
        file: voucherFile,
        rawText: voucherText,
      });
      setImportLog((prev) => [
        ...prev,
        `Ваучер «${res.booking.title}» сохранен и привязан к календарю дней`,
      ]);
      setVoucherFile(null);
      setVoucherText("");
    } catch (err) {
      onNotify(`Ошибка разбора ваучера: ${(err as Error).message}`);
    } finally {
      setImportBusy(false);
    }
  };

  const handleFinishWizard = async () => {
    if (createdTrip) {
      await onTripCreatedAndReady(createdTrip);
    }
    onClose();
  };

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
            {/* Выбор режима: City по умолчанию или Roadtrip */}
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

            {/* Базовый город с автопоиском координат и timezone */}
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
                placeholder="Например: Неаполь, Рим, Барселона, Прага..."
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

            {/* Название поездки */}
            <div className="space-y-1">
              <label className="font-bold text-foreground block">
                Название поездки *
              </label>
              <input
                type="text"
                required
                data-testid="wizard-trip-name-input"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Неаполь и Амальфи 2027"
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2 font-semibold"
              />
            </div>

            {/* Даты и базовая валюта */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <label className="space-y-1">
                <span className="font-bold text-foreground block">Дата начала</span>
                <input
                  type="date"
                  data-testid="wizard-start-date-input"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="font-bold text-foreground block">Дата окончания</span>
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

            {/* Участники trip_members */}
            <div className="space-y-1">
              <label className="inline-flex items-center gap-1.5 font-bold text-foreground">
                <Users className="w-3.5 h-3.5 text-primary" />
                <span>Участники поездки (email через запятую, опционально)</span>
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
                onClick={onClose}
                className="px-3 py-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold"
              >
                Отмена
              </button>
              <button
                type="submit"
                disabled={isCreating || !name.trim()}
                data-testid="wizard-submit-step1-btn"
                className="px-4 py-2 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
              >
                {isCreating ? "Создание..." : "Далее: Импорт мест и броней"}
              </button>
            </div>
          </form>
        ) : (
          <div className="space-y-4">
            {/* Вкладки импорта Шага 2 */}
            <div className="grid grid-cols-3 gap-1 p-1 rounded-xl bg-surface border border-border font-bold">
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
            </div>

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
                    disabled={importBusy || !googleListUrl.trim()}
                    onClick={handleImportGoogleList}
                    className="inline-flex items-center gap-1 px-3 py-2 rounded-xl bg-accent text-accent-foreground font-semibold"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Импорт</span>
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
                    disabled={importBusy || !kmlFile}
                    onClick={handleImportKmlOrKmz}
                    className="inline-flex items-center gap-1 px-3 py-2 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
                  >
                    <Upload className="w-3.5 h-3.5" />
                    <span>Загрузить KML / KMZ</span>
                  </button>
                </div>
              </div>
            )}

            {importTab === "bookings" && (
              <div className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-foreground">
                    Автоимпорт из подключенных Gmail и Google Calendar
                  </span>
                  <button
                    type="button"
                    disabled={importBusy}
                    onClick={handleSyncGmailBookings}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Синхр. Google</span>
                  </button>
                </div>
                <div className="border-t border-border pt-2 space-y-2">
                  <textarea
                    rows={2}
                    value={voucherText}
                    onChange={(e) => setVoucherText(e.target.value)}
                    placeholder="Или вставьте текст ваучера Booking/Airbnb/авиабилета либо выберите PDF..."
                    className="w-full bg-card text-foreground border border-border rounded-xl p-2"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <input
                      type="file"
                      accept=".pdf,.txt"
                      onChange={(e) =>
                        setVoucherFile(e.target.files?.[0] || null)
                      }
                      className="text-muted-foreground"
                    />
                    <button
                      type="button"
                      disabled={importBusy}
                      onClick={handleImportVoucherDoc}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-border font-semibold"
                    >
                      <FileUp className="w-3.5 h-3.5" />
                      <span>Разобрать ваучер</span>
                    </button>
                  </div>
                </div>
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
                data-testid="wizard-finish-open-trip-btn"
                onClick={handleFinishWizard}
                className="px-4 py-2 rounded-xl bg-accent text-accent-foreground font-bold"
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
