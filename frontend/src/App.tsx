/**
 * Корневой компонент приложения `App` («TripPilot»).
 * Объединяет управление поездками, интерактивную карту `MapView` / `CityModeWorkspace`,
 * симулятор дневного маршрута `DayTimelineSheet`, карточку места `PlaceCardModal`,
 * баннер незапланированных остановок `UnplannedStopsBar`, ИИ-штурмана `GeminiChatDrawer`
 * и генератор отчетов `StatsExportModal` с полной поддержкой тем (Light/Dark) и RTL (иврит).
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Check, CheckCircle2, X } from "lucide-react";
import {
  calculateDayRoute,
  createNewTrip,
  createPlace,
  createPlaceLayer,
  createRouteGroup,
  deletePlace,
  deleteRouteGroup,
  discardUnconfirmedStop,
  enrichPlacesWithAI,
  fetchCurrentUser,
  fetchDayWeather,
  fetchEveningHotelLinks,
  fetchExpenses,
  fetchMorningBriefing,
  fetchPlaceLayers,
  fetchPlaces,
  fetchRouteGroups,
  fetchTrips,
  importKmlFile,
  loginWithGoogle,
  logoutUserAccount,
  promoteUnconfirmedStop,
  reorderDayPlaces,
  reverseGeocodePoint,
  saveParkingLocation,
  sendMorningBriefing,
  unloopDayPlaces,
  updatePlace,
  updateRouteGroup,
  updateUserActiveTrip,
} from "./api";

import {
  AiEnrichProgressModal,
  AiEnrichProgressState,
} from "./components/AiEnrichProgressModal";
import { AiToastBanner, isErrorToastMessage } from "./components/AiToastBanner";
import { AuthGateOverlay } from "./components/auth/AuthGateOverlay";
import { CityModeWorkspace } from "./components/CityModeWorkspace";
import { HeaderHotelQuickContext } from "./components/itinerary/DayHotelQuickPopover";
import { DayTimelineSheet } from "./components/DayTimelineSheet";
import { GeminiChatDrawer } from "./components/GeminiChatDrawer";
import { HeaderBar } from "./components/HeaderBar";
import { CreateTripWizardModal } from "./components/hub/CreateTripWizardModal";
import { TripHubView } from "./components/hub/TripHubView";
import { TripSettingsEditModal } from "./components/hub/TripSettingsEditModal";
import { MapView } from "./components/MapView";
import {
  MorningBriefingModal,
  buildClientFallbackBriefingText,
  openTelegramBriefingShare,
  openWhatsAppBriefingShare,
} from "./components/MorningBriefingModal";
import { ParkingModal } from "./components/ParkingModal";
import { PlaceCardModal } from "./components/PlaceCardModal";
import { DEFAULT_PLACE_LAYERS } from "./components/PlaceLayerSelector";
import { StatsExportModal } from "./components/StatsExportModal";
import { TelegramSettingsModal } from "./components/TelegramSettingsModal";
import { UnplannedStopsBar } from "./components/UnplannedStopsBar";
import { formatAiProgressStage, useAiTasks } from "./hooks/useAiTasks";
import { useGeoTracker } from "./hooks/useGeoTracker";
import { useParkingTimer } from "./hooks/useParkingTimer";
import { useThemeAndDirection } from "./hooks/useThemeAndDirection";
import { fetchPublicClientConfig } from "./services/cityModeApi";
import { fetchGoogleOfflineConsentUrl } from "./services/ticketsAndImportsApi";
import { extractApiErrorMessage } from "./utils/apiError";
import {
  getLocalTodayIso,
  isTripArchived,
  resolveDefaultDayForOpenedTrip,
  resolveInitialTripEntry,
} from "./utils/tripSelection";
import {
  ActionToastItem,
  CalculateRouteResponse,
  DayPlan,
  HotelLinksResponse,
  LayerCategory,
  ParticipantName,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  StopWeatherInfo,
  TransportMode,
  TripSettings,
  UnconfirmedStop,
  UndoHistoryEntry,
  UserAccount,
} from "./types";


/**
 * Главный компонент коллаборативного навигатора TripPilot.
 *
 * @returns JSX-дерево приложения с атрибутом `dir="ltr|rtl"`.
 */
