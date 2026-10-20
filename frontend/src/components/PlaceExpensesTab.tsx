/**
 * Подкомпонент вкладки «💶 Расходы» (`PlaceExpensesTab`) для `PlaceCardModal`.
 * Обеспечивает мультивалютный ввод расходов (`EUR`, `USD`, `ILS`) с выбором из
 * предзаполненных категорий или созданием собственной категории на лету.
 */
import React from "react";
import { CurrencyCode, ExpenseItem } from "../types";

export interface PlaceExpensesTabProps {
  categories: string[];
  placeExpenses: ExpenseItem[];
  expTitle: string;
  onChangeExpTitle: (v: string) => void;
  expAmount: string;
  onChangeExpAmount: (v: string) => void;
  expCurrency: CurrencyCode;
  onChangeExpCurrency: (c: CurrencyCode) => void;
  expCategory: string;
  onChangeExpCategory: (c: string) => void;
  customCategory: string;
  onChangeCustomCategory: (v: string) => void;
  onAddExpense: (e: React.FormEvent) => Promise<void>;
}

/**
 * Отображает форму добавления мультивалютного расхода и список трат по выбранному месту.
 *
 * @param props Свойства `PlaceExpensesTabProps`.
 * @returns JSX-элемент вкладки расходов.
 */
export const PlaceExpensesTab: React.FC<PlaceExpensesTabProps> = ({
  categories,
  placeExpenses,
  expTitle,
  onChangeExpTitle,
  expAmount,
  onChangeExpAmount,
  expCurrency,
  onChangeExpCurrency,
  expCategory,
  onChangeExpCategory,
  customCategory,
  onChangeCustomCategory,
  onAddExpense,
}) => {
  return (
    <div className="space-y-3 text-xs">
      <form
        onSubmit={onAddExpense}
        className="bg-surface border border-border rounded-xl p-3 space-y-2"
      >
        <div className="font-semibold text-foreground">
          Добавить расход по локации (конвертация в EUR):
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <input
            type="text"
            value={expTitle}
            onChange={(e) => onChangeExpTitle(e.target.value)}
            placeholder="Название (напр. Входные билеты)"
            className="bg-card text-foreground border border-border rounded-lg p-2"
          />
          <div className="flex gap-1">
            <input
              type="number"
              step="0.01"
              value={expAmount}
              onChange={(e) => onChangeExpAmount(e.target.value)}
              placeholder="Сумма"
              className="w-full bg-card text-foreground border border-border rounded-lg p-2"
            />
            <select
              value={expCurrency}
              onChange={(e) =>
                onChangeExpCurrency(e.target.value as CurrencyCode)
              }
              className="bg-card text-foreground border border-border rounded-lg px-2"
            >
              <option value="EUR">EUR</option>
              <option value="USD">USD</option>
              <option value="ILS">ILS</option>
            </select>
          </div>
          <select
            value={expCategory}
            onChange={(e) => onChangeExpCategory(e.target.value)}
            className="bg-card text-foreground border border-border rounded-lg p-2"
          >
            {categories.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center justify-between gap-2">
          <input
            type="text"
            value={customCategory}
            onChange={(e) => onChangeCustomCategory(e.target.value)}
            placeholder="Или введите новую категорию..."
            className="flex-1 bg-card text-foreground border border-border rounded-lg p-1.5"
          />
          <button
            type="submit"
            className="bg-accent text-primary-foreground px-4 py-1.5 rounded-lg font-semibold"
          >
            + Добавить расход
          </button>
        </div>
      </form>

      <div className="space-y-1.5">
        {placeExpenses.map((ex) => (
          <div
            key={ex.id}
            className="flex items-center justify-between bg-surface border border-border rounded-lg px-3 py-2"
          >
            <div>
              <span className="font-semibold text-foreground">{ex.title}</span>{" "}
              <span className="text-muted-foreground">
                ({ex.category} • {ex.created_by})
              </span>
            </div>
            <div className="font-bold text-primary">
              {ex.amount_original} {ex.currency_original} →{" "}
              {ex.amount_base.toFixed(2)} €
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
