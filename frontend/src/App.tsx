/**
 * Корневой компонент приложения `App` («TripPilot — Словакия 2026»).
 * Объединяет управление поездками, интерактивную карту `MapView`, симулятор
 * дневного маршрута `DayTimelineSheet`, карточку места `PlaceCardModal`,
 * баннер незапланированных остановок `UnplannedStopsBar`, ИИ-штурмана `GeminiChatDrawer`
 * и генератор отчетов `StatsExportModal` с полной поддержкой тем (Light/Dark) и RTL (иврит).
 */
import React, { useCallback, useEffect, useState } from "react";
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
  fetchEveningHotelLinks,
  fetchExpenses,
  fetchPlaceLayers,
  fetchPlaces,
  fetchRouteGroups,
  fetchTrips,
  importKmlFile,
  promoteUnconfirmedStop,
  reorderDayPlaces,
  reverseGeocodePoint,
  saveParkingLocation,
  updatePlace,
  updateRouteGroup,
} from "./api";

import {
  AiEnrichProgressModal,
  AiEnrichProgressState,
} from "./components/AiEnrichProgressModal";
import { AiToastBanner } from "./components/AiToastBanner";
import { DayTimelineSheet } from "./components/DayTimelineSheet";
import { GeminiChatDrawer } from "./components/GeminiChatDrawer";
import { HeaderBar } from "./components/HeaderBar";
import { MapView } from "./components/MapView";
import { PlaceCardModal } from "./components/PlaceCardModal";
import { DEFAULT_PLACE_LAYERS } from "./components/PlaceLayerSelector";
import { StatsExportModal } from "./components/StatsExportModal";
import { UnplannedStopsBar } from "./components/UnplannedStopsBar";
import { formatAiProgressStage, useAiTasks } from "./hooks/useAiTasks";
import { useGeoTracker } from "./hooks/useGeoTracker";
import { useThemeAndDirection } from "./hooks/useThemeAndDirection";
import {
  ActionToastItem,
  CalculateRouteResponse,
  HotelLinksResponse,
  LayerCategory,
  ParticipantName,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  TransportMode,
  TripSettings,
  UnconfirmedStop,
} from "./types";


/**
 * Главный компонент коллаборативного навигатора TripPilot.
 *
 * @returns JSX-дерево приложения с атрибутом `dir="ltr|rtl"`.
 */
