/**
 * @module __tests__/city_timeline_and_tickets.test
 * Компонентные тесты этапов 5.3–5.6:
 * - Карточка перехода `RouteLegCard` (переключение вида транспорта, крутой подъем > 60 м, via-точки);
 * - Применение точечных решений `CityConflictActions` (`suggested_fixes`) в 1 клик;
 * - Передача единого `session_token` на всю сессию набора текста в `OptionsPoolTab` (`Places Autocomplete`);
 * - Офлайн-сохранение и чтение PDF/QR билета через `Cache Storage API` (`useOfflineTicketsCache` + `TicketVaultBlock`).
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CityConflictActions } from "../components/itinerary/CityConflictActions";
import { OptionsPoolTab } from "../components/itinerary/OptionsPoolTab";
import { RouteLegCard } from "../components/itinerary/RouteLegCard";
import { TicketVaultBlock } from "../components/place/TicketVaultBlock";
import {
  TICKET_OFFLINE_CACHE_NAME,
  isTicketCachedOffline,
  resolveTicketBlobOfflineFirst,
  saveTicketToOfflineCache,
} from "../hooks/useOfflineTicketsCache";
import { CityRouteLeg, CitySuggestedFix } from "../types/cityMode";

vi.mock("../services/ticketsAndImportsApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/ticketsAndImportsApi")
  >("../services/ticketsAndImportsApi");
  return {
    ...actual,
    fetchPlaceTickets: vi.fn().mockResolvedValue([]),
    createPlaceTicket: vi.fn().mockResolvedValue({
      id: 77,
      place_id: 5,
      status: "purchased",
      slot_date: "2026-04-29",
      slot_time: "10:30",
      cost_amount: 18,
      cost_currency: "EUR",
      expense_id: 9,
      booking_url: null,
      file_path: null,
      qr_payload: "QR-POMPEII-77",
      notes: null,
      created_at: "2026-04-28T10:00:00Z",
    }),
    uploadTicketAttachment: vi.fn().mockResolvedValue({
      id: 77,
      place_id: 5,
      status: "purchased",
      slot_date: "2026-04-29",
      slot_time: "10:30",
      cost_amount: 18,
      cost_currency: "EUR",
      expense_id: 9,
      booking_url: null,
      file_path: "tickets/ticket_77.pdf",
      qr_payload: "QR-POMPEII-77",
      notes: null,
      created_at: "2026-04-28T10:00:00Z",
    }),
  };
});

describe("RouteLegCard и разрешение конфликтов suggested_fixes", () => {
  it("переключает транспорт на сегменте и отображает предупреждение крутого подъема > 60 м", () => {
    const leg: CityRouteLeg = {
      id: 12,
      day_id: 1,
      from_stop_id: 1,
      to_stop_id: 2,
      transport_mode: "walk",
      duration_min: 28,
      distance_m: 1900,
      elevation_gain_m: 84,
      encoded_polyline: null,
      leg_warnings: [
        {
          code: "steep_climb",
          message: "Крутой подъем +84 м — проверьте фуникулер или такси",
          elevation_gain_m: 84,
        },
      ],
      via_points: [],
    };

    const onChangeMode = vi.fn().mockResolvedValue(undefined);
    const onOpenNav = vi.fn().mockResolvedValue(undefined);

    render(
      <RouteLegCard
        leg={leg}
        availableViaCandidates={[]}
        onChangeMode={onChangeMode}
        onUpdateViaPoints={vi.fn()}
        onOpenLiveNavigation={onOpenNav}
      />
    );

    expect(screen.getByTestId("leg-12-elevation")).toHaveTextContent("+84 м");
    expect(screen.getByTestId("leg-12-warning-steep_climb")).toHaveTextContent(
      "Крутой подъем +84 м"
    );

    fireEvent.click(screen.getByTestId("leg-12-mode-taxi"));
    expect(onChangeMode).toHaveBeenCalledWith(12, "taxi");
  });

  it("рендерит кросс-дневной конфликт и вызывает suggested_fix в 1 клик", () => {
    const fix: CitySuggestedFix = {
      fix_type: "switch_leg_mode",
      label: "Сменить переход на такси (-19 мин, прибытие 17:51)",
      leg_id: 12,
      from_mode: "walk",
      to_mode: "taxi",
      saved_min: 19,
    };
    const onApply = vi.fn().mockResolvedValue(undefined);

    render(
      <CityConflictActions
        stopId={55}
        warnings={[
          {
            code: "missed_last_entry",
            message: "Опоздание к последнему входу (18:00)",
          },
          {
            code: "already_visited_other_day",
            message: "Уже посещено в День 1 — требуется перестройка участка",
          },
        ]}
        suggestedFixes={[fix]}
        onApplySuggestedFix={onApply}
      />
    );

    expect(
      screen.getByTestId("stop-55-warning-already_visited_other_day")
    ).toHaveTextContent("Уже посещено в День 1");

    fireEvent.click(screen.getByTestId("stop-55-fix-switch_leg_mode-0"));
    expect(onApply).toHaveBeenCalledWith(fix);
  });
});

describe("Places Autocomplete с единым session_token", () => {
  it("отправляет строго один и тот же session_token при наборе символов и сбрасывает его только после выбора подсказки", async () => {
    const onSearch = vi.fn().mockResolvedValue([
      {
        google_place_id: "ChIJ_ Cappella_Sansevero",
        main_text: "Cappella Sansevero",
        secondary_text: "Via Francesco de Sanctis, Неаполь",
        full_text: "Cappella Sansevero, Неаполь",
        types: ["museum"],
      },
    ]);
    const onCreateFromSuggestion = vi.fn().mockResolvedValue(undefined);

    render(
      <OptionsPoolTab
        dayNumber={1}
        activeOptions={[]}
        allPlaces={[]}
        plannedPlaceIds={new Set()}
        isMapPinPlacementMode={false}
        onToggleMapPinPlacementMode={vi.fn()}
        onSearchAutocomplete={onSearch}
        onCreatePlaceFromSuggestion={onCreateFromSuggestion}
        onAddPlaceToDay={vi.fn()}
        onSelectOptionPlace={vi.fn()}
      />
    );

    const input = screen.getByTestId("city-autocomplete-input");
    fireEvent.change(input, { target: { value: "Ca" } });
    await waitFor(() => expect(onSearch).toHaveBeenCalledTimes(1));

    fireEvent.change(input, { target: { value: "Capp" } });
    await waitFor(() => expect(onSearch).toHaveBeenCalledTimes(2));

    fireEvent.change(input, { target: { value: "Cappella" } });
    await waitFor(() => expect(onSearch).toHaveBeenCalledTimes(3));

    const token1 = onSearch.mock.calls[0][1];
    const token2 = onSearch.mock.calls[1][1];
    const token3 = onSearch.mock.calls[2][1];
    expect(token1).toBeTruthy();
    expect(token1).toBe(token2);
    expect(token2).toBe(token3);

    // Выбираем подсказку -> сессия должна схлопнуться и токен сброситься
    const pickBtn = await screen.findByTestId(
      "pick-suggestion-day-ChIJ_ Cappella_Sansevero"
    );
    fireEvent.click(pickBtn);
    await waitFor(() => expect(onCreateFromSuggestion).toHaveBeenCalledTimes(1));

    // Новый поиск должен получить уже НОВЫЙ session_token
    fireEvent.change(input, { target: { value: "Pompeii" } });
    await waitFor(() => expect(onSearch).toHaveBeenCalledTimes(4));
    const tokenAfterReset = onSearch.mock.calls[3][1];
    expect(tokenAfterReset).toBeTruthy();
    expect(tokenAfterReset).not.toBe(token1);
  });
});

describe("Ticket Vault и офлайн Cache Storage API", () => {
  const memoryCacheStore = new Map<string, Response>();

  beforeEach(() => {
    memoryCacheStore.clear();
    const fakeCache = {
      put: vi.fn(async (url: string, resp: Response) => {
        memoryCacheStore.set(url, resp);
      }),
      match: vi.fn(async (url: string) => {
        const hit = memoryCacheStore.get(url);
        return hit ? hit.clone() : undefined;
      }),
    };
    Object.defineProperty(globalThis, "caches", {
      configurable: true,
      value: {
        open: vi.fn(async (name: string) => {
          expect(name).toBe(TICKET_OFFLINE_CACHE_NAME);
          return fakeCache;
        }),
      },
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("сохраняет загруженный файл билета в Cache Storage и открывает его в офлайне при отключенной сети", async () => {
    const pdfBlob = new File(["%PDF-1.4-mock-qr"], "pompeii.pdf", {
      type: "application/pdf",
    });

    render(<TicketVaultBlock tripSlug="naples-2026" placeId={5} />);

    fireEvent.click(screen.getByTestId("add-ticket-toggle-btn"));
    const fileInput = screen.getByTestId("ticket-file-input");
    fireEvent.change(fileInput, { target: { files: [pdfBlob] } });
    fireEvent.click(screen.getByTestId("save-ticket-btn"));

    // Проверяем, что билет появился со значком «Офлайн» и записан в Cache Storage
    await waitFor(() => {
      expect(screen.getByTestId("ticket-offline-badge-77")).toBeInTheDocument();
    });

    const expectedUrl = "/api/trips/naples-2026/tickets/77/file";
    expect(await isTicketCachedOffline(expectedUrl)).toBe(true);

    // Имитируем полный авиарежим (сетевой fetch падает), но билет читается из Cache Storage!
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockRejectedValue(new Error("Offline airplane mode"));

    const resolved = await resolveTicketBlobOfflineFirst(expectedUrl);
    expect(resolved.fromOfflineCache).toBe(true);
    expect(resolved.blob.type).toBe("application/pdf");
    expect(fetchSpy).not.toHaveBeenCalled();

    // Прямой вызов saveTicketToOfflineCache с Blob также работает автономно
    const extraSaved = await saveTicketToOfflineCache("/tickets/99/file", pdfBlob);
    expect(extraSaved).toBe(true);
  });
});
