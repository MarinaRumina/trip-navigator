/**
 * Компактная модалка импорта данных, броней, настроек карты и участников поездки (`TripImportsAndMembersModal`).
 *
 * Покрывает:
 * - Дельта-синхронизацию публичного списка сохраненных мест Google Maps (`POST /places/sync-google-list`);
 * - Подключение Google Calendar + Gmail (`consent-url` + `exchange-code`), автоимпорт броней (`POST /bookings/sync-google`)
 *   и загрузку отдельного PDF/текста ваучера (`import-document`) с разрешением конфликтов черновых отелей;
 * - Переключение провайдера карты в настройках поездки (`google` / `leaflet`);
 * - Просмотр и приглашение участников поездки по email (`trip_members`).
 */
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  BedDouble,
  CalendarCheck,
  FileUp,
  Link2,
  Map,
  RefreshCw,
  Upload,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { importKmlFile } from "../../api";
import {
  addTripMemberByEmail,
  exchangeGoogleOfflineAuthCode,
  fetchGoogleOfflineConsentUrl,
  fetchTripMembersList,
  importTripBookingDocument,
  patchTripBooking,
  syncGoogleMapsSavedList,
  syncTripBookingsFromGoogle,
} from "../../services/ticketsAndImportsApi";
import {
  BookingConflictItem,
  BookingItem,
  MapProviderId,
  TripMemberItem,
} from "../../types/cityMode";

