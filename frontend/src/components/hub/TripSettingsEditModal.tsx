/**
 * Модальное окно редактирования параметров поездки, управления ролями участников и удаления поездки (`TripSettingsEditModal`).
 *
 * Позволяет:
 * - Изменить название, базовый город (с живым автопоиском координат и часового пояса), даты `start_date..end_date`
 *   (с неразрушающей синхронизацией `trip_days` без потери `day_stops`), валюту, режим и движок карты;
 * - Управлять составом участников (`trip_members`): пригласить по email, сменить роль (`owner` / `editor` / `viewer`)
 *   или удалить дублирующихся / устаревших участников;
 * - Безопасно удалить поездку с явным диалогом подтверждения.
 */
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarCheck,
  Car,
  Landmark,
  Loader2,
  MapPin,
  Save,
  Settings,
  Trash2,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { deleteExistingTrip, updateExistingTrip } from "../../api";
import { fetchCityPresets } from "../../services/cityModeApi";
import {
  addTripMemberByEmail,
  fetchTripMembersList,
  removeTripMemberById,
  shiftTripDates,
  updateTripMemberRole,
} from "../../services/ticketsAndImportsApi";
import { CurrencyCode, TripSettings } from "../../types";
import { CityPresetItem, TripMemberItem } from "../../types/cityMode";
import {
  extractApiErrorMessage,
  resolveBrowserTimezone,
} from "../../utils/apiError";

export interface TripSettingsEditModalProps {
  isOpen: boolean;
  trip: TripSettings | null;
  onClose: () => void;
  onOpenImportsModal?: () => void;
  onTripUpdated: (updated: TripSettings) => Promise<void>;
  onTripDeleted: (deletedSlug: string) => Promise<void>;
  onNotify: (msg: string) => void;
}

/**
 * Рендерит модальное окно параметров, участников и удаления существующей поездки.
 */
