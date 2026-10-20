# 💶 Финансовые расчеты и мультивалютная конвертация

В проекте **TripPilot** реализована прозрачная и защищенная от ошибок финансовая модель учета семейных расходов в поездке с поддержкой трех валют: **Евро (`EUR`)**, **Доллар США (`USD`)** и **Новый израильский шекель (`ILS`)**.

Реализация находится в модуле [`backend/app/routers/expenses.py`](../backend/app/routers/expenses.py) и покрыта модульными и интеграционными тестами в [`backend/tests/test_api_routers.py`](../backend/tests/test_api_routers.py#L29-L41).

---

## 1. Базовая валюта vs Валюта оплаты

- **Базовая валюта поездки (`base_currency`):** Хранится в [`TripSettings.base_currency`](../backend/app/models.py#L46) и по умолчанию равна **`EUR`** (€), так как основная страна маршрута («Словакия 2026») входит в еврозону.
- **Валюта операции (`currency_original`):** При добавлении любого расхода участник может выбрать фактическую валюту списания/оплаты: `EUR`, `USD` или `ILS`.
- **Курсы валют (`fx_rates_json`):** Хранятся в [`TripSettings.fx_rates_json`](../backend/app/models.py#L49-L53) и инициализируются значениями из [`DEFAULT_FX_RATES`](../backend/app/config.py#L21-L25):
  ```json
  {
    "EUR": 1.0,
    "USD": 1.08,
    "ILS": 4.00
  }
  ```
  Каждое число $R_{\text{curr}}$ обозначает, сколько единиц исходной валюты содержится в `1.00 EUR` (например, $1\text{ EUR} = 4.00\text{ ILS}$, $1\text{ EUR} = 1.08\text{ USD}$).

---

## 2. Математическая формула конвертации

Функция [`convert_to_base_currency`](../backend/app/routers/expenses.py#L22-L66) принимает исходную сумму $A_{\text{orig}}$, валюту операции $C_{\text{orig}}$, словарь курсов и базовую валюту $C_{\text{base}}$:

1. **Прямое совпадение валют ($C_{\text{orig}} = C_{\text{base}}$):**
   $$\text{exchange\_rate\_used} = 1.0, \quad A_{\text{base}} = \operatorname{round}(A_{\text{orig}},\, 2)$$

2. **Конвертация из иностранной валюты ($C_{\text{orig}} \neq C_{\text{base}}$):**
   $$A_{\text{base}} = \operatorname{round}\!\left(\frac{A_{\text{orig}}}{R_{C_{\text{orig}}}},\, 2\right), \quad \text{exchange\_rate\_used} = \operatorname{round}\!\left(R_{C_{\text{orig}}},\, 4\right)$$

   *Примеры расчета:*
   - Оплата обеда в колыбе картой в шекелях на сумму `200.00 ILS` при курсе `4.0`:
     $$A_{\text{base}} = \operatorname{round}\!\left(\frac{200.00}{4.0},\, 2\right) = 50.00\text{ EUR}$$
   - Оплата бронирования в долларах на сумму `108.00 USD` при курсе `1.08`:
     $$A_{\text{base}} = \operatorname{round}\!\left(\frac{108.00}{1.08},\, 2\right) = 100.00\text{ EUR}$$

---

## 3. Обработка краевых случаев (`Edge Cases`)

В [`convert_to_base_currency`](../backend/app/routers/expenses.py#L22-L66) и эндпоинте [`create_expense`](../backend/app/routers/expenses.py#L121-L185) заложены строгие проверки надежности:

1. **Защита от нулевых, отрицательных и `null` сумм:**
   - На уровне Pydantic-схемы [`ExpenseCreateRequest`](../backend/app/schemas.py#L186-L195) задано ограничение `Field(..., gt=0)`.
   - Внутри `convert_to_base_currency` при `amount_original is None or amount_original <= 0` немедленно выбрасывается исключение `ValueError("Сумма расхода должна быть строго больше нуля")`.
2. **Защита от деления на ноль (`ZeroDivisionError`) и поврежденного JSON курсов:**
   - Если в `fx_rates` для выбранной валюты передан `0`, отрицательное число или `None`, функция автоматически откатывается к эталонному курсу из `DEFAULT_FX_RATES` (а если валюта неизвестна — к безопасному делителю `1.0`).
3. **Исключение «валютной иллюзии» при агрегации:**
   - В [`list_expenses_and_summary`](../backend/app/routers/expenses.py#L84-L118) и в итоговом отчете [`export_trip_statistics`](../backend/app/routers/trips.py#L194-L263) общий бюджет (`total_base_eur`) и суммы по категориям (`by_category_eur`) складываются **только** из сконвертированных значений `amount_base` (в `EUR`).
   - Исходные суммы группируются отдельно по коду валюты в словаре `by_original_currency` (`{"EUR": ..., "ILS": ..., "USD": ...}`).