export const App: React.FC = () => {
  const { theme, toggleTheme, locale, dir, setLocale, t } =
    useThemeAndDirection();

  const [trips, setTrips] = useState<TripSettings[]>([]);
  const [activeTripSlug, setActiveTripSlug] = useState("");
  const [isTripHubOpen, setIsTripHubOpen] = useState(false);
  const [isCreateWizardOpen, setIsCreateWizardOpen] = useState(false);
  const [editingTripSettings, setEditingTripSettings] =
    useState<TripSettings | null>(null);
  const [cityImportsSignal, setCityImportsSignal] = useState(0);
  const [showArchivedGpsMarkers, setShowArchivedGpsMarkers] = useState(false);
  const hasResolvedEntryRef = useRef(false);
  const [activeUser, setActiveUser] = useState<ParticipantName>("Марина");
  const [userAccount, setUserAccount] = useState<UserAccount | null>(null);
  const [authChecked, setAuthChecked] = useState<boolean>(() =>
    Boolean(import.meta.env.VITEST)
  );
  const [authGateError, setAuthGateError] = useState<string | null>(null);

  const [places, setPlaces] = useState<Place[]>([]);
  const [placeLayers, setPlaceLayers] =
    useState<PlaceLayer[]>(DEFAULT_PLACE_LAYERS);
  const [activeDay, setActiveDay] = useState<number | null>(1);
  const [nearMeMode, setNearMeMode] = useState(false);
  const [wcCoffeeCorridorMode, setWcCoffeeCorridorMode] = useState(false);
  const [previewPlaceId, setPreviewPlaceId] = useState<number | null>(null);
  const [routeResult, setRouteResult] = useState<CalculateRouteResponse | null>(
    null
  );
  const [hotelLinks, setHotelLinks] = useState<HotelLinksResponse | null>(null);
  const [totalSpentEur, setTotalSpentEur] = useState(0);

  const [selectedPlace, setSelectedPlace] = useState<Place | null>(null);
  const [focusedPlaceId, setFocusedPlaceId] = useState<number | null>(null);
  const [selectedLegStopId, setSelectedLegStopId] = useState<number | null>(
    null
  );
  const [routeGroups, setRouteGroups] = useState<RouteSegmentGroup[]>([]);
  const [selectedPlaceIds, setSelectedPlaceIds] = useState<number[]>([]);
  const [selectedGroupId, setSelectedGroupId] = useState<number | null>(null);
  const [isMultiSelectMode, setIsMultiSelectMode] = useState(false);
  const [undoStack, setUndoStack] = useState<UndoHistoryEntry[]>([]);
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [isStatsOpen, setIsStatsOpen] = useState(false);
  const [statsDayFilter, setStatsDayFilter] = useState<number | null>(null);
  const [isTelegramSettingsOpen, setIsTelegramSettingsOpen] = useState(false);
  const [isMorningBriefingOpen, setIsMorningBriefingOpen] = useState(false);
  const [isParkingModalOpen, setIsParkingModalOpen] = useState(false);
  const [dayWeatherMap, setDayWeatherMap] = useState<
    Record<number, StopWeatherInfo>
  >({});
  const [actionToasts, setActionToasts] = useState<ActionToastItem[]>([]);
  const [enrichProgress, setEnrichProgress] =
    useState<AiEnrichProgressState | null>(null);
  const [headerHotelContext, setHeaderHotelContext] =
    useState<HeaderHotelQuickContext | null>(null);

  const dismissActionToast = useCallback((id: string) => {
    setActionToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushActionToast = useCallback(
    (
      message: string,
      options?: {
        tone?: "info" | "success" | "error";
        persistent?: boolean;
        onUndo?: () => void;
        actionLabel?: string;
        actionUrl?: string;
      }
    ) => {
      const id = `act-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const isErr = isErrorToastMessage(
        message,
        options?.tone,
        options?.persistent
      );
      const isPersistent = Boolean(options?.persistent);
      setActionToasts((prev) => [
        ...prev,
        {
          id,
          message,
          createdAtMs: Date.now(),
          tone: options?.tone || (isErr ? "error" : "info"),
          persistent: isPersistent,
          onUndo: options?.onUndo,
          actionLabel: options?.actionLabel,
          actionUrl: options?.actionUrl,
        },
      ]);
      if (!isPersistent) {
        const durationMs = isErr ? 15000 : 5000;
        window.setTimeout(() => {
          dismissActionToast(id);
        }, durationMs);
      }
    },
    [dismissActionToast]
  );

  const activeTripObj =
    trips.find((tr) => tr.slug === activeTripSlug) || null;
  const isArchivedCurrentTrip = isTripArchived(activeTripObj);

  // Динамическое формирование document.title без географического хардкода
  useEffect(() => {
    if (typeof document === "undefined") return;
    document.title =
      activeTripObj && !isTripHubOpen
        ? `TripPilot — ${activeTripObj.name}`
        : "TripPilot";
  }, [activeTripObj, isTripHubOpen]);

  // Автоматическое открытие «Утренней сводки дня» утром ТОЛЬКО для идущей сегодня поездки (не в Trip Hub и не в архиве)
  useEffect(() => {
    if (isTripHubOpen || !activeTripObj || isArchivedCurrentTrip) return;
    const todayIso = getLocalTodayIso();
    if (
      activeTripObj.start_date > todayIso ||
      activeTripObj.end_date < todayIso
    ) {
      return;
    }
    try {
      const storageKey = "trippilot_morning_briefing_seen_date";
      const lastSeen = window.localStorage.getItem(storageKey);
      if (lastSeen !== todayIso) {
        window.localStorage.setItem(storageKey, todayIso);
        setIsMorningBriefingOpen(true);
      }
    } catch {
      /* ignore storage restrictions in restricted environment */
    }
  }, [isTripHubOpen, activeTripObj, isArchivedCurrentTrip]);

  const executeUndoEntry = useCallback(
    async (entry: UndoHistoryEntry) => {
      setUndoStack((prev) => prev.filter((item) => item.id !== entry.id));
      try {
        await entry.undo();
        pushActionToast(`Отменено: ${entry.label}`);
      } catch {
        pushActionToast("Не удалось отменить действие");
      }
    },
    [pushActionToast]
  );

  const pushUndoEntry = useCallback(
    (label: string, undoFn: () => Promise<void>): (() => void) => {
      const entry: UndoHistoryEntry = {
        id: `undo-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        label,
        undo: undoFn,
      };
      setUndoStack((prev) => [entry, ...prev].slice(0, 15));
      return () => {
        void executeUndoEntry(entry);
      };
    },
    [executeUndoEntry]
  );

  const handleExecuteUndo = useCallback(() => {
    if (undoStack.length === 0) return;
    const top = undoStack[0];
    void executeUndoEntry(top);
  }, [undoStack, executeUndoEntry]);


  const refreshTripData = useCallback(async () => {
    try {
      const tripsData = await fetchTrips();
      setTrips(tripsData);

      let slugToLoad = activeTripSlug;
      if (!hasResolvedEntryRef.current) {
        hasResolvedEntryRef.current = true;
        const entry = resolveInitialTripEntry(tripsData, getLocalTodayIso());
        if (entry.mode === "open_trip" && entry.tripSlug) {
          slugToLoad = entry.tripSlug;
          setActiveTripSlug(entry.tripSlug);
          setActiveDay(entry.initialDayNumber);
          setIsTripHubOpen(false);
        } else {
          slugToLoad = "";
          setActiveTripSlug("");
          setIsTripHubOpen(true);
        }
      }

      if (!slugToLoad) {
        setPlaces([]);
        return;
      }

      const [placesData, expData, layersData, groupsData] = await Promise.all([
        fetchPlaces(slugToLoad),
        fetchExpenses(slugToLoad),
        fetchPlaceLayers(slugToLoad).catch(() => DEFAULT_PLACE_LAYERS),
        fetchRouteGroups(slugToLoad).catch(() => []),
      ]);
      setPlaces(placesData);
      setTotalSpentEur(expData.total_base_eur || 0);
      if (layersData && layersData.length > 0) {
        setPlaceLayers(layersData);
      }
      if (Array.isArray(groupsData)) {
        setRouteGroups(groupsData);
      }
    } catch {
      /* offline or initial test render */
    }
  }, [activeTripSlug]);

  const geo = useGeoTracker(
    activeTripSlug,
    activeUser,
    refreshTripData,
    !isArchivedCurrentTrip && !isTripHubOpen && Boolean(activeTripSlug)
  );
  const parkingTimer = useParkingTimer(geo.parkingPlace, pushActionToast);
  const aiTasks = useAiTasks();

  const firstActiveTask = aiTasks.activeTasks[0];
  const activeAiTaskLabel = firstActiveTask
    ? `ИИ готовит ответ: «${firstActiveTask.title}» (${aiTasks.getElapsedSec(
        firstActiveTask.startedAtMs
      )} с)...`
    : null;

  const activePlaceTask = selectedPlace
    ? aiTasks.activeTasks.find(
        (task) => task.kind === "guide" && task.placeId === selectedPlace.id
      )
    : undefined;
  const activeChatTask = aiTasks.activeTasks.find(
    (task) => task.kind === "chat"
  );

  const isAuthenticated = Boolean(userAccount) || Boolean(import.meta.env.VITEST);

  useEffect(() => {
    if (!authChecked || !isAuthenticated) return;
    refreshTripData();
  }, [authChecked, isAuthenticated, refreshTripData]);

  const refreshCurrentSession = useCallback(async () => {
    try {
      const account = await fetchCurrentUser();
      if (account) {
        setUserAccount(account);
        setAuthGateError(null);
        if (account.name) {
          setActiveUser(account.name);
        }
      }
    } catch {
      /* Сессия еще не установлена */
    }
  }, []);

  // Восстановление авторизованного профиля Google (30-дневная httpOnly cookie) и обработка редиректа OAuth Callback
  useEffect(() => {
    let oauthReturnTrip = "";
    try {
      const searchParams = new URLSearchParams(window.location.search);
      const oauthConnected = searchParams.get("oauth_connected");
      const oauthLogin = searchParams.get("oauth_login");
      const oauthError = searchParams.get("oauth_error");
      oauthReturnTrip = searchParams.get("trip") || "";
      if (oauthConnected || oauthLogin || oauthError) {
        if (oauthConnected === "1") {
          pushActionToast("Google Calendar и Gmail подключены");
        } else if (oauthLogin === "1") {
          pushActionToast("Вход через Google выполнен");
        } else if (oauthError) {
          setAuthGateError(oauthError);
          pushActionToast(`Ошибка подключения Google: ${oauthError}`);
        }
        const cleanUrl = `${window.location.pathname}${window.location.hash}`;
        window.history.replaceState({}, "", cleanUrl || "/");
      }
    } catch {
      /* безопасно в окружениях без window.history */
    }

    fetchCurrentUser()
      .then((account) => {
        if (account) {
          setUserAccount(account);
          setAuthGateError(null);
          if (account.name) {
            setActiveUser(account.name);
          }
        }
      })
      .catch(() => {
        /* Пользователь еще не вошел в аккаунт — показываем Auth Gate */
        setUserAccount(null);
      })
      .finally(() => {
        setAuthChecked(true);
      });

    if (oauthReturnTrip) {
      hasResolvedEntryRef.current = true;
      setActiveTripSlug(oauthReturnTrip);
      setIsTripHubOpen(false);
      setCityImportsSignal((c) => c + 1);
    }
  }, [pushActionToast]);

  const handleSelectTrip = useCallback(
    (slug: string, explicitTrip?: TripSettings) => {
      const found =
        explicitTrip || trips.find((tr) => tr.slug === slug) || null;
      const startDay = resolveDefaultDayForOpenedTrip(found, getLocalTodayIso());
      hasResolvedEntryRef.current = true;
      setShowArchivedGpsMarkers(false);
      setNearMeMode(false);
      setActiveDay(startDay);
      setActiveTripSlug(slug);
      setIsTripHubOpen(false);
      setUserAccount((prev) =>
        prev ? { ...prev, active_trip_slug: slug } : prev
      );
      void updateUserActiveTrip({ active_trip_slug: slug }).catch(() => {
        /* ignore offline in test */
      });
    },
    [trips]
  );

  const handleGoogleLogin = useCallback(async () => {
    setAuthGateError(null);
    try {
      const pubCfg = await fetchPublicClientConfig().catch(() => null);
      if (pubCfg?.google_oauth_client_id) {
        const res = await fetchGoogleOfflineConsentUrl({
          frontendOrigin: window.location.origin,
          tripSlug: activeTripSlug || undefined,
          mode: "login",
        });
        window.location.assign(res.authorization_url);
        return;
      }

      // Локальный/тестовый фоллбэк, если на сервере не настроен GOOGLE_CLIENT_ID
      const account = await loginWithGoogle({
        name: "Путешественник",
        email: "dev@example.com",
        active_trip_slug: activeTripSlug,
        preferred_lang: locale,
        preferred_theme: theme,
      });
      setUserAccount(account);
      if (account.name) {
        setActiveUser(account.name);
      }
      if (account.active_trip_slug) {
        setActiveTripSlug(account.active_trip_slug);
      }
      pushActionToast(`Вход выполнен: ${account.name} (${account.email})`);
    } catch (err) {
      const msg = extractApiErrorMessage(err) || "Не удалось выполнить вход через Google";
      setAuthGateError(msg);
      pushActionToast(msg);
    }
  }, [activeTripSlug, locale, theme, pushActionToast]);

  const handleLogout = useCallback(async () => {
    try {
      await logoutUserAccount();
    } catch {
      /* ignore network errors on logout */
    }
    setUserAccount(null);
    setTrips([]);
    setPlaces([]);
    setActiveTripSlug("");
    pushActionToast("Вы вышли из аккаунта Google");
  }, [pushActionToast]);

  // Горячие клавиши: Ctrl+Z / Cmd+Z (Отмена действия) и Escape (Снятие выделения)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isEditable =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable);
      if (
        !isEditable &&
        (e.metaKey || e.ctrlKey) &&
        !e.shiftKey &&
        e.key.toLowerCase() === "z"
      ) {
        e.preventDefault();
        handleExecuteUndo();
        return;
      }
      if (e.key === "Escape") {
        setFocusedPlaceId(null);
        setSelectedLegStopId(null);
        setSelectedGroupId(null);
        setSelectedPlaceIds([]);
        setIsMultiSelectMode(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleExecuteUndo]);

  const isCityTripMode = activeTripObj?.trip_mode === "city";

  useEffect(() => {
    if (
      isTripHubOpen ||
      !activeTripSlug ||
      isCityTripMode ||
      activeDay === null
    ) {
      setRouteResult(null);
      setDayWeatherMap({});
      return;
    }
    calculateDayRoute(activeTripSlug, {
      day_number: activeDay,
      start_time: "09:00",
      preview_place_id: previewPlaceId,
    })
      .then(setRouteResult)
      .catch(() => setRouteResult(null));

    fetchDayWeather(activeTripSlug, activeDay)
      .then((res) => {
        const nextMap: Record<number, StopWeatherInfo> = {};
        for (const item of res.stops || []) {
          nextMap[item.place_id] = item;
        }
        setDayWeatherMap(nextMap);
      })
      .catch(() => setDayWeatherMap({}));
  }, [
    activeTripSlug,
    activeDay,
    places,
    previewPlaceId,
    isCityTripMode,
    isTripHubOpen,
  ]);

  const handleCreateTrip = async (name: string) => {
    const created = await createNewTrip({ name });
    setTrips((prev) => [...prev, created]);
    handleSelectTrip(created.slug);
  };

  const runBatchAiEnrichmentByDays = async (
    forceRefresh: boolean = true,
    includeStepPrefix: boolean = true
  ) => {
    const totalDays = 8;
    let totalUpdated = 0;
    for (let day = 1; day <= totalDays; day += 1) {
      const pct = Math.round(15 + (day / totalDays) * 70);
      setEnrichProgress({
        isOpen: true,
        stepTitle: includeStepPrefix
          ? `Шаг 2/3: ИИ проверяет День ${day} из ${totalDays}...`
          : `ИИ проверяет День ${day} из ${totalDays}...`,
        stepDetail: `Пакетный запрос к Gemini + Google Search для точек Дня ${day}...`,
        percent: pct,
      });
      try {
        const res = await enrichPlacesWithAI(activeTripSlug, {
          day_number: day,
          force_refresh: forceRefresh,
          user_name: activeUser,
        });
        totalUpdated += res.updated_count || 0;
      } catch {
        /* Продолжаем обработку следующих дней */
      }
    }
    return totalUpdated;
  };

  const handleImportKml = async (file: File) => {
    try {
      setEnrichProgress({
        isOpen: true,
        stepTitle: "Шаг 1/3: Чтение KML и геокодинг...",
        stepDetail: `Разбор структуры папок, иконок <styleUrl>, парковок и альтернативных веток («${file.name}»)...`,
        percent: 12,
      });
      await importKmlFile(activeTripSlug, file, activeUser);
      await refreshTripData();

      const updatedCount = await runBatchAiEnrichmentByDays(false, true);

      setEnrichProgress({
        isOpen: true,
        stepTitle: "Шаг 3/3: Построение маршрута...",
        stepDetail: `Пересчет тайминга OSRM, пеших подходов и сохранение проверенных данных (${updatedCount} точек)...`,
        percent: 95,
      });
      await refreshTripData();
      setEnrichProgress({
        isOpen: true,
        stepTitle: "Импорт KML и ИИ-проверка завершены",
        stepDetail: `Проверено и обновлено точек через ИИ: ${updatedCount}`,
        percent: 100,
        isFinished: true,
      });
      pushActionToast("Обновление данных и высот завершено", {
        persistent: true,
      });
      window.setTimeout(() => setEnrichProgress(null), 1800);
    } catch {
      setEnrichProgress(null);
      pushActionToast("Ошибка при импорте KML");
    }
  };

  const handleEnrichPlacesAi = async () => {
    try {
      const updatedCount = await runBatchAiEnrichmentByDays(true, true);
      setEnrichProgress({
        isOpen: true,
        stepTitle: "Шаг 3/3: Построение маршрута...",
        stepDetail: "Сохранение проверенных цен (на 1 чел.), рейтингов и высот в базу поездки...",
        percent: 95,
      });
      await refreshTripData();
      setEnrichProgress({
        isOpen: true,
        stepTitle: "Данные точек обновлены через ИИ",
        stepDetail: `Успешно проверено и обогащено локаций: ${updatedCount}`,
        percent: 100,
        isFinished: true,
      });
      pushActionToast(
        `Обновление данных и высот завершено (${updatedCount} точек)`,
        { persistent: true }
      );
      window.setTimeout(() => setEnrichProgress(null), 1800);
    } catch {
      setEnrichProgress(null);
      pushActionToast("Не удалось обновить данные точек через ИИ");
    }
  };

  const handleSaveParking = async (note?: string) => {
    const lat = geo.consensus?.lat || 48.7799;
    const lng = geo.consensus?.lng || 18.5775;
    await saveParkingLocation(activeTripSlug, {
      lat,
      lng,
      note: note || "Парковка группы",
      user_name: activeUser,
    });
    await geo.refreshGpsState();
    await refreshTripData();
  };

  const handleSaveParkingWithTimer = async (
    note: string,
    durationMin: number | null
  ) => {
    const lat = geo.consensus?.lat || 48.7799;
    const lng = geo.consensus?.lng || 18.5775;
    await saveParkingLocation(activeTripSlug, {
      lat,
      lng,
      note: note || "Парковка группы",
      user_name: activeUser,
      duration_min: durationMin,
    });
    await geo.refreshGpsState();
    await refreshTripData();
    if (durationMin && durationMin > 0) {
      pushActionToast(`Парковка сохранена: таймер на ${durationMin} мин запущен`);
    } else {
      pushActionToast("Бесплатная парковка сохранена");
    }
  };

  const handleClearParking = async () => {
    if (geo.parkingPlace) {
      try {
        await deletePlace(activeTripSlug, geo.parkingPlace.id, activeUser);
      } catch {
        /* ignore offline in test */
      }
      await geo.refreshGpsState();
      await refreshTripData();
      pushActionToast("Точка парковки сброшена");
    }
  };

  const computeTripDayDateIso = (
    startDateStr: string | undefined,
    dayNum: number
  ): string => {
    if (!startDateStr) return getLocalTodayIso();
    const parts = startDateStr.slice(0, 10).split("-").map(Number);
    if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
      const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
      dt.setUTCDate(dt.getUTCDate() + Math.max(0, dayNum - 1));
      return dt.toISOString().slice(0, 10);
    }
    return startDateStr;
  };

  const activeDayPlan: DayPlan = {
    day_number: activeDay ?? 1,
    date:
      routeResult?.date_str ||
      computeTripDayDateIso(activeTripObj?.start_date, activeDay ?? 1),
    title: `День ${activeDay ?? 1}`,
    region: activeTripObj?.base_city_name || activeTripObj?.name || "",
    start_time: isCityTripMode ? null : "09:00",
  };

  const handleShareDayWhatsApp = async () => {
    const dayNum = activeDay ?? 1;
    try {
      const res = await fetchMorningBriefing(activeTripSlug, dayNum);
      openWhatsAppBriefingShare(res.share_text);
      void sendMorningBriefing(activeTripSlug, dayNum, activeUser);
    } catch {
      openWhatsAppBriefingShare(
        buildClientFallbackBriefingText(activeDayPlan, places)
      );
    }
  };

  const handleShareDayTelegram = async () => {
    const dayNum = activeDay ?? 1;
    try {
      const res = await sendMorningBriefing(
        activeTripSlug,
        dayNum,
        activeUser
      );
      if (res.telegram_sent) {
        pushActionToast("Утренняя сводка дня отправлена в Telegram-чат");
      } else {
        openTelegramBriefingShare(res.share_text);
      }
    } catch {
      openTelegramBriefingShare(
        buildClientFallbackBriefingText(activeDayPlan, places)
      );
    }
  };

  const handleAddUnplannedPlace = async (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean,
    targetDay?: number,
    targetSortOrder?: number,
    layerCategory: LayerCategory = "attraction",
    insertAfterPlaceId?: number
  ) => {
    const dayToUse = targetDay ?? activeDay ?? 1;
    const created = await createPlace(activeTripSlug, {
      name,
      lat,
      lng,
      day_number: dayToUse,
      sort_order: insertAfterPlaceId !== undefined ? undefined : targetSortOrder,
      insert_after_place_id: insertAfterPlaceId,
      layer_category: layerCategory,
      is_active_in_route: true,
      is_unplanned: true,
      created_by: activeUser,
      generate_ai_guide: false,
    });
    try {
      const freshPlaces = await fetchPlaces(activeTripSlug);
      setPlaces(freshPlaces);
    } catch {
      setPlaces((prev) => [...prev, created]);
    }
    if (activeDay === null && targetDay) {
      setActiveDay(targetDay);
      setNearMeMode(false);
    }
    setFocusedPlaceId(created.id);
    setSelectedLegStopId(null);
    pushActionToast(
      `Точка «${created.name}» добавлена в маршрут Дня ${
        created.day_number || dayToUse
      }`
    );
    if (!navigateImmediately) {
      void aiTasks.startPlaceGuideTask(
        activeTripSlug,
        created,
        "generate",
        activeUser
      );
    }
  };

  const handleRenamePlace = async (place: Place, newName: string) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      name: newName,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    pushActionToast(`Точка переименована в «${updated.name}»`);
  };

  const handleDeletePlace = async (place: Place) => {
    const snapshot = { ...place };
    await deletePlace(activeTripSlug, place.id, activeUser);
    setPlaces((prev) => prev.filter((p) => p.id !== place.id));
    if (focusedPlaceId === place.id) setFocusedPlaceId(null);
    if (selectedLegStopId === place.id) setSelectedLegStopId(null);

    const onUndo = pushUndoEntry(
      `удаление «${snapshot.name}»`,
      async () => {
        const restored = await createPlace(activeTripSlug, {
          name: snapshot.name,
          lat: snapshot.lat,
          lng: snapshot.lng,
          day_number: snapshot.day_number ?? 1,
          sort_order: snapshot.sort_order,
          layer_category: snapshot.layer_category,
          transport_mode: snapshot.transport_mode,
          planned_duration_min: snapshot.planned_duration_min,
          is_active_in_route: snapshot.is_active_in_route,
          is_unplanned: snapshot.is_unplanned,
          open_time: snapshot.open_time,
          close_time: snapshot.close_time,
          requires_daylight: snapshot.requires_daylight,
          rating: snapshot.rating,
          reviews_count: snapshot.reviews_count,
          price_level: snapshot.price_level,
          created_by: activeUser,
          generate_ai_guide: false,
        });
        try {
          const fresh = await fetchPlaces(activeTripSlug);
          setPlaces(fresh);
        } catch {
          setPlaces((prev) => [...prev, restored]);
        }
      }
    );

    pushActionToast(`Точка «${place.name}» удалена из маршрута`, { onUndo });
  };

  const handleMovePlace = async (
    place: Place,
    nextLat: number,
    nextLng: number
  ) => {
    const prevLat = place.lat;
    const prevLng = place.lng;
    const prevName = place.name;

    const updated = await updatePlace(activeTripSlug, place.id, {
      lat: nextLat,
      lng: nextLng,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));

    const onUndo = pushUndoEntry(
      `перемещение «${prevName}»`,
      async () => {
        const reverted = await updatePlace(activeTripSlug, place.id, {
          lat: prevLat,
          lng: prevLng,
          name: prevName,
          updated_by: activeUser,
        });
        setPlaces((prev) =>
          prev.map((p) => (p.id === reverted.id ? reverted : p))
        );
      }
    );

    pushActionToast(`Координаты «${place.name}» обновлены`, { onUndo });
  };

  const handleReorderPlaces = async (
    dayNumber: number,
    orderedIds: number[]
  ) => {
    const prevOrderedIds = places
      .filter((p) => p.day_number === dayNumber)
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      .map((p) => p.id);

    const orderMap = new Map(orderedIds.map((id, idx) => [id, idx + 1]));
    setPlaces((prev) =>
      prev.map((p) =>
        p.day_number === dayNumber && orderMap.has(p.id)
          ? { ...p, sort_order: orderMap.get(p.id)! }
          : p
      )
    );
    const updatedDayList = await reorderDayPlaces(
      activeTripSlug,
      dayNumber,
      orderedIds,
      activeUser
    );
    const updMap = new Map(updatedDayList.map((u) => [u.id, u]));
    setPlaces((prev) => prev.map((p) => updMap.get(p.id) || p));

    const onUndo = pushUndoEntry(
      `изменение порядка в Дне ${dayNumber}`,
      async () => {
        const revertedList = await reorderDayPlaces(
          activeTripSlug,
          dayNumber,
          prevOrderedIds,
          activeUser
        );
        const revMap = new Map(revertedList.map((u) => [u.id, u]));
        setPlaces((prev) => prev.map((p) => revMap.get(p.id) || p));
      }
    );

    pushActionToast(`Порядок точек в Дне ${dayNumber} обновлен`, { onUndo });
  };

  /**
   * Запускает алгоритмическое 2-opt распутывание возвратных петель маршрута дня
   * с сохранением старта, финиша и неразрывных пар «Парковка + Объект».
   */
  const handleUnloopDay = async (dayNumber: number) => {
    const prevOrderedIds = places
      .filter((p) => p.day_number === dayNumber)
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      .map((p) => p.id);

    const updatedDayList = await unloopDayPlaces(
      activeTripSlug,
      dayNumber,
      activeUser
    );
    const updMap = new Map(updatedDayList.map((u) => [u.id, u]));
    setPlaces((prev) => prev.map((p) => updMap.get(p.id) || p));

    const newOrderedIds = [...updatedDayList]
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      .map((u) => u.id);
    const hasChanged =
      newOrderedIds.length === prevOrderedIds.length &&
      newOrderedIds.some((id, idx) => id !== prevOrderedIds[idx]);

    if (hasChanged) {
      const onUndo = pushUndoEntry(
        `распутывание петель в Дне ${dayNumber}`,
        async () => {
          const revertedList = await reorderDayPlaces(
            activeTripSlug,
            dayNumber,
            prevOrderedIds,
            activeUser
          );
          const revMap = new Map(revertedList.map((u) => [u.id, u]));
          setPlaces((prev) => prev.map((p) => revMap.get(p.id) || p));
        }
      );
      pushActionToast(`Возвратные петли в Дне ${dayNumber} распутаны`, {
        onUndo,
      });
    } else {
      pushActionToast(
        `Маршрут Дня ${dayNumber} проверен — возвратных петель не обнаружено`
      );
    }
  };

  const handleTogglePlaceActive = async (
    place: Place,
    _requestedActive?: boolean
  ) => {
    const prevActive = place.is_active_in_route;
    const currentlyChecked = Boolean(
      place.is_active_in_route || previewPlaceId === place.id
    );
    if (currentlyChecked) {
      if (previewPlaceId === place.id) {
        setPreviewPlaceId(null);
      }
      if (place.is_active_in_route) {
        const updated = await updatePlace(activeTripSlug, place.id, {
          is_active_in_route: false,
          updated_by: activeUser,
        });
        setPlaces((prev) =>
          prev.map((p) => (p.id === updated.id ? updated : p))
        );
      }
      const onUndo = pushUndoEntry(
        `отключение «${place.name}»`,
        async () => {
          const reverted = await updatePlace(activeTripSlug, place.id, {
            is_active_in_route: prevActive,
            updated_by: activeUser,
          });
          setPlaces((prev) =>
            prev.map((p) => (p.id === reverted.id ? reverted : p))
          );
        }
      );
      pushActionToast(`Точка «${place.name}» отключена из маршрута`, {
        onUndo,
      });
    } else {
      if (previewPlaceId === place.id) {
        setPreviewPlaceId(null);
      }
      const updated = await updatePlace(activeTripSlug, place.id, {
        is_active_in_route: true,
        updated_by: activeUser,
      });
      try {
        const freshPlaces = await fetchPlaces(activeTripSlug);
        setPlaces(freshPlaces);
      } catch {
        setPlaces((prev) =>
          prev.map((p) => (p.id === updated.id ? updated : p))
        );
      }
      setFocusedPlaceId(updated.id);
      setSelectedLegStopId(null);
      const onUndo = pushUndoEntry(
        `включение «${place.name}»`,
        async () => {
          const reverted = await updatePlace(activeTripSlug, place.id, {
            is_active_in_route: prevActive,
            updated_by: activeUser,
          });
          setPlaces((prev) =>
            prev.map((p) => (p.id === reverted.id ? reverted : p))
          );
        }
      );
      pushActionToast(`Точка «${place.name}» включена в маршрут`, { onUndo });
    }
  };

  const handleSwitchAlternative = async (
    place: Place,
    siblingPlaces: Place[]
  ) => {
    const currentlyChecked = Boolean(
      place.is_active_in_route || previewPlaceId === place.id
    );
    if (currentlyChecked) {
      await handleTogglePlaceActive(place, false);
      return;
    }
    if (previewPlaceId !== null) {
      setPreviewPlaceId(null);
    }
    const activeSiblings = siblingPlaces.filter((s) => s.is_active_in_route);
    const updatedList = await Promise.all([
      updatePlace(activeTripSlug, place.id, {
        is_active_in_route: true,
        updated_by: activeUser,
      }),
      ...activeSiblings.map((sib) =>
        updatePlace(activeTripSlug, sib.id, {
          is_active_in_route: false,
          updated_by: activeUser,
        })
      ),
    ]);
    const updMap = new Map(updatedList.map((u) => [u.id, u]));
    setPlaces((prev) => prev.map((p) => updMap.get(p.id) || p));
    setFocusedPlaceId(place.id);
    setSelectedLegStopId(null);
    pushActionToast(`Выбрана альтернатива «${place.name}»`);
  };

  const handleChangePlaceDuration = async (
    place: Place,
    newDurationMin: number
  ) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      planned_duration_min: newDurationMin,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  };

  const handleChangePlaceLayer = async (
    place: Place,
    newLayerSlug: LayerCategory
  ) => {
    const layerMeta = placeLayers.find((l) => l.slug === newLayerSlug);
    const patchPayload: Record<string, unknown> = {
      layer_category: newLayerSlug,
      updated_by: activeUser,
    };
    if (newLayerSlug === "waypoint") {
      patchPayload.transport_mode = "pass_through";
      patchPayload.planned_duration_min = 0;
    } else if (newLayerSlug === "parking" || newLayerSlug === "hotel") {
      patchPayload.planned_duration_min = 0;
    } else if (layerMeta) {
      patchPayload.transport_mode = layerMeta.default_transport_mode;
    }
    const updated = await updatePlace(activeTripSlug, place.id, patchPayload);
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    pushActionToast(`Слой точки «${place.name}» изменен`);
  };

  const handleCreateCustomLayer = async (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }): Promise<PlaceLayer> => {
    const createdLayer = await createPlaceLayer(activeTripSlug, payload);
    setPlaceLayers((prev) => [...prev, createdLayer]);
    pushActionToast(`Создан новый слой «${createdLayer.title_ru}»`);
    return createdLayer;
  };

  const handleChangeTransportMode = async (
    place: Place,
    nextMode: TransportMode
  ) => {
    const patchPayload: Record<string, unknown> = {
      transport_mode: nextMode,
      updated_by: activeUser,
    };
    if (nextMode === "pass_through") {
      patchPayload.planned_duration_min = 0;
    }
    const updated = await updatePlace(activeTripSlug, place.id, patchPayload);
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    const modeLabel =
      nextMode === "walking"
        ? "Пешком"
        : nextMode === "pass_through"
        ? "Точка трассы (0 мин)"
        : nextMode === "transit"
        ? "Общественный транспорт"
        : nextMode === "cycling"
        ? "Вело/Самокат"
        : "На авто";
    pushActionToast(`Режим для «${place.name}»: ${modeLabel}`);
  };

  const handleAcceptPreviewPlace = async (placeId: number) => {
    const updated = await updatePlace(activeTripSlug, placeId, {
      is_active_in_route: true,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    setPreviewPlaceId(null);
    setFocusedPlaceId(updated.id);
    pushActionToast("Изменения приняты в основной маршрут");
  };

  const handleApplyBranchPreset = async (
    _branchGroup: string,
    mode: "option1" | "option2" | "both",
    groupPlaces: Place[]
  ) => {
    const updates = groupPlaces.map((pl) => {
      const shouldBeActive =
        mode === "both"
          ? true
          : mode === "option1"
          ? pl.branch_option === 1
          : pl.branch_option === 2;
      return updatePlace(activeTripSlug, pl.id, {
        is_active_in_route: shouldBeActive,
        updated_by: activeUser,
      });
    });
    const updatedList = await Promise.all(updates);
    const updMap = new Map(updatedList.map((u) => [u.id, u]));
    setPlaces((prev) => prev.map((p) => updMap.get(p.id) || p));
    const label =
      mode === "both"
        ? "Включены обе ветки"
        : mode === "option1"
        ? "Выбран Вариант 1"
        : "Выбран Вариант 2";
    pushActionToast(`${label} (${groupPlaces.length} точек обновлено)`);
  };

  const handleForceKeepPlace = async (place: Place) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      force_keep_despite_conflict: true,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  };

  const handleSkipPlace = async (place: Place, reason: string) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      status: "skipped",
      is_active_in_route: false,
      skip_reason: reason,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  };

  const handlePostponePlace = async (place: Place, targetDay: number) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      postponed_to_day: targetDay,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    pushActionToast(
      `Точка «${place.name}» перенесена на День ${targetDay}`
    );
  };


  const handleRestoreSkippedPlace = async (place: Place) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      status: "planned",
      is_active_in_route: true,
      skip_reason: null,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  };

  const handlePromoteStop = async (stop: UnconfirmedStop) => {
    const stopName = stop.suggested_name || "Живописная остановка";
    const targetDay = activeDay || 1;
    await promoteUnconfirmedStop(activeTripSlug, stop.id, {
      name: stopName,
      day_number: targetDay,
      user_name: activeUser,
    });
    await geo.refreshGpsState();
    await refreshTripData();
    pushActionToast(
      `Остановка «${stopName}» встроена в День ${targetDay} между ближайшими точками`
    );
  };

  const handleDiscardStop = async (stopId: number) => {
    await discardUnconfirmedStop(activeTripSlug, stopId);
    await geo.refreshGpsState();
  };

  const handleLoadHotelLinks = async () => {
    if (!activeDay) return;
    const links = await fetchEveningHotelLinks(activeTripSlug, activeDay);
    setHotelLinks(links);
  };

  /**
   * Мульти-выбор точек маршрута (Ctrl/Cmd + клик, Shift + клик по диапазону или тап в режиме [Выбор]).
   */
  const handleSelectPlaceMulti = (
    place: Place,
    modifiers: { ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }
  ) => {
    setSelectedGroupId(null);
    setSelectedLegStopId(null);
    if (modifiers.shiftKey && selectedPlaceIds.length > 0 && activeDay !== null) {
      const dayOrdered = places
        .filter((p) => p.day_number === activeDay && p.status !== "skipped")
        .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
      const anchorId = selectedPlaceIds[0];
      const anchorIdx = dayOrdered.findIndex((p) => p.id === anchorId);
      const targetIdx = dayOrdered.findIndex((p) => p.id === place.id);
      if (anchorIdx !== -1 && targetIdx !== -1) {
        const start = Math.min(anchorIdx, targetIdx);
        const end = Math.max(anchorIdx, targetIdx);
        const rangeIds = dayOrdered.slice(start, end + 1).map((p) => p.id);
        setSelectedPlaceIds(
          Array.from(new Set([...selectedPlaceIds, ...rangeIds]))
        );
        return;
      }
    }
    setSelectedPlaceIds((prev) =>
      prev.includes(place.id)
        ? prev.filter((id) => id !== place.id)
        : [...prev, place.id]
    );
  };

  const handleLongPressPlace = (place: Place) => {
    setIsMultiSelectMode(true);
    setSelectedGroupId(null);
    setSelectedLegStopId(null);
    setSelectedPlaceIds((prev) =>
      prev.includes(place.id) ? prev : [...prev, place.id]
    );
    pushActionToast("Включен режим мульти-выбора точек");
  };

  const handleCreateRouteGroup = async (
    title: string,
    color: string,
    placeIds: number[]
  ) => {
    const dayToUse = activeDay || 1;
    // Непрерывный участок всегда включает все активные точки между начальной и конечной точкой
    const dayActiveOrdered = places
      .filter(
        (p) =>
          p.day_number === dayToUse &&
          p.status !== "skipped" &&
          Boolean(p.is_active_in_route)
      )
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
    const idSet = new Set(placeIds);
    const matchedIndices: number[] = [];
    dayActiveOrdered.forEach((p, idx) => {
      if (idSet.has(p.id)) matchedIndices.push(idx);
    });
    const continuousPlaceIds =
      matchedIndices.length >= 2
        ? dayActiveOrdered
            .slice(Math.min(...matchedIndices), Math.max(...matchedIndices) + 1)
            .map((p) => p.id)
        : placeIds;

    const created = await createRouteGroup(activeTripSlug, {
      day_number: dayToUse,
      title,
      color,
      place_ids: continuousPlaceIds,
    });
    setRouteGroups((prev) => [...prev, created]);
    setSelectedPlaceIds([]);
    setIsMultiSelectMode(false);
    setSelectedGroupId(created.id);
    pushActionToast(
      `Создан участок «${created.title}» (${created.place_ids.length} т.)`
    );
  };

  const handleAddPlacesToGroup = async (
    groupId: number,
    placeIdsToAdd: number[]
  ) => {
    const targetGrp = routeGroups.find((g) => g.id === groupId);
    if (!targetGrp) return;
    const prevIds = [...targetGrp.place_ids];
    const combinedSet = new Set([...targetGrp.place_ids, ...placeIdsToAdd]);
    const dayOrderedIds = places
      .filter((p) => p.day_number === targetGrp.day_number)
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)
      .map((p) => p.id)
      .filter((id) => combinedSet.has(id));
    const finalIds =
      dayOrderedIds.length > 0 ? dayOrderedIds : Array.from(combinedSet);
    const updated = await updateRouteGroup(activeTripSlug, groupId, {
      place_ids: finalIds,
    });
    setRouteGroups((prev) =>
      prev.map((g) => (g.id === updated.id ? updated : g))
    );
    setSelectedPlaceIds([]);
    setIsMultiSelectMode(false);
    setSelectedGroupId(updated.id);
    const onUndo = pushUndoEntry(
      `добавление в группу «${updated.title}»`,
      async () => {
        const reverted = await updateRouteGroup(activeTripSlug, groupId, {
          place_ids: prevIds,
        });
        setRouteGroups((prev) =>
          prev.map((g) => (g.id === reverted.id ? reverted : g))
        );
      }
    );
    pushActionToast(`Точки добавлены в группу «${updated.title}»`, { onUndo });
  };

  const handleRemovePlaceFromGroup = async (
    groupId: number,
    placeId: number
  ) => {
    const targetGrp = routeGroups.find((g) => g.id === groupId);
    const prevIds = targetGrp ? [...targetGrp.place_ids] : [];
    const updated = await updateRouteGroup(activeTripSlug, groupId, {
      remove_place_id: placeId,
    });
    setRouteGroups((prev) =>
      prev.map((g) => (g.id === updated.id ? updated : g))
    );
    const onUndo = pushUndoEntry(
      `удаление точки из группы «${updated.title}»`,
      async () => {
        const reverted = await updateRouteGroup(activeTripSlug, groupId, {
          place_ids: prevIds,
        });
        setRouteGroups((prev) =>
          prev.map((g) => (g.id === reverted.id ? reverted : g))
        );
      }
    );
    pushActionToast(`Точка убрана из группы «${updated.title}»`, { onUndo });
  };

  const handleToggleCollapseGroup = async (group: RouteSegmentGroup) => {
    const updated = await updateRouteGroup(activeTripSlug, group.id, {
      is_collapsed: !group.is_collapsed,
    });
    setRouteGroups((prev) =>
      prev.map((g) => (g.id === updated.id ? updated : g))
    );
  };

  const handleDeleteRouteGroup = async (group: RouteSegmentGroup) => {
    await deleteRouteGroup(activeTripSlug, group.id);
    setRouteGroups((prev) => prev.filter((g) => g.id !== group.id));
    if (selectedGroupId === group.id) {
      setSelectedGroupId(null);
    }
    pushActionToast(`Группа «${group.title}» разгруппирована`);
  };

  /**
   * Встраивает транзитную формирующую точку трассы (`waypoint`, `0 мин`, `pass_through`)
   * при перетягивании маркера-узелка на выбранную дорогу или нажатии `+ Через эту дорогу`.
   */
  const handleInsertShapingWaypoint = async (
    lat: number,
    lng: number,
    prevPlaceId: number | null,
    nextPlaceId: number | null,
    customName?: string
  ) => {
    const dayToUse = activeDay ?? 1;
    const nextPlace =
      nextPlaceId !== null ? places.find((p) => p.id === nextPlaceId) : null;
    const targetSortOrder = nextPlace ? nextPlace.sort_order : undefined;

    let finalName = customName || `Точка трассы (${lat.toFixed(3)}, ${lng.toFixed(3)})`;
    if (!customName) {
      try {
        const geoRes = await reverseGeocodePoint(activeTripSlug, lat, lng);
        if (geoRes?.formatted_title || geoRes?.name) {
          finalName = `Трасса: ${geoRes.formatted_title || geoRes.name}`;
        }
      } catch {
        /* оставляем координатное имя при оффлайне */
      }
    }

    const created = await createPlace(activeTripSlug, {
      name: finalName,
      lat,
      lng,
      day_number: dayToUse,
      sort_order: prevPlaceId !== null ? undefined : targetSortOrder,
      insert_after_place_id: prevPlaceId ?? undefined,
      layer_category: "waypoint",
      transport_mode: "pass_through",
      planned_duration_min: 0,
      is_active_in_route: true,
      is_unplanned: true,
      created_by: activeUser,
      generate_ai_guide: false,
    });

    try {
      const freshPlaces = await fetchPlaces(activeTripSlug);
      setPlaces(freshPlaces);
    } catch {
      setPlaces((prev) => [...prev, created]);
    }

    // Если сегмент A -> B входил в группу, автоматически включаем новую транзитную точку в эту группу
    if (prevPlaceId !== null && nextPlaceId !== null) {
      const matchingGroups = routeGroups.filter(
        (g) =>
          g.day_number === dayToUse &&
          g.place_ids.includes(prevPlaceId) &&
          g.place_ids.includes(nextPlaceId)
      );
      for (const grp of matchingGroups) {
        try {
          await handleAddPlacesToGroup(grp.id, [created.id]);
        } catch {
          /* игнорируем ошибку синхронизации группы */
        }
      }
    }

    setSelectedLegStopId(null);
    setFocusedPlaceId(created.id);
    pushActionToast(`Маршрут перестроен через «${created.name}»`);
  };

  const handleFocusSinglePlace = useCallback(
    (pl: Place) => {
      setSelectedLegStopId(null);
      setSelectedGroupId(null);
      if (selectedPlaceIds.length > 0 || selectedGroupId !== null) {
        setSelectedPlaceIds([]);
        setFocusedPlaceId(pl.id);
        return;
      }
      setFocusedPlaceId((prev) => (prev === pl.id ? null : pl.id));
    },
    [selectedPlaceIds.length, selectedGroupId]
  );

  const handleClearAllSelection = useCallback(() => {
    setFocusedPlaceId(null);
    setSelectedLegStopId(null);
    setSelectedGroupId(null);
    setSelectedPlaceIds([]);
    setIsMultiSelectMode(false);
  }, []);

  const handleSelectGroupClean = useCallback((gid: number | null) => {
    setSelectedGroupId(gid);
    setSelectedLegStopId(null);
    setFocusedPlaceId(null);
    setSelectedPlaceIds([]);
    if (gid === null) {
      setIsMultiSelectMode(false);
    }
  }, []);

  return (
    <div
      dir={dir}
      className="min-h-screen h-screen flex flex-col bg-background text-foreground overflow-hidden"
    >
      <HeaderBar
        trips={trips}
        activeTripSlug={isTripHubOpen ? "" : activeTripSlug}
        onSelectTrip={(slug) => handleSelectTrip(slug)}
        onCreateTrip={handleCreateTrip}
        onOpenCreateTripWizard={() => setIsCreateWizardOpen(true)}
        onOpenTripHub={() => setIsTripHubOpen(true)}
        onOpenCityImportsModal={() => setCityImportsSignal((c) => c + 1)}
        onOpenEditTripSettings={
          activeTripObj ? () => setEditingTripSettings(activeTripObj) : undefined
        }
        onImportKml={handleImportKml}
        onEnrichPlacesAi={handleEnrichPlacesAi}
        activeUser={activeUser}
        onSelectUser={setActiveUser}
        userAccount={userAccount}
        onGoogleLogin={handleGoogleLogin}
        onLogout={handleLogout}
        onOpenTelegramSettings={() => setIsTelegramSettingsOpen(true)}
        hotelNavContext={isTripHubOpen ? null : headerHotelContext}
        onSaveParking={handleSaveParking}
        onOpenParkingModal={() => setIsParkingModalOpen(true)}
        parkingCountdownLabel={parkingTimer.countdownLabel}
        isParkingWarning={parkingTimer.isWarning15m}
        parkingPlace={geo.parkingPlace}
        nearMeMode={nearMeMode}
        onToggleNearMe={() => {
          const next = !nearMeMode;
          setNearMeMode(next);
          if (next) {
            setActiveDay(null);
          } else if (activeDay === null) {
            setActiveDay(1);
          }
          handleClearAllSelection();
        }}
        wcCoffeeCorridorMode={wcCoffeeCorridorMode}
        onToggleWcCoffeeCorridor={() => setWcCoffeeCorridorMode((v) => !v)}
        totalSpentEur={totalSpentEur}
        onOpenChat={() => setIsChatOpen(true)}
        onOpenStats={(dayFilter) => {
          setStatsDayFilter(dayFilter ?? null);
          setIsStatsOpen(true);
        }}
        theme={theme}
        onToggleTheme={toggleTheme}
        locale={locale}
        onChangeLocale={setLocale}
        activeAiTaskLabel={activeAiTaskLabel}
        enrichProgress={enrichProgress}
        t={t}
      />

      {/* Тост автоматического Check-in при остановке >= 4 минут (Тип А — постоянный оверлей, CLS = 0) */}
      {geo.autoCheckInToast && (
        <div
          role="status"
          className="fixed top-14 inset-x-0 mx-auto max-w-2xl z-[1100] px-3 pointer-events-none"
        >
          <div className="pointer-events-auto bg-card/95 backdrop-blur-md border border-border rounded-xl shadow-lg px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-green-500">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>
                Авто-чекин: «{geo.autoCheckInToast.placeName}» отмечено как посещенное
              </span>
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={geo.clearAutoCheckInToast}
                className="inline-flex items-center gap-1 bg-muted hover:bg-surface text-green-500 px-2 py-0.5 rounded font-semibold"
              >
                <Check className="w-3.5 h-3.5" />
                <span>Подтвердить</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  const found = places.find(
                    (p) => p.id === geo.autoCheckInToast?.placeId
                  );
                  if (found) setSelectedPlace(found);
                  geo.clearAutoCheckInToast();
                }}
                className="underline text-primary font-semibold"
              >
                Изменить / Отменить
              </button>
              <button
                type="button"
                onClick={geo.clearAutoCheckInToast}
                aria-label="Скрыть авто-чекин"
                className="text-muted-foreground hover:text-foreground p-0.5"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      <UnplannedStopsBar
        stops={geo.unconfirmedStops}
        onPromote={handlePromoteStop}
        onDiscard={handleDiscardStop}
        t={t}
      />

      {/* Обязательный экран входа (Auth Gate): пока пользователь не авторизован, интерфейс поездок скрыт за размытым оверлеем */}
      {(!authChecked || !isAuthenticated) && (
        <AuthGateOverlay
          isCheckingSession={!authChecked}
          authError={authGateError}
          onGoogleSignIn={handleGoogleLogin}
          onRefreshSession={refreshCurrentSession}
        />
      )}

      {/* Основная рабочая область: Trip Hub / City Mode v2 / Roadtrip */}
      <main
        className={`flex-1 flex flex-col lg:flex-row overflow-hidden relative ${
          !authChecked || !isAuthenticated
            ? "pointer-events-none select-none blur-sm"
            : ""
        }`}
      >
        {!isAuthenticated ? (
          <div className="flex-1 bg-surface" aria-hidden="true" />
        ) : isTripHubOpen || !activeTripObj ? (
          <TripHubView
            trips={trips}
            onOpenTrip={(slug) => handleSelectTrip(slug)}
            onOpenCreateWizard={() => setIsCreateWizardOpen(true)}
            onEditTrip={(tr) => setEditingTripSettings(tr)}
            onTripDeleted={async (deletedSlug) => {
              setTrips((prev) => prev.filter((item) => item.slug !== deletedSlug));
              if (activeTripSlug === deletedSlug) {
                setActiveTripSlug("");
                setIsTripHubOpen(true);
              }
              await refreshTripData();
            }}
            onNotify={(msg) => pushActionToast(msg)}
          />
        ) : isCityTripMode ? (
          <CityModeWorkspace
            trip={activeTripObj}
            userAccount={userAccount}
            activeUserName={activeUser}
            initialDayNumber={activeDay ?? 1}
            openImportsSignal={cityImportsSignal}
            places={places}
            locale={locale}
            onRefreshPlacesAndTrips={refreshTripData}
            onPlaceUpdatedInList={(upd) => {
              setPlaces((prev) =>
                prev.some((p) => p.id === upd.id)
                  ? prev.map((p) => (p.id === upd.id ? upd : p))
                  : [...prev, upd]
              );
            }}
            onOpenTripSettingsModal={() =>
              setEditingTripSettings(activeTripObj)
            }
            onHeaderHotelContextChange={setHeaderHotelContext}
            onActiveDayChange={(dayNum) => setActiveDay(dayNum)}
            onNotify={(msg) => pushActionToast(msg)}
          />
        ) : (
          <>
            <MapView
              tripSlug={activeTripSlug}
              tripStartDate={activeTripObj?.start_date}
              tripEndDate={activeTripObj?.end_date}
              isArchivedTrip={isArchivedCurrentTrip}
              showArchivedGpsMarkers={showArchivedGpsMarkers}
              onToggleArchivedGpsMarkers={() =>
                setShowArchivedGpsMarkers((v) => !v)
              }
              places={places}
              layers={placeLayers}
              onCreateCustomLayer={handleCreateCustomLayer}
              activeDay={activeDay}
              nearMeMode={nearMeMode}
              wcCoffeeCorridorMode={wcCoffeeCorridorMode}
              onToggleWcCoffeeCorridor={() => setWcCoffeeCorridorMode((v) => !v)}
              onSelectDay={(day, nearMe) => {
                setActiveDay(day);
                setNearMeMode(Boolean(nearMe));
                handleClearAllSelection();
              }}
              routeGeometry={routeResult?.geometry_coords || []}
              routeStops={routeResult?.stops || []}
              focusedPlaceId={focusedPlaceId}
              selectedLegStopId={selectedLegStopId}
              onFocusPlace={handleFocusSinglePlace}
              onSelectLeg={(stopId) => {
                setSelectedLegStopId(stopId);
                if (stopId) {
                  setFocusedPlaceId(stopId);
                  setSelectedGroupId(null);
                  setSelectedPlaceIds([]);
                }
              }}
              onClearSelection={handleClearAllSelection}
              routeGroups={routeGroups}
              selectedPlaceIds={selectedPlaceIds}
              selectedGroupId={selectedGroupId}
              isMultiSelectMode={isMultiSelectMode}
              onSelectGroup={handleSelectGroupClean}
              onSelectPlaceMulti={handleSelectPlaceMulti}
              onLongPressPlace={handleLongPressPlace}
              onInsertShapingWaypoint={handleInsertShapingWaypoint}
              onMovePlace={handleMovePlace}
              consensus={geo.consensus}
              onManualFixGps={geo.manualOverridePosition}
              onAddUnplannedPlace={handleAddUnplannedPlace}
              onOpenPlaceModal={setSelectedPlace}
              previewPlaceId={previewPlaceId}
              onTryInRoute={(pid) => setPreviewPlaceId(pid)}
              t={t}
            />

            {activeDay !== null && !nearMeMode && (
              <DayTimelineSheet
                activeDay={activeDay}
                places={places}
                weatherByPlaceId={dayWeatherMap}
                layers={placeLayers}
                routeResult={routeResult}
                previewPlaceId={previewPlaceId}
                onSetPreviewPlaceId={setPreviewPlaceId}
                onAcceptPreviewPlace={handleAcceptPreviewPlace}
                onTogglePlaceActive={handleTogglePlaceActive}
                onSwitchAlternative={handleSwitchAlternative}
                onApplyBranchPreset={handleApplyBranchPreset}
                onChangeDuration={handleChangePlaceDuration}
                onChangeLayer={handleChangePlaceLayer}
                onCreateCustomLayer={handleCreateCustomLayer}
                onChangeTransportMode={handleChangeTransportMode}
                onForceKeepPlace={handleForceKeepPlace}
                onSkipPlace={handleSkipPlace}
                onPostponePlace={handlePostponePlace}
                onRestoreSkippedPlace={handleRestoreSkippedPlace}
                onRenamePlace={handleRenamePlace}
                onDeletePlace={handleDeletePlace}
                onReorderPlaces={handleReorderPlaces}
                onUnloopDay={handleUnloopDay}
                onOpenPlaceModal={setSelectedPlace}
                onOpenMorningBriefing={() => setIsMorningBriefingOpen(true)}
                onShareDayWhatsApp={handleShareDayWhatsApp}
                onShareDayTelegram={handleShareDayTelegram}
                focusedPlaceId={focusedPlaceId}
                selectedLegStopId={selectedLegStopId}
                onFocusPlace={handleFocusSinglePlace}
                onSelectLeg={(stopId) => {
                  setSelectedLegStopId(stopId);
                  if (stopId) {
                    setFocusedPlaceId(stopId);
                    setSelectedGroupId(null);
                    setSelectedPlaceIds([]);
                  }
                }}
                routeGroups={routeGroups}
                selectedPlaceIds={selectedPlaceIds}
                selectedGroupId={selectedGroupId}
                isMultiSelectMode={isMultiSelectMode}
                onToggleMultiSelectMode={() => {
                  setIsMultiSelectMode((prev) => {
                    const next = !prev;
                    if (!next) setSelectedPlaceIds([]);
                    return next;
                  });
                }}
                onSelectPlaceMulti={handleSelectPlaceMulti}
                onLongPressPlace={handleLongPressPlace}
                onClearMultiSelect={handleClearAllSelection}
                onSelectGroup={handleSelectGroupClean}
                onCreateRouteGroup={handleCreateRouteGroup}
                onAddPlacesToGroup={handleAddPlacesToGroup}
                onRemovePlaceFromGroup={handleRemovePlaceFromGroup}
                onToggleCollapseGroup={handleToggleCollapseGroup}
                onDeleteRouteGroup={handleDeleteRouteGroup}
                canUndo={undoStack.length > 0}
                undoLabel={undoStack[0]?.label ?? null}
                onUndo={handleExecuteUndo}
                hotelLinks={hotelLinks}
                onLoadHotelLinks={handleLoadHotelLinks}
                t={t}
              />
            )}
          </>
        )}
      </main>

      <PlaceCardModal
        tripSlug={activeTripSlug}
        place={selectedPlace}
        weatherInfo={
          selectedPlace ? dayWeatherMap[selectedPlace.id] || null : null
        }
        layers={placeLayers}
        onCreateCustomLayer={handleCreateCustomLayer}
        activeUser={activeUser}
        onClose={() => setSelectedPlace(null)}
        onPlaceUpdated={(upd) => {
          setPlaces((prev) => prev.map((p) => (p.id === upd.id ? upd : p)));
          setSelectedPlace(upd);
        }}
        onExpenseAdded={refreshTripData}
        isGlobalAiLoading={Boolean(activePlaceTask)}
        globalAiProgressText={
          activePlaceTask
            ? formatAiProgressStage(
                aiTasks.getElapsedSec(activePlaceTask.startedAtMs)
              )
            : null
        }
        globalAiResult={
          selectedPlace ? aiTasks.placeResults[selectedPlace.id] || null : null
        }
        onStartBackgroundAiGuide={(pl, mode) =>
          aiTasks.startPlaceGuideTask(activeTripSlug, pl, mode, activeUser)
        }
        t={t}
      />

      <MorningBriefingModal
        tripSlug={activeTripSlug}
        dayPlan={activeDayPlan}
        places={places}
        isOpen={isMorningBriefingOpen}
        onClose={() => setIsMorningBriefingOpen(false)}
        onSelectPlace={(pl) => {
          setIsMorningBriefingOpen(false);
          setSelectedPlace(pl);
        }}
      />

      <ParkingModal
        isOpen={isParkingModalOpen}
        parkingPlace={geo.parkingPlace}
        countdownLabel={parkingTimer.countdownLabel}
        onClose={() => setIsParkingModalOpen(false)}
        onSaveParkingWithTimer={handleSaveParkingWithTimer}
        onClearParking={handleClearParking}
      />

      <GeminiChatDrawer
        isOpen={isChatOpen}
        onClose={() => setIsChatOpen(false)}
        tripSlug={activeTripSlug}
        activeUser={activeUser}
        consensus={geo.consensus}
        activeDay={activeDay}
        places={places}
        isGlobalChatLoading={Boolean(activeChatTask)}
        globalChatProgressText={
          activeChatTask
            ? formatAiProgressStage(
                aiTasks.getElapsedSec(activeChatTask.startedAtMs)
              )
            : null
        }
        lastGlobalChatReply={aiTasks.lastChatReply}
        onSendBackgroundQuestion={(payload) =>
          aiTasks.startChatQuestionTask(activeTripSlug, payload)
        }
        t={t}
      />

      <AiToastBanner
        toasts={aiTasks.completedToasts}
        actionToasts={actionToasts}
        onDismissToast={aiTasks.dismissToast}
        onDismissActionToast={dismissActionToast}
        onOpenToastTarget={(toast) => {
          if (toast.kind === "guide" && toast.placeId) {
            const found = places.find((p) => p.id === toast.placeId);
            if (found) setSelectedPlace(found);
          } else if (toast.kind === "chat") {
            setIsChatOpen(true);
          }
        }}
      />

      <StatsExportModal
        isOpen={isStatsOpen}
        dayFilter={statsDayFilter}
        onClose={() => setIsStatsOpen(false)}
        tripSlug={activeTripSlug}
      />

      <TelegramSettingsModal
        tripSlug={activeTripSlug}
        activeDayNumber={activeDay ?? 1}
        isOpen={isTelegramSettingsOpen}
        onClose={() => setIsTelegramSettingsOpen(false)}
      />

      <AiEnrichProgressModal
        progress={enrichProgress}
        onClose={() => setEnrichProgress(null)}
      />

      <CreateTripWizardModal
        isOpen={isCreateWizardOpen}
        activeUserName={activeUser}
        activeUserEmail={userAccount?.email || null}
        userAccount={userAccount}
        onClose={() => setIsCreateWizardOpen(false)}
        onOpenExistingTrip={(existingSlug) => handleSelectTrip(existingSlug)}
        onTripCreatedAndReady={async (created) => {
          setTrips((prev) =>
            prev.some((tItem) => tItem.slug === created.slug)
              ? prev
              : [...prev, created]
          );
          handleSelectTrip(created.slug, created);
        }}
        onNotify={(msg) => pushActionToast(msg)}
      />

      <TripSettingsEditModal
        isOpen={Boolean(editingTripSettings)}
        trip={editingTripSettings}
        onClose={() => setEditingTripSettings(null)}
        onOpenImportsModal={() => {
          setEditingTripSettings(null);
          setCityImportsSignal((c) => c + 1);
        }}
        onTripUpdated={async (updated) => {
          setTrips((prev) =>
            prev.map((item) => (item.slug === updated.slug ? updated : item))
          );
          await refreshTripData();
        }}
        onTripDeleted={async (deletedSlug) => {
          setTrips((prev) => prev.filter((item) => item.slug !== deletedSlug));
          if (activeTripSlug === deletedSlug) {
            setActiveTripSlug("");
            setPlaces([]);
            setIsTripHubOpen(true);
          }
          await refreshTripData();
        }}
        onNotify={(msg) => pushActionToast(msg)}
      />
    </div>
  );
};

export default App;
