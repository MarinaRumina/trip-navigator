/**
 * Хук обратного отсчета оплаченной парковки / паркомата (`useParkingTimer`).
 * Отслеживает время окончания оплаченной парковки (`parkingPlace.departed_at`),
 * формирует текст живого счетчика для `HeaderBar` («Парковка: осталось 42 мин»)
 * и за 15 минут до истечения (а также в момент истечения) отправляет постоянное
 * уведомление (`Persistent Toast`) с кнопкой «Пешком к машине».
 */
import { useEffect, useRef, useState } from "react";
import { Place } from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";

export interface ParkingTimerToastOptions {
  persistent?: boolean;
  actionLabel?: string;
  actionUrl?: string;
}

export interface ParkingTimerState {
  remainingMinutes: number | null;
  countdownLabel: string | null;
  isWarning15m: boolean;
  isExpired: boolean;
}

/**
 * Вычисляет оставшееся количество минут оплаченной парковки и текст бейджа для `HeaderBar`.
 *
 * @param paidUntilIso ISO-строка времени окончания оплаченной парковки (`departed_at`).
 * @param nowMs Текущая отметка времени в миллисекундах.
 * @returns Вычисленное состояние таймера `ParkingTimerState`.
 */
export function computeParkingTimerState(
  paidUntilIso?: string | null,
  nowMs: number = Date.now()
): ParkingTimerState {
  if (!paidUntilIso) {
    return {
      remainingMinutes: null,
      countdownLabel: null,
      isWarning15m: false,
      isExpired: false,
    };
  }

  const targetMs = Date.parse(paidUntilIso);
  if (Number.isNaN(targetMs)) {
    return {
      remainingMinutes: null,
      countdownLabel: null,
      isWarning15m: false,
      isExpired: false,
    };
  }

  const diffMin = Math.ceil((targetMs - nowMs) / 60000);
  if (diffMin <= 0) {
    return {
      remainingMinutes: 0,
      countdownLabel: "Парковка: время истекло!",
      isWarning15m: true,
      isExpired: true,
    };
  }

  return {
    remainingMinutes: diffMin,
    countdownLabel: `Парковка: осталось ${diffMin} мин`,
    isWarning15m: diffMin <= 15,
    isExpired: false,
  };
}

/**
 * Хук мониторинга таймера паркомата с генерацией Persistent Toast за 15 минут до окончания.
 *
 * @param parkingPlace Текущая сохраненная точка парковки.
 * @param onNotify Callback для показа постоянного Toast-уведомления.
 * @returns Состояние таймера парковки `ParkingTimerState`.
 */
export function useParkingTimer(
  parkingPlace: Place | null,
  onNotify?: (message: string, opts: ParkingTimerToastOptions) => void
): ParkingTimerState {
  const paidUntilIso = parkingPlace?.departed_at || null;
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const warned15Ref = useRef<string | null>(null);
  const warnedExpiredRef = useRef<string | null>(null);

  useEffect(() => {
    setNowMs(Date.now());
    if (!paidUntilIso) return;
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 15000);
    return () => window.clearInterval(timer);
  }, [paidUntilIso]);

  const state = computeParkingTimerState(paidUntilIso, nowMs);

  useEffect(() => {
    if (!parkingPlace || !paidUntilIso || !onNotify) return;
    const walkUrl = buildNavigationLinks(
      parkingPlace.lat,
      parkingPlace.lng
    ).googleWalking;

    if (
      state.remainingMinutes !== null &&
      state.remainingMinutes > 0 &&
      state.remainingMinutes <= 15 &&
      warned15Ref.current !== paidUntilIso
    ) {
      warned15Ref.current = paidUntilIso;
      onNotify(
        "Внимание: оплаченное время парковки заканчивается через 15 минут!",
        {
          persistent: true,
          actionLabel: "Пешком к машине",
          actionUrl: walkUrl,
        }
      );
    } else if (
      state.isExpired &&
      warnedExpiredRef.current !== paidUntilIso
    ) {
      warnedExpiredRef.current = paidUntilIso;
      onNotify("Внимание: оплаченное время парковки истекло!", {
        persistent: true,
        actionLabel: "Пешком к машине",
        actionUrl: walkUrl,
      });
    }
  }, [
    parkingPlace,
    paidUntilIso,
    state.remainingMinutes,
    state.isExpired,
    onNotify,
  ]);

  return state;
}
