# 🎨 Темы оформления (Light/Dark) и поддержка RTL (Иврит)

Интерфейс **TripPilot** спроектирован по принципу **Semantic Tokens + Logical Direction First**, что обеспечивает мгновенное переключение между светлой и темной темой без мигания при загрузке (FOUC), а также полное зеркалирование макета при переключении языка между русским (`dir="ltr"`) и ивритом (`dir="rtl"`).

---

## 1. Архитектура Светлой и Темной темы (`Light` / `Dark`)

Реализация находится в [`frontend/index.html`](../frontend/index.html), [`frontend/src/index.css`](../frontend/src/index.css), [`frontend/tailwind.config.js`](../frontend/tailwind.config.js) и хуке [`useThemeAndDirection.ts`](../frontend/src/hooks/useThemeAndDirection.ts).

### 1.1. Защита от FOUC (Flash of Unstyled Content)
В [`frontend/index.html`](../frontend/index.html#L6-L12) сразу после `<meta name="color-scheme" content="light dark" />` расположен синхронный инлайн-скрипт, который применяет сохраненное переопределение схемы до первого рендера страницы:
```html
<meta name="color-scheme" content="light dark" />
<script>
  try {
    document.querySelector('meta[name="color-scheme"]').content =
      localStorage.getItem("color-scheme") ?? "light dark";
  } catch (e) {}
</script>
```

### 1.2. Каскад CSS-переменных, `prefers-color-scheme` и `light-dark()`
В [`frontend/src/index.css`](../frontend/src/index.css#L11-L108) реализована трехуровневая система:
1. На `:root` задано базовое свойство `color-scheme: light dark;` и пары переменных (`--bg-card-light` / `--bg-card-dark` и т.д.).
2. Обязательный медиа-запрос `@media (prefers-color-scheme: dark)` обеспечивает поддержку браузеров, не поддерживающих функцию `light-dark()`.
3. Селектор `:root:has(> head > meta[name="color-scheme"][content="dark"])` (и аналогичный для `"light"`) связывает атрибут `<meta>` с CSS-свойством `color-scheme`, благодаря чему функция `@supports (color: light-dark(white, black))` и нативные контролы браузера (скроллбары, `input[type="datetime-local"]`, `select`) автоматически следуют выбранной теме.

### 1.3. Семантические классы Tailwind CSS
В [`frontend/tailwind.config.js`](../frontend/tailwind.config.js#L6-L24) все цвета привязаны к семантическим переменным:
- `bg-background` (`--bg-background`) — основной холст приложения.
- `bg-card` (`--bg-card`) — карточки точек, модальные окна, верхняя панель `HeaderBar`.
- `bg-surface` (`--bg-surface`) — вложенные панели, плашки фильтров и таблиц.
- `bg-muted` (`--bg-muted`) — второстепенные кнопки и бейджи.
- `text-foreground` (`--text-foreground`) — основной контрастный текст.
- `text-primary` (`--text-primary`) — акцентный текст и интерактивные ссылки.
- `text-primary-foreground` (`--primary-foreground: #ffffff`) — контрастный белый текст на синих акцентных кнопках, активных вкладках дней (`День 1`..`День 8`) и кнопке `ИИ-Штурман` в обеих темах.
- `text-muted-foreground` (`--text-muted`) — подписи, координаты и вторичные метки.
- `border-border` (`--border-border`) — все разделители и рамки.
- `bg-accent` (`--color-accent`) — главные кнопки призыва к действию (CTA).

---

## 2. Полноценная поддержка RTL (Иврит) и LTR (Русский)

Локализация и направление текста управляются словарем [`frontend/src/i18n/translations.ts`](../frontend/src/i18n/translations.ts) и хуком [`useThemeAndDirection`](../frontend/src/hooks/useThemeAndDirection.ts#L73-L82).

### 2.1. Переключение `dir="ltr"` и `dir="rtl"`
При выборе языка (`RU` $\leftrightarrow$ `עב`) в [`HeaderBar.tsx`](../frontend/src/components/HeaderBar.tsx#L194-L203):
- На элемент `<html>` и корневой контейнер в [`App.tsx`](../frontend/src/App.tsx#L211-L214) устанавливается `dir="ltr"` (для `ru`) или `dir="rtl"` (для `he`).
- Все флекс-контейнеры (`flex`), таблицы и сетки (`grid`) автоматически меняют направление главной оси.

### 2.2. Таблица обязательных логических свойств
Во всех компонентах в [`frontend/src/components/`](../frontend/src/components/) физические классы полностью заменены на логические:

| Запрещено (Физические) | Обязательно (Логические) | Назначение |
| :--- | :--- | :--- |
| `ml-*`, `mr-*` | `ms-*`, `me-*` | Внешние отступы по началу и концу строки (`margin-inline-start/end`) |
| `pl-*`, `pr-*` | `ps-*`, `pe-*` | Внутренние отступы (`padding-inline-start/end`) |
| `left-*`, `right-*` | `start-*`, `end-*` | Позиционирование шторки чата `GeminiChatDrawer` (`end-0`) и поповеров |
| `border-l`, `border-r` | `border-s`, `border-e` | Боковые границы боковой панели `DayTimelineSheet` (`lg:border-s`) |
| `text-left`, `text-right` | `text-start`, `text-end` | Выравнивание текста в карточках и таблицах отчета |
