/**
 * Тесты Этапа 7 во фронтенде:
 * 1. Человекочитаемый разбор ошибок `extractApiErrorMessage` (никакого сырого JSON `{"detail":"..."}` в тостах);
 * 2. Контекстные названия кнопок импорта («Загрузить список» vs «Обновить список», «Загрузить брони» vs «Обновить брони»)
 *    и блокировка кнопки импорта броней до подключения Google OAuth;
 * 3. Диалог `HTTP 409 Conflict` в `CreateTripWizardModal` при дубликате названия поездки;
 * 4. Редактирование параметров и удаление поездки с подтверждением в `TripSettingsEditModal`.
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CreateTripWizardModal } from "../components/hub/CreateTripWizardModal";
import { TripSettingsEditModal } from "../components/hub/TripSettingsEditModal";
import { TripImportsAndMembersModal } from "../components/itinerary/TripImportsAndMembersModal";
import { TripSettings } from "../types";
import { ApiHttpError, extractApiErrorMessage } from "../utils/apiError";

const mockCreateNewTrip = vi.fn();
const mockUpdateExistingTrip = vi.fn();
const mockDeleteExistingTrip = vi.fn();
const mockFetchTripMembersList = vi.fn();

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    createNewTrip: (...args: unknown[]) => mockCreateNewTrip(...args),
    updateExistingTrip: (...args: unknown[]) => mockUpdateExistingTrip(...args),
    deleteExistingTrip: (...args: unknown[]) => mockDeleteExistingTrip(...args),
  };
});

vi.mock("../services/cityModeApi", async () => {
  const actual = await vi.importActual<typeof import("../services/cityModeApi")>(
    "../services/cityModeApi"
  );
  return {
    ...actual,
    fetchCityPresets: vi.fn().mockResolvedValue([]),
  };
});

vi.mock("../services/ticketsAndImportsApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/ticketsAndImportsApi")
  >("../services/ticketsAndImportsApi");
  return {
    ...actual,
    fetchTripMembersList: (...args: unknown[]) =>
      mockFetchTripMembersList(...args),
  };
});

const SAMPLE_TRIP: TripSettings = {
  id: 1,
  name: "Тель-Авив 2027",
  slug: "tl-abyb-2027",
  trip_mode: "city",
  map_provider: "google",
  base_city_name: "Тель-Авив",
  base_lat: 32.0853,
  base_lng: 34.7818,
  timezone: "Asia/Jerusalem",
  base_currency: "ILS",
  start_date: "2027-05-10",
  end_date: "2027-05-14",
  fx_rates: { EUR: 1, USD: 1.08, ILS: 4 },
  google_saved_list_url: null,
  last_list_sync_at: null,
  last_booking_sync_at: null,
};

describe("Человекочитаемые ошибки API и контекстный UX Этапа 7", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchTripMembersList.mockResolvedValue([]);
  });

  it("извлекает чистый текст detail из JSON-ответов FastAPI и массивов Pydantic без сырого JSON", () => {
    expect(
      extractApiErrorMessage(
        '{"detail":"Не удалось извлечь места по ссылке. Проверьте доступ."}',
        422
      )
    ).toBe("Не удалось извлечь места по ссылке. Проверьте доступ.");

    expect(
      extractApiErrorMessage(
        JSON.stringify({
          detail: [
            { loc: ["body", "start_date"], msg: "Некорректный формат даты" },
          ],
        }),
        422
      )
    ).toBe("start_date: Некорректный формат даты");

    expect(
      extractApiErrorMessage(
        JSON.stringify({
          detail: {
            code: "duplicate_trip_name",
            message: "Поездка уже существует",
          },
        }),
        409
      )
    ).toBe("Поездка уже существует");
  });

  it("показывает «Загрузить список» / «Загрузить брони» до первой синхронизации и «Обновить...» после нее", async () => {
    const { rerender } = render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug={SAMPLE_TRIP.slug}
        trip={SAMPLE_TRIP}
        userAccount={{
          id: 1,
          google_sub: "sub-1",
          email: "traveler@gmail.com",
          name: "Traveler",
          preferred_lang: "ru",
          preferred_theme: "light",
          has_google_sync_token: false,
        }}
        bookings={[]}
        bookingConflicts={[]}
        mapProvider="google"
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn()}
        onDataSynced={vi.fn()}
        onNotify={vi.fn()}
      />
    );

    expect(
      screen.getByTestId("sync-google-list-submit-btn")
    ).toHaveTextContent("Загрузить список");

    const bookingsBtn = screen.getByTestId("sync-google-bookings-btn");
    expect(bookingsBtn).toHaveTextContent("Загрузить брони");
    // До подключения Google OAuth кнопка загрузки броней заблокирована
    expect(bookingsBtn).toBeDisabled();

    // После подключения OAuth и первой синхронизации подписи меняются на «Обновить список» и «Обновить брони»
    rerender(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug={SAMPLE_TRIP.slug}
        trip={{
          ...SAMPLE_TRIP,
          last_list_sync_at: "2027-05-01T10:00:00Z",
          last_booking_sync_at: "2027-05-01T10:05:00Z",
        }}
        userAccount={{
          id: 1,
          google_sub: "sub-1",
          email: "traveler@gmail.com",
          name: "Traveler",
          preferred_lang: "ru",
          preferred_theme: "light",
          has_google_sync_token: true,
        }}
        bookings={[]}
        bookingConflicts={[]}
        mapProvider="google"
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn()}
        onDataSynced={vi.fn()}
        onNotify={vi.fn()}
      />
    );

    expect(
      screen.getByTestId("google-oauth-connection-badge")
    ).toHaveTextContent("Подключено: traveler@gmail.com");
    expect(
      screen.getByTestId("sync-google-list-submit-btn")
    ).toHaveTextContent("Обновить список");
    const enabledBookingsBtn = screen.getByTestId("sync-google-bookings-btn");
    expect(enabledBookingsBtn).toHaveTextContent("Обновить брони");
    expect(enabledBookingsBtn).not.toBeDisabled();
  });

  it("при HTTP 409 Conflict в Визарде показывает диалог дубликата и отправляет confirm_duplicate=true по подтверждению", async () => {
    mockCreateNewTrip
      .mockRejectedValueOnce(
        new ApiHttpError(
          "Поездка с названием «Тель-Авив 2027» уже существует (даты 2027-05-10 — 2027-05-14).",
          409,
          { existing_trip: SAMPLE_TRIP }
        )
      )
      .mockResolvedValueOnce({
        ...SAMPLE_TRIP,
        slug: "tl-abyb-2027-2",
      });

    render(
      <CreateTripWizardModal
        isOpen={true}
        activeUserName="Traveler"
        onClose={vi.fn()}
        onOpenExistingTrip={vi.fn()}
        onTripCreatedAndReady={vi.fn()}
        onNotify={vi.fn()}
      />
    );

    fireEvent.change(screen.getByTestId("wizard-trip-name-input"), {
      target: { value: "Тель-Авив 2027" },
    });
    fireEvent.click(screen.getByTestId("wizard-submit-step1-btn"));

    const dialog = await screen.findByTestId("wizard-duplicate-conflict-dialog");
    expect(dialog).toHaveTextContent("уже существует");
    expect(screen.getByTestId("wizard-open-existing-trip-btn")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("wizard-confirm-duplicate-btn"));

    await waitFor(() => {
      expect(mockCreateNewTrip).toHaveBeenCalledTimes(2);
    });
    expect(mockCreateNewTrip.mock.calls[1][0]).toMatchObject({
      name: "Тель-Авив 2027",
      confirm_duplicate: true,
    });
  });

  it("редактирует параметры и удаляет поездку с подтверждением в TripSettingsEditModal", async () => {
    mockUpdateExistingTrip.mockResolvedValue({
      ...SAMPLE_TRIP,
      name: "Тель-Авив Осень 2027",
    });
    mockDeleteExistingTrip.mockResolvedValue({
      status: "deleted",
      slug: SAMPLE_TRIP.slug,
    });

    const onUpdated = vi.fn().mockResolvedValue(undefined);
    const onDeleted = vi.fn().mockResolvedValue(undefined);

    render(
      <TripSettingsEditModal
        isOpen={true}
        trip={SAMPLE_TRIP}
        onClose={vi.fn()}
        onTripUpdated={onUpdated}
        onTripDeleted={onDeleted}
        onNotify={vi.fn()}
      />
    );

    fireEvent.change(screen.getByTestId("edit-trip-name-input"), {
      target: { value: "Тель-Авив Осень 2027" },
    });
    fireEvent.click(screen.getByTestId("save-trip-settings-btn"));

    await waitFor(() => {
      expect(mockUpdateExistingTrip).toHaveBeenCalledWith(
        SAMPLE_TRIP.slug,
        expect.objectContaining({ name: "Тель-Авив Осень 2027" })
      );
      expect(onUpdated).toHaveBeenCalled();
    });

    fireEvent.click(screen.getByTestId("open-delete-trip-confirm-btn"));
    expect(screen.getByTestId("confirm-delete-trip-box")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-delete-trip-btn"));

    await waitFor(() => {
      expect(mockDeleteExistingTrip).toHaveBeenCalledWith(SAMPLE_TRIP.slug);
      expect(onDeleted).toHaveBeenCalledWith(SAMPLE_TRIP.slug);
    });
  });
});