export const App: React.FC = () => {
  const { theme, toggleTheme, locale, dir, setLocale, t } =
    useThemeAndDirection();

  const [trips, setTrips] = useState<TripSettings[]>([
    {
      id: 1,
      name: "Словакия 2026",
      slug: "slovakia-2026",
      base_currency: "EUR",
      start_date: "2026-10-24",
      end_date: "2026-10-31",
      fx_rates: { EUR: 1.0, USD: 1.08, ILS: 4.0 },
    },
  ]);
  const [activeTripSlug, setActiveTripSlug] = useState("slovakia-2026");
  const [activeUser, setActiveUser] = useState<ParticipantName>("Марина");

  const [places, setPlaces] = useState<Place[]>([]);
  const [placeLayers, setPlaceLayers] =
    useState<PlaceLayer[]>(DEFAULT_PLACE_LAYERS);
  const [activeDay, setActiveDay] = useState<number | null>(1);
  const [nearMeMode, setNearMeMode] = useState(false);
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
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [isStatsOpen, setIsStatsOpen] = useState(false);
  const [actionToasts, setActionToasts] = useState<ActionToastItem[]>([]);
  const [enrichProgress, setEnrichProgress] =
    useState<AiEnrichProgressState | null>(null);

  const dismissActionToast = useCallback((id: string) => {
    setActionToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushActionToast = useCallback(
    (message: string) => {
      const id = `act-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      setActionToasts((prev) => [
        ...prev,
        { id, message, createdAtMs: Date.now(), persistent: false },
      ]);
      window.setTimeout(() => {
        dismissActionToast(id);
      }, 4000);
    },
    [dismissActionToast]
  );


  const refreshTripData = useCallback(async () => {
    try {
      const [tripsData, placesData, expData, layersData, groupsData] =
        await Promise.all([
          fetchTrips(),
          fetchPlaces(activeTripSlug),
          fetchExpenses(activeTripSlug),
          fetchPlaceLayers(activeTripSlug).catch(() => DEFAULT_PLACE_LAYERS),
          fetchRouteGroups(activeTripSlug).catch(() => []),
        ]);
      if (tripsData.length > 0) setTrips(tripsData);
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

  const geo = useGeoTracker(activeTripSlug, activeUser, refreshTripData);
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

  useEffect(() => {
    refreshTripData();
  }, [refreshTripData]);

  useEffect(() => {
    if (activeDay === null) {
      setRouteResult(null);
      return;
    }
    calculateDayRoute(activeTripSlug, {
      day_number: activeDay,
      start_time: "09:00",
      preview_place_id: previewPlaceId,
    })
      .then(setRouteResult)
      .catch(() => setRouteResult(null));
  }, [activeTripSlug, activeDay, places, previewPlaceId]);

  const handleCreateTrip = async (name: string) => {
    const created = await createNewTrip({ name });
    setTrips((prev) => [...prev, created]);
    setActiveTripSlug(created.slug);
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
          ? `Шаг 2/3: ИИ проверяет типы мест, входные билеты и рейтинги (День ${day} из ${totalDays})...`
          : `ИИ проверяет типы мест, билеты (на 1 чел.) и рейтинги (День ${day} из ${totalDays})...`,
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
      window.setTimeout(() => setEnrichProgress(null), 1800);
    } catch {
      setEnrichProgress(null);
      pushActionToast("Ошибка при импорте KML");
    }
  };

  const handleEnrichPlacesAi = async () => {
    try {
      const updatedCount = await runBatchAiEnrichmentByDays(true, false);
      setEnrichProgress({
        isOpen: true,
        stepTitle: "Шаг 3/3: Построение маршрута...",
        stepDetail: "Сохранение проверенных цен (на 1 чел.) и рейтингов в базу поездки...",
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
      pushActionToast(`ИИ обновил данные ${updatedCount} точек маршрута`);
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

  const handleAddUnplannedPlace = async (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean,
    targetDay?: number,
    targetSortOrder?: number,
    layerCategory: LayerCategory = "attraction"
  ) => {
    const dayToUse = targetDay ?? activeDay ?? 1;
    const created = await createPlace(activeTripSlug, {
      name,
      lat,
      lng,
      day_number: dayToUse,
      sort_order: targetSortOrder,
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
    await deletePlace(activeTripSlug, place.id, activeUser);
    setPlaces((prev) => prev.filter((p) => p.id !== place.id));
    pushActionToast(`Точка «${place.name}» удалена из маршрута`);
  };

  const handleReorderPlaces = async (
    dayNumber: number,
    orderedIds: number[]
  ) => {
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
    pushActionToast(`Порядок точек в Дне ${dayNumber} обновлен`);
  };

  const handleTogglePlaceActive = async (
    place: Place,
    _requestedActive?: boolean
  ) => {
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
      pushActionToast(`Точка «${place.name}» отключена из маршрута`);
    } else {
      if (previewPlaceId === place.id) {
        setPreviewPlaceId(null);
      }
      const updated = await updatePlace(activeTripSlug, place.id, {
        is_active_in_route: true,
        updated_by: activeUser,
      });
      setPlaces((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p))
      );
      setFocusedPlaceId(updated.id);
      setSelectedLegStopId(null);
      pushActionToast(`Точка «${place.name}» включена в маршрут`);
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
   * Мульти-выбор точек маршрута (Ctrl/Cmd + клик, Shift + клик по диапазону или тап в режиме [☑️ Выбор]).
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
    const created = await createRouteGroup(activeTripSlug, {
      day_number: dayToUse,
      title,
      color,
      place_ids: placeIds,
    });
    setRouteGroups((prev) => [...prev, created]);
    setSelectedPlaceIds([]);
    setIsMultiSelectMode(false);
    setSelectedGroupId(created.id);
    pushActionToast(`Создана группа «${created.title}» (${placeIds.length} т.)`);
  };

  const handleAddPlacesToGroup = async (
    groupId: number,
    placeIdsToAdd: number[]
  ) => {
    const targetGrp = routeGroups.find((g) => g.id === groupId);
    if (!targetGrp) return;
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
    pushActionToast(`Точки добавлены в группу «${updated.title}»`);
  };

  const handleRemovePlaceFromGroup = async (
    groupId: number,
    placeId: number
  ) => {
    const updated = await updateRouteGroup(activeTripSlug, groupId, {
      remove_place_id: placeId,
    });
    setRouteGroups((prev) =>
      prev.map((g) => (g.id === updated.id ? updated : g))
    );
    pushActionToast(`Точка убрана из группы «${updated.title}»`);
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
      sort_order: targetSortOrder,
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

  return (
    <div
      dir={dir}
      className="min-h-screen h-screen flex flex-col bg-background text-foreground overflow-hidden"
    >
      <HeaderBar
        trips={trips}
        activeTripSlug={activeTripSlug}
        onSelectTrip={setActiveTripSlug}
        onCreateTrip={handleCreateTrip}
        onImportKml={handleImportKml}
        onEnrichPlacesAi={handleEnrichPlacesAi}
        activeUser={activeUser}
        onSelectUser={setActiveUser}
        onSaveParking={handleSaveParking}
        parkingPlace={geo.parkingPlace}
        totalSpentEur={totalSpentEur}
        onOpenChat={() => setIsChatOpen(true)}
        onOpenStats={() => setIsStatsOpen(true)}
        theme={theme}
        onToggleTheme={toggleTheme}
        locale={locale}
        onChangeLocale={setLocale}
        activeAiTaskLabel={activeAiTaskLabel}
        t={t}
      />

      {/* Тост автоматического Check-in при остановке >= 4 минут (Тип А — постоянный оверлей, CLS = 0) */}
      {geo.autoCheckInToast && (
        <div
          role="status"
          className="fixed top-14 inset-x-0 mx-auto max-w-2xl z-[1010] px-3 pointer-events-none"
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

      {/* Основная рабочая область: Split-View (Карта + Дневной чеклист) */}
      <main className="flex-1 flex flex-col lg:flex-row overflow-hidden">
        <MapView
          tripSlug={activeTripSlug}
          places={places}
          layers={placeLayers}
          onCreateCustomLayer={handleCreateCustomLayer}
          activeDay={activeDay}
          nearMeMode={nearMeMode}
          onSelectDay={(day, nearMe) => {
            setActiveDay(day);
            setNearMeMode(Boolean(nearMe));
            setFocusedPlaceId(null);
            setSelectedLegStopId(null);
            setSelectedGroupId(null);
            setSelectedPlaceIds([]);
            setIsMultiSelectMode(false);
          }}
          routeGeometry={routeResult?.geometry_coords || []}
          routeStops={routeResult?.stops || []}
          focusedPlaceId={focusedPlaceId}
          selectedLegStopId={selectedLegStopId}
          onFocusPlace={(pl) => {
            setFocusedPlaceId(pl.id);
            setSelectedLegStopId(null);
            setSelectedGroupId(null);
          }}
          onSelectLeg={(stopId) => {
            setSelectedLegStopId(stopId);
            if (stopId) {
              setFocusedPlaceId(stopId);
              setSelectedGroupId(null);
            }
          }}
          onClearSelection={() => {
            setFocusedPlaceId(null);
            setSelectedLegStopId(null);
            setSelectedGroupId(null);
          }}
          routeGroups={routeGroups}
          selectedPlaceIds={selectedPlaceIds}
          selectedGroupId={selectedGroupId}
          isMultiSelectMode={isMultiSelectMode}
          onSelectGroup={(gid) => {
            setSelectedGroupId(gid);
            if (gid !== null) {
              setSelectedLegStopId(null);
            }
          }}
          onSelectPlaceMulti={handleSelectPlaceMulti}
          onLongPressPlace={handleLongPressPlace}
          onInsertShapingWaypoint={handleInsertShapingWaypoint}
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
            onOpenPlaceModal={setSelectedPlace}
            focusedPlaceId={focusedPlaceId}
            selectedLegStopId={selectedLegStopId}
            onFocusPlace={(pl) => {
              setFocusedPlaceId(pl.id);
              setSelectedLegStopId(null);
              setSelectedGroupId(null);
            }}
            onSelectLeg={(stopId) => {
              setSelectedLegStopId(stopId);
              if (stopId) {
                setFocusedPlaceId(stopId);
                setSelectedGroupId(null);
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
            onClearMultiSelect={() => {
              setSelectedPlaceIds([]);
              setIsMultiSelectMode(false);
            }}
            onSelectGroup={(gid) => {
              setSelectedGroupId(gid);
              if (gid !== null) {
                setSelectedLegStopId(null);
              }
            }}
            onCreateRouteGroup={handleCreateRouteGroup}
            onAddPlacesToGroup={handleAddPlacesToGroup}
            onRemovePlaceFromGroup={handleRemovePlaceFromGroup}
            onToggleCollapseGroup={handleToggleCollapseGroup}
            onDeleteRouteGroup={handleDeleteRouteGroup}
            hotelLinks={hotelLinks}
            onLoadHotelLinks={handleLoadHotelLinks}
            t={t}
          />
        )}
      </main>

      <PlaceCardModal
        tripSlug={activeTripSlug}
        place={selectedPlace}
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
        onClose={() => setIsStatsOpen(false)}
        tripSlug={activeTripSlug}
      />

      <AiEnrichProgressModal
        progress={enrichProgress}
        onClose={() => setEnrichProgress(null)}
      />
    </div>
  );
};

export default App;
