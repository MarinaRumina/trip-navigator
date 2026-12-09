/**
 * Кастомный React-хук энергоэффективного GPS-трекинга (`Zero Battery Drain Rule`).
 * Использует `navigator.geolocation.watchPosition` с `enableHighAccuracy: false` и `maximumAge: 45000`,
 * отправляя пинги на сервер не чаще раза в 60 секунд или при смещении > 100 метров.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { fetchGpsState, sendGpsPing } from "../api";
import { ConsensusLocation, ParticipantName, Place, UnconfirmedStop } from "../types";
import { calculateDistanceMeters } from "../utils/navigationLinks";

export interface GeoTrackerHookResult {
  consensus: ConsensusLocation | null;
  unconfirmedStops: UnconfirmedStop[];
  parkingPlace: Place | null;
  autoCheckInToast: { placeId: number; placeName: string } | null;
  clearAutoCheckInToast: () => void;
  manualOverridePosition: (lat: number, lng: number) => Promise<void>;
  refreshGpsState: () => Promise<void>;
}

/**
 * Подключает энергоэффективный мониторинг геопозиции для активного участника поездки.
 *
 * @param tripSlug Идентификатор активной поездки.
 * @param activeUser Имя выбранного участника («Марина», «Дима», «Вика», «Светлана»).
 * @param onAutoEvent Колбэк при автоматическом чекине или чекауте точки.
 * @returns Состояние консенсусной геопозиции, список незапланированных остановок и методы управления.
 */
export function useGeoTracker(
  tripSlug: string,
  activeUser: ParticipantName,
  onAutoEvent?: () => void,
  enableLiveWatch: boolean = true
): GeoTrackerHookResult {
  const [consensus, setConsensus] = useState<ConsensusLocation | null>({
    user_name: "Марина",
    lat: 48.7799,
    lng: 18.5775,
    accuracy_meters: 15,
    is_manual_override: false,
  });
  const [unconfirmedStops, setUnconfirmedStops] = useState<UnconfirmedStop[]>([]);
  const [parkingPlace, setParkingPlace] = useState<Place | null>(null);
  const [autoCheckInToast, setAutoCheckInToast] = useState<{
    placeId: number;
    placeName: string;
  } | null>(null);

  const lastSentRef = useRef<{ time: number; lat: number; lng: number }>({
    time: 0,
    lat: 0,
    lng: 0,
  });

  const refreshGpsState = useCallback(async () => {
    if (!tripSlug) return;
    try {
      const state = await fetchGpsState(tripSlug);
      if (state.consensus) setConsensus(state.consensus);
      setUnconfirmedStops(state.unconfirmed_stops || []);
      setParkingPlace(state.parking || null);
    } catch {
      /* ignore network errors in offline mode */
    }
  }, [tripSlug]);

  useEffect(() => {
    refreshGpsState();
  }, [refreshGpsState]);

  useEffect(() => {
    if (
      !enableLiveWatch ||
      !tripSlug ||
      typeof navigator === "undefined" ||
      !navigator.geolocation
    ) {
      return;
    }

    const watchId = navigator.geolocation.watchPosition(
      async (pos) => {
        const now = Date.now();
        const { latitude, longitude, accuracy } = pos.coords;
        const elapsedMs = now - lastSentRef.current.time;
        const distMeters =
          lastSentRef.current.time === 0
            ? 9999
            : calculateDistanceMeters(
                lastSentRef.current.lat,
                lastSentRef.current.lng,
                latitude,
                longitude
              );

        // Троттлинг: отправка не чаще 1 раза в 60 сек ИЛИ при смещении > 100 метров
        if (elapsedMs < 60000 && distMeters < 100) {
          return;
        }

        lastSentRef.current = { time: now, lat: latitude, lng: longitude };
        try {
          const resp = await sendGpsPing(tripSlug, {
            user_name: activeUser,
            lat: latitude,
            lng: longitude,
            accuracy_meters: accuracy || 20,
            is_manual_override: false,
          });
          if (resp.consensus) {
            setConsensus(resp.consensus as ConsensusLocation);
          }
          if (resp.auto_checked_in_place_id && resp.auto_checked_in_place_name) {
            setAutoCheckInToast({
              placeId: Number(resp.auto_checked_in_place_id),
              placeName: String(resp.auto_checked_in_place_name),
            });
            onAutoEvent?.();
          }
          await refreshGpsState();
        } catch {
          /* ignore */
        }
      },
      () => {
        /* Geolocation permission denied or unavailable */
      },
      {
        enableHighAccuracy: false,
        maximumAge: 45000,
        timeout: 20000,
      }
    );

    return () => {
      navigator.geolocation.clearWatch(watchId);
    };
  }, [tripSlug, activeUser, refreshGpsState, onAutoEvent, enableLiveWatch]);

  const manualOverridePosition = useCallback(
    async (lat: number, lng: number) => {
      setConsensus({
        user_name: activeUser,
        lat,
        lng,
        accuracy_meters: 5,
        is_manual_override: true,
      });
      try {
        await sendGpsPing(tripSlug, {
          user_name: activeUser,
          lat,
          lng,
          accuracy_meters: 5,
          is_manual_override: true,
        });
        await refreshGpsState();
      } catch {
        /* ignore */
      }
    },
    [tripSlug, activeUser, refreshGpsState]
  );

  return {
    consensus,
    unconfirmedStops,
    parkingPlace,
    autoCheckInToast,
    clearAutoCheckInToast: () => setAutoCheckInToast(null),
    manualOverridePosition,
    refreshGpsState,
  };
}