export interface TripImportsAndMembersModalProps {
  isOpen: boolean;
  tripSlug: string;
  initialSavedListUrl?: string | null;
  mapProvider: MapProviderId;
  bookings: BookingItem[];
  bookingConflicts: BookingConflictItem[];
  onClose: () => void;
  onChangeMapProvider: (provider: MapProviderId) => Promise<void>;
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
  initialSavedListUrl,
  mapProvider,
  bookings,
  bookingConflicts,
  onClose,
  onChangeMapProvider,
  onDataSynced,
  onNotify,
}) => {
  const [savedListUrl, setSavedListUrl] = useState(initialSavedListUrl || "");
  const [kmlFile, setKmlFile] = useState<File | null>(null);
  const [oauthCode, setOauthCode] = useState("");
  const [voucherText, setVoucherText] = useState("");
  const [voucherFile, setVoucherFile] = useState<File | null>(null);
  const [members, setMembers] = useState<TripMemberItem[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"editor" | "viewer">("editor");
  const [busyKey, setBusyKey] = useState<string | null>(null);

  useEffect(() => {
    setSavedListUrl(initialSavedListUrl || "");
  }, [initialSavedListUrl]);

  useEffect(() => {
    if (!isOpen) return;
    fetchTripMembersList(tripSlug)
      .then(setMembers)
      .catch(() => setMembers([]));
  }, [isOpen, tripSlug]);

  if (!isOpen) return null;

  const handleSyncSavedList = async () => {
    if (!savedListUrl.trim()) return;
    setBusyKey("list");
    try {
      const res = await syncGoogleMapsSavedList(tripSlug, savedListUrl.trim());
      onNotify(
        `Список синхронизирован: новых точек ${res.created_count}, пропущено дубликатов ${res.skipped_existing_count}`
      );
      await onDataSynced();
    } catch (e) {
      onNotify(`Ошибка синхронизации списка: ${(e as Error).message}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleOpenConsent = async () => {
    try {
      const res = await fetchGoogleOfflineConsentUrl();
      window.open(res.authorization_url, "_blank", "noopener,noreferrer");
    } catch (e) {
      onNotify(`Не удалось получить ссылку Google OAuth: ${(e as Error).message}`);
    }
  };

  const handleExchangeCode = async () => {
    if (!oauthCode.trim()) return;
    setBusyKey("oauth");
    try {
      await exchangeGoogleOfflineAuthCode(oauthCode.trim());
      setOauthCode("");
      onNotify("Доступ к Google Calendar и Gmail успешно подключен");
    } catch (e) {
      onNotify(`Ошибка обмена кода OAuth: ${(e as Error).message}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleSyncGoogleBookings = async () => {
    setBusyKey("bookings");
    try {
      const res = await syncTripBookingsFromGoogle(tripSlug);
      onNotify(
        `Импортировано броней: ${res.imported_count} (пропущено дубликатов: ${res.skipped_duplicates})`
      );
      await onDataSynced();
    } catch (e) {
      onNotify(`Ошибка импорта из Gmail/Calendar: ${(e as Error).message}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleImportVoucher = async () => {
    if (!voucherFile && !voucherText.trim()) return;
    setBusyKey("voucher");
    try {
      const res = await importTripBookingDocument(tripSlug, {
        file: voucherFile,
        rawText: voucherText,
      });
      setVoucherFile(null);
      setVoucherText("");
      onNotify(`Бронь «${res.booking.title}» сохранена и привязана к дням`);
      await onDataSynced();
    } catch (e) {
      onNotify(`Ошибка разбора ваучера: ${(e as Error).message}`);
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
      onNotify(`Не удалось обновить бронь: ${(e as Error).message}`);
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
      setMembers((prev) => [...prev, added]);
      setInviteEmail("");
      onNotify(`Участник ${added.email} добавлен (${added.role})`);
    } catch (e) {
      onNotify(`Не удалось добавить участника: ${(e as Error).message}`);
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div
      data-testid="trip-imports-members-modal"
      className="fixed inset-0 z-[1200] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-xl max-h-[88vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-xl p-4 space-y-4 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-2.5">
          <h2 className="text-sm font-bold text-foreground">
            Импорт данных, Брони и Участники поездки
          </h2>
          <button
            type="button"
            aria-label="Закрыть окно импорта"
            onClick={onClose}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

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
                  onClick={() => onChangeMapProvider(prov)}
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

        {/* 2. Папка сохраненных мест Google Maps */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2">
          <div className="inline-flex items-center gap-1.5 font-bold text-foreground">
            <Link2 className="w-3.5 h-3.5 text-primary" />
            <span>Папка сохраненных мест Google Maps (дельта-импорт)</span>
          </div>
          <div className="flex items-center gap-1.5">
            <input
              type="url"
              value={savedListUrl}
              onChange={(e) => setSavedListUrl(e.target.value)}
              placeholder="https://maps.app.goo.gl/... (Поделиться списком)"
              className="flex-1 bg-card text-foreground border border-border rounded-xl px-2.5 py-1.5"
            />
            <button
              type="button"
              disabled={busyKey === "list"}
              onClick={handleSyncSavedList}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Синхр.</span>
            </button>
          </div>

          {/* Импорт KML / KMZ файла прямо в пул опций за 0 платных вызовов */}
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
              disabled={busyKey === "kml" || !kmlFile}
              onClick={async () => {
                if (!kmlFile) return;
                setBusyKey("kml");
                try {
                  const res = await importKmlFile(tripSlug, kmlFile, "Марина");
                  setKmlFile(null);
                  onNotify(
                    `KML/KMZ импортирован в пул опций: новых ${res.created}, обновлено ${res.updated}`
                  );
                  await onDataSynced();
                } catch (err) {
                  onNotify(`Ошибка KML/KMZ: ${(err as Error).message}`);
                } finally {
                  setBusyKey(null);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-border font-semibold disabled:opacity-50"
            >
              <Upload className="w-3.5 h-3.5" />
              <span>Импорт KML / KMZ</span>
            </button>
          </div>
        </section>

        {/* 3. Брони жилья и рейсов (Gmail / Calendar / PDF ваучер) */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
              <CalendarCheck className="w-3.5 h-3.5 text-primary" />
              <span>Подтвержденные брони (жилье, перелеты, поезда)</span>
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={handleOpenConsent}
                className="px-2 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border font-semibold"
              >
                Подключить Gmail/Calendar
              </button>
              <button
                type="button"
                disabled={busyKey === "bookings"}
                onClick={handleSyncGoogleBookings}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-accent text-accent-foreground font-semibold"
              >
                <RefreshCw className="w-3 h-3" />
                <span>Синхр. Google</span>
              </button>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <input
              type="text"
              value={oauthCode}
              onChange={(e) => setOauthCode(e.target.value)}
              placeholder="Код авторизации Google (если перенаправлено вручную)"
              className="flex-1 bg-card text-foreground border border-border rounded-lg px-2 py-1"
            />
            {oauthCode.trim() && (
              <button
                type="button"
                onClick={handleExchangeCode}
                className="px-2.5 py-1 rounded-lg bg-card border border-border font-semibold text-primary"
              >
                Сохранить код
              </button>
            )}
          </div>

          {/* Ручная загрузка PDF/текста ваучера */}
          <div className="space-y-1.5 pt-1 border-t border-border">
            <textarea
              rows={2}
              value={voucherText}
              onChange={(e) => setVoucherText(e.target.value)}
              placeholder="Или вставьте текст подтверждения брони / загрузите PDF ваучер..."
              className="w-full bg-card text-foreground border border-border rounded-xl p-2"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <input
                type="file"
                accept=".pdf,.txt"
                onChange={(e) => setVoucherFile(e.target.files?.[0] || null)}
                className="text-[11px] text-muted-foreground"
              />
              <button
                type="button"
                disabled={busyKey === "voucher"}
                onClick={handleImportVoucher}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold"
              >
                <FileUp className="w-3.5 h-3.5" />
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
                  onClick={() => handleResolveDraftConflict(cf.draft_booking_id!)}
                  className="px-2 py-1 rounded-lg bg-accent text-accent-foreground font-semibold shrink-0"
                >
                  Скрыть черновик
                </button>
              )}
            </div>
          ))}

          {/* Список активных броней */}
          {bookings.length > 0 && (
            <div className="space-y-1 max-h-32 overflow-y-auto">
              {bookings
                .filter((b) => b.status !== "cancelled")
                .map((b) => (
                  <div
                    key={b.id}
                    className="px-2.5 py-1.5 rounded-lg bg-card border border-border flex items-center justify-between gap-2"
                  >
                    <span className="inline-flex items-center gap-1.5 font-semibold text-foreground truncate">
                      <BedDouble className="w-3.5 h-3.5 text-primary shrink-0" />
                      <span className="truncate">{b.title}</span>
                    </span>
                    <span className="text-[11px] text-muted-foreground shrink-0">
                      {b.start_datetime.slice(0, 10)} ({b.status})
                    </span>
                  </div>
                ))}
            </div>
          )}
        </section>

        {/* 4. Участники поездки (trip_members) */}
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
              disabled={busyKey === "invite"}
              onClick={handleInviteMember}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-accent text-accent-foreground font-semibold"
            >
              <UserPlus className="w-3.5 h-3.5" />
              <span>Добавить</span>
            </button>
          </div>
          {members.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {members.map((m) => (
                <span
                  key={m.user_id}
                  className="px-2 py-0.5 rounded-full bg-card border border-border text-foreground font-medium"
                >
                  {m.name} ({m.role})
                </span>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
