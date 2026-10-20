/**
 * Корневой компонент приложения `App` («TripPilot — Словакия 2026»).
 * Объединяет управление поездками, интерактивную карту `MapView`, симулятор
 * дневного маршрута `DayTimelineSheet`, карточку места `PlaceCardModal`,
 * баннер незапланированных остановок `UnplannedStopsBar`, ИИ-штурмана `GeminiChatDrawer`
 * и генератор отчетов `StatsExportModal` с полной поддержкой тем (Light/Dark) и RTL (иврит).
 */
import React, { useCallback, useEffect, useState } from "react";
import {
  calculateDayRoute,
  createNewTrip,
  createPlace,
  discardUnconfirmedStop,
  fetchEveningHotelLinks,
  fetchExpenses,
  fetchPlaces,
  fetchTrips,
  importKmlFile,
  promoteUnconfirmedStop,
  saveParkingLocation,
  updatePlace,
} from "./api";
import { AiToastBanner } from "./components/AiToastBanner";
import { DayTimelineSheet } from "./components/DayTimelineSheet";
import { GeminiChatDrawer } from "./components/GeminiChatDrawer";
import { HeaderBar } from "./components/HeaderBar";
import { MapView } from "./components/MapView";
import { PlaceCardModal } from "./components/PlaceCardModal";
import { StatsExportModal } from "./components/StatsExportModal";
import { UnplannedStopsBar } from "./components/UnplannedStopsBar";
import { formatAiProgressStage, useAiTasks } from "./hooks/useAiTasks";
import { useGeoTracker } from "./hooks/useGeoTracker";
import { useThemeAndDirection } from "./hooks/useThemeAndDirection";
import {
  CalculateRouteResponse,
  HotelLinksResponse,
  ParticipantName,
  Place,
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
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [isStatsOpen, setIsStatsOpen] = useState(false);

  const refreshTripData = useCallback(async () => {
    try {
      const [tripsData, placesData, expData] = await Promise.all([
        fetchTrips(),
        fetchPlaces(activeTripSlug),
        fetchExpenses(activeTripSlug),
      ]);
      if (tripsData.length > 0) setTrips(tripsData);
      setPlaces(placesData);
      setTotalSpentEur(expData.total_base_eur || 0);
    } catch {
      /* offline or initial test render */
    }
  }, [activeTripSlug]);

  const geo = useGeoTracker(activeTripSlug, activeUser, refreshTripData);
  const aiTasks = useAiTasks();

  const firstActiveTask = aiTasks.activeTasks[0];
  const activeAiTaskLabel = firstActiveTask
    ? `⏳ ИИ готовит ответ: «${firstActiveTask.title}» (${aiTasks.getElapsedSec(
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

  const handleImportKml = async (file: File) => {
    await importKmlFile(activeTripSlug, file, activeUser);
    await refreshTripData();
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
    navigateImmediately: boolean
  ) => {
    const created = await createPlace(activeTripSlug, {
      name,
      lat,
      lng,
      day_number: activeDay || 1,
      layer_category: "main",
      is_active_in_route: true,
      is_unplanned: true,
      created_by: activeUser,
      generate_ai_guide: !navigateImmediately,
    });
    setPlaces((prev) => [...prev, created]);
  };

  const handleTogglePlaceActive = async (place: Place, active: boolean) => {
    const updated = await updatePlace(activeTripSlug, place.id, {
      is_active_in_route: active,
      updated_by: activeUser,
    });
    setPlaces((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
  };

  const handleSwitchAlternative = async (
    place: Place,
    siblingPlaces: Place[]
  ) => {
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
    await promoteUnconfirmedStop(activeTripSlug, stop.id, {
      name: stop.suggested_name || "Живописная остановка",
      day_number: activeDay || 1,
      user_name: activeUser,
    });
    await geo.refreshGpsState();
    await refreshTripData();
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

      {/* Тост автоматического Check-in при остановке >= 4 минут */}
      {geo.autoCheckInToast && (
        <div
          role="status"
          className="bg-surface border-b border-border px-3 py-1.5 flex items-center justify-between text-xs"
        >
          <span className="font-semibold text-green-500">
            ✅ Авто-чекин: «{geo.autoCheckInToast.placeName}» отмечено как посещенное
          </span>
          <div className="flex items-center gap-2">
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
              className="text-muted-foreground"
            >
              ✕
            </button>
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
          places={places}
          activeDay={activeDay}
          nearMeMode={nearMeMode}
          onSelectDay={(day, nearMe) => {
            setActiveDay(day);
            setNearMeMode(Boolean(nearMe));
            setFocusedPlaceId(null);
            setSelectedLegStopId(null);
          }}
          routeGeometry={routeResult?.geometry_coords || []}
          routeStops={routeResult?.stops || []}
          focusedPlaceId={focusedPlaceId}
          selectedLegStopId={selectedLegStopId}
          onFocusPlace={(pl) => {
            setFocusedPlaceId(pl.id);
            setSelectedLegStopId(null);
          }}
          onSelectLeg={(stopId) => {
            setSelectedLegStopId(stopId);
            if (stopId) setFocusedPlaceId(stopId);
          }}
          consensus={geo.consensus}
          onManualFixGps={geo.manualOverridePosition}
          onAddUnplannedPlace={handleAddUnplannedPlace}
          onOpenPlaceModal={setSelectedPlace}
          onTryInRoute={(pid) => setPreviewPlaceId(pid)}
          t={t}
        />

        {activeDay !== null && !nearMeMode && (
          <DayTimelineSheet
            activeDay={activeDay}
            places={places}
            routeResult={routeResult}
            previewPlaceId={previewPlaceId}
            onSetPreviewPlaceId={setPreviewPlaceId}
            onTogglePlaceActive={handleTogglePlaceActive}
            onSwitchAlternative={handleSwitchAlternative}
            onChangeDuration={handleChangePlaceDuration}
            onForceKeepPlace={handleForceKeepPlace}
            onSkipPlace={handleSkipPlace}
            onPostponePlace={handlePostponePlace}
            onRestoreSkippedPlace={handleRestoreSkippedPlace}
            onOpenPlaceModal={setSelectedPlace}
            focusedPlaceId={focusedPlaceId}
            selectedLegStopId={selectedLegStopId}
            onFocusPlace={(pl) => {
              setFocusedPlaceId(pl.id);
              setSelectedLegStopId(null);
            }}
            onSelectLeg={(stopId) => {
              setSelectedLegStopId(stopId);
              if (stopId) setFocusedPlaceId(stopId);
            }}
            hotelLinks={hotelLinks}
            onLoadHotelLinks={handleLoadHotelLinks}
            t={t}
          />
        )}
      </main>

      <PlaceCardModal
        tripSlug={activeTripSlug}
        place={selectedPlace}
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
        onDismissToast={aiTasks.dismissToast}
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
    </div>
  );
};

export default App;