export const TripSettingsEditModal: React.FC<TripSettingsEditModalProps> = ({
  isOpen,
  trip,
  onClose,
  onOpenImportsModal,
  onTripUpdated,
  onTripDeleted,
  onNotify,
}) => {
  const [name, setName] = useState("");
  const [tripMode, setTripMode] = useState<"city" | "roadtrip">("city");
  const [mapProvider, setMapProvider] = useState<"google" | "leaflet">("google");
  const [cityQuery, setCityQuery] = useState("");
  const [baseLat, setBaseLat] = useState<number | null>(null);
  const [baseLng, setBaseLng] = useState<number | null>(null);
  const [timezone, setTimezone] = useState(resolveBrowserTimezone());
  const [cityPresets, setCityPresets] = useState<CityPresetItem[]>([]);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [currency, setCurrency] = useState<CurrencyCode>("EUR");

  const [members, setMembers] = useState<TripMemberItem[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"editor" | "viewer">("editor");

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  useEffect(() => {
    if (!isOpen || !trip) return;
    setName(trip.name);
    setTripMode(trip.trip_mode || "city");
    setMapProvider(trip.map_provider || "google");
    setCityQuery(trip.base_city_name || "");
    setBaseLat(trip.base_lat ?? null);
    setBaseLng(trip.base_lng ?? null);
    setTimezone(trip.timezone || resolveBrowserTimezone());
    setStartDate(trip.start_date);
    setEndDate(trip.end_date);
    setCurrency(trip.base_currency || "EUR");
    setConfirmDeleteOpen(false);

    fetchTripMembersList(trip.slug)
      .then(setMembers)
      .catch(() => setMembers([]));
  }, [isOpen, trip]);

  useEffect(() => {
    if (!isOpen) return;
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
  }, [isOpen, cityQuery]);

  if (!isOpen || !trip) return null;

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusyAction("save");
    try {
      const normalizedEnd = endDate < startDate ? startDate : endDate;
      const datesChanged =
        startDate !== trip.start_date || normalizedEnd !== trip.end_date;
      if (datesChanged) {
        await shiftTripDates(trip.slug, startDate, normalizedEnd);
      }
      const updated = await updateExistingTrip(trip.slug, {
        name: name.trim(),
        trip_mode: tripMode,
        map_provider: mapProvider,
        base_city_name: cityQuery.trim() || null,
        base_lat: baseLat,
        base_lng: baseLng,
        timezone: timezone.trim() || resolveBrowserTimezone(),
        base_currency: currency,
        start_date: startDate,
        end_date: normalizedEnd,
      });
      await onTripUpdated(updated);
      onNotify(`Параметры поездки «${updated.name}» сохранены`);
      onClose();
    } catch (err) {
      onNotify(`Не удалось сохранить настройки: ${extractApiErrorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddMember = async () => {
    if (!inviteEmail.trim()) return;
    setBusyAction("invite");
    try {
      const added = await addTripMemberByEmail(
        trip.slug,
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
    } catch (err) {
      onNotify(`Ошибка добавления участника: ${extractApiErrorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRoleChange = async (
    userId: number,
    nextRole: "owner" | "editor" | "viewer"
  ) => {
    setBusyAction(`role-${userId}`);
    try {
      const updated = await updateTripMemberRole(trip.slug, userId, nextRole);
      setMembers((prev) =>
        prev.map((m) => (m.user_id === userId ? updated : m))
      );
      onNotify(`Роль участника ${updated.name} изменена на ${updated.role}`);
    } catch (err) {
      onNotify(`Не удалось изменить роль: ${extractApiErrorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRemoveMember = async (member: TripMemberItem) => {
    setBusyAction(`del-member-${member.user_id}`);
    try {
      await removeTripMemberById(trip.slug, member.user_id);
      setMembers((prev) => prev.filter((m) => m.user_id !== member.user_id));
      onNotify(`Участник ${member.name} удален из поездки`);
    } catch (err) {
      onNotify(`Не удалось удалить участника: ${extractApiErrorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleConfirmDeleteTrip = async () => {
    setBusyAction("delete-trip");
    try {
      await deleteExistingTrip(trip.slug);
      onNotify(`Поездка «${trip.name}» полностью удалена`);
      await onTripDeleted(trip.slug);
      onClose();
    } catch (err) {
      onNotify(`Ошибка удаления поездки: ${extractApiErrorMessage(err)}`);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div
      data-testid="trip-settings-edit-modal"
      className="fixed inset-0 z-[1260] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-xl max-h-[90vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-2xl p-4 sm:p-5 space-y-4 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-3">
          <div className="inline-flex items-center gap-2 text-sm font-bold text-foreground">
            <Settings className="w-4 h-4 text-primary" />
            <span>Параметры поездки и участники</span>
          </div>
          <div className="flex items-center gap-1.5">
            {onOpenImportsModal && (
              <button
                type="button"
                data-testid="open-imports-from-settings-btn"
                onClick={onOpenImportsModal}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-semibold text-[11px]"
              >
                <CalendarCheck className="w-3.5 h-3.5 text-primary" />
                <span>Импорт и брони</span>
              </button>
            )}
            <button
              type="button"
              aria-label="Закрыть настройки поездки"
              onClick={onClose}
              className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <form onSubmit={handleSaveSettings} className="space-y-3.5">
          <div className="space-y-1">
            <label className="font-bold text-foreground block">
              Название поездки *
            </label>
            <input
              type="text"
              required
              data-testid="edit-trip-name-input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2 font-semibold"
            />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => setTripMode("city")}
              className={`p-2.5 rounded-xl border text-start inline-flex items-center gap-1.5 font-bold ${
                tripMode === "city"
                  ? "bg-accent text-accent-foreground border-border"
                  : "bg-surface text-foreground border-border hover:bg-muted"
              }`}
            >
              <Landmark className="w-4 h-4 shrink-0" />
              <span>Городской / City</span>
            </button>
            <button
              type="button"
              onClick={() => setTripMode("roadtrip")}
              className={`p-2.5 rounded-xl border text-start inline-flex items-center gap-1.5 font-bold ${
                tripMode === "roadtrip"
                  ? "bg-accent text-accent-foreground border-border"
                  : "bg-surface text-foreground border-border hover:bg-muted"
              }`}
            >
              <Car className="w-4 h-4 shrink-0" />
              <span>Автомаршрут / Roadtrip</span>
            </button>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <div className="space-y-1">
              <label className="font-bold text-foreground block">
                Базовый город / регион
              </label>
              <input
                type="text"
                data-testid="edit-trip-city-input"
                value={cityQuery}
                onChange={(e) => setCityQuery(e.target.value)}
                placeholder="Введите город поездки..."
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2"
              />
            </div>
            <div className="space-y-1">
              <label className="font-bold text-foreground block">
                Часовой пояс (IANA)
              </label>
              <input
                type="text"
                data-testid="edit-trip-timezone-input"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-xl px-3 py-2"
              />
            </div>
          </div>

          {cityPresets.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {cityPresets.slice(0, 5).map((pr) => (
                <button
                  key={`${pr.city}-${pr.lat}`}
                  type="button"
                  onClick={() => {
                    setCityQuery(pr.city);
                    setBaseLat(pr.lat);
                    setBaseLng(pr.lng);
                    setTimezone(pr.timezone);
                  }}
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

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <label className="space-y-1">
              <span className="font-bold text-foreground block">Дата начала</span>
              <input
                type="date"
                data-testid="edit-trip-start-date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="font-bold text-foreground block">Дата окончания</span>
              <input
                type="date"
                data-testid="edit-trip-end-date"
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

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busyAction !== null || !name.trim()}
              data-testid="save-trip-settings-btn"
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
            >
              {busyAction === "save" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Save className="w-3.5 h-3.5" />
              )}
              <span>
                {busyAction === "save"
                  ? "Сохраняем изменения..."
                  : "Сохранить параметры"}
              </span>
            </button>
          </div>
        </form>

        {/* Управление участниками (смена ролей и удаление дубликатов/легаси-аккаунтов) */}
        <section className="p-3 rounded-xl bg-surface border border-border space-y-2.5">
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
              disabled={busyAction !== null || !inviteEmail.trim()}
              onClick={handleAddMember}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-accent text-accent-foreground font-semibold disabled:opacity-50"
            >
              {busyAction === "invite" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <UserPlus className="w-3.5 h-3.5" />
              )}
              <span>Добавить</span>
            </button>
          </div>

          <div className="space-y-1.5 max-h-40 overflow-y-auto">
            {members.map((m) => (
              <div
                key={m.user_id}
                data-testid={`settings-member-row-${m.user_id}`}
                className="px-2.5 py-1.5 rounded-lg bg-card border border-border flex flex-wrap items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="font-semibold text-foreground truncate">
                    {m.name}
                  </div>
                  <div className="text-[11px] text-muted-foreground truncate">
                    {m.email}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <select
                    value={m.role}
                    disabled={busyAction !== null}
                    onChange={(e) =>
                      void handleRoleChange(
                        m.user_id,
                        e.target.value as "owner" | "editor" | "viewer"
                      )
                    }
                    className="bg-surface text-foreground border border-border rounded-md px-1.5 py-1 text-[11px]"
                  >
                    <option value="owner">Владелец</option>
                    <option value="editor">Редактор</option>
                    <option value="viewer">Просмотр</option>
                  </select>
                  <button
                    type="button"
                    aria-label={`Удалить участника ${m.name}`}
                    disabled={busyAction !== null}
                    onClick={() => void handleRemoveMember(m)}
                    className="p-1 rounded-md bg-surface hover:bg-muted text-red-500 border border-border disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Зона удаления поездки */}
        <section className="p-3 rounded-xl bg-surface border border-red-500/40 space-y-2">
          {!confirmDeleteOpen ? (
            <div className="flex items-center justify-between gap-2">
              <span className="text-muted-foreground">
                Удаление полностью очистит базу поездки, загруженные билеты и состав участников.
              </span>
              <button
                type="button"
                data-testid="open-delete-trip-confirm-btn"
                disabled={busyAction !== null}
                onClick={() => setConfirmDeleteOpen(true)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-red-500 border border-red-500/60 font-bold shrink-0"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Удалить поездку</span>
              </button>
            </div>
          ) : (
            <div
              data-testid="confirm-delete-trip-box"
              className="space-y-2"
            >
              <div className="flex items-center gap-1.5 font-bold text-red-500">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>
                  Удалить поездку «{trip.name}» без возможности восстановления?
                </span>
              </div>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  disabled={busyAction === "delete-trip"}
                  onClick={() => setConfirmDeleteOpen(false)}
                  className="px-3 py-1.5 rounded-xl bg-card text-foreground border border-border font-semibold"
                >
                  Отмена
                </button>
                <button
                  type="button"
                  data-testid="confirm-delete-trip-btn"
                  disabled={busyAction === "delete-trip"}
                  onClick={handleConfirmDeleteTrip}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-bold disabled:opacity-50"
                >
                  {busyAction === "delete-trip" ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="w-3.5 h-3.5" />
                  )}
                  <span>
                    {busyAction === "delete-trip"
                      ? "Удаляем поездку..."
                      : "Да, удалить навсегда"}
                  </span>
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
