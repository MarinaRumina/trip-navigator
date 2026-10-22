/**
 * Утилита гастрономического разговорника («Что заказать здесь — Шпаргалка по меню»)
 * для карточек еды (`snack`, `meal`, `food`) во вкладке `PlaceGuideTab`.
 */

/** Позиция шпаргалки местного меню с названием на словацком языке, переводом и ценой на 1 человека. */
export interface LocalDishItem {
  localName: string;
  russianDescription: string;
  pricePerPerson: string;
}

/**
 * Определяет, относится ли точка маршрута к категории еды, кафе, сыроварен или колыб.
 *
 * @param layerCategory Код слоя точки (`snack`, `meal`, `food` и т.д.).
 * @param placeName Название локации.
 * @returns `true`, если для точки нужно отображать гастро-шпаргалку.
 */
export function isGastroPlace(
  layerCategory?: string | null,
  placeName?: string | null
): boolean {
  const cat = (layerCategory || "").toLowerCase();
  if (cat === "snack" || cat === "meal" || cat === "food") {
    return true;
  }
  const nLow = (placeName || "").toLowerCase();
  return /колыб|koliba|салаш|salaš|salas|ресторан|reštaurácia|кафе|kaviareň|сыроварн|пекарн|кондитер/.test(
    nLow
  );
}

const markdownDishLineRe =
  /^[-*•]\s*\*\*([^*]+)\*\*\s*(?:[—–-]\s*)?(.+?)(?:\((~?\d[^)]*€[^)]*)\))?$/;

/**
 * Извлекает список блюд из Markdown-секции «Что заказать здесь» или возвращает
 * проверенную подборку специалитетов для колыбы / сыроварни / кафе.
 *
 * @param placeName Название гастрономической точки.
 * @param layerCategory Слой точки (`snack` или `meal`).
 * @param markdownText Текущий текст `.md` гида.
 * @returns Массив из 3–5 главных блюд с оригинальным названием, переводом и ценой.
 */
export function getGastroCheatSheetItems(
  placeName: string,
  layerCategory?: string | null,
  markdownText?: string | null
): LocalDishItem[] {
  const md = markdownText || "";
  const sectionMatch = md.split(/##\s*Что заказать здесь[^\n]*/i)[1];
  if (sectionMatch) {
    const nextSectionFree = sectionMatch.split(/\n##\s+/)[0] || "";
    const parsed: LocalDishItem[] = [];
    for (const rawLine of nextSectionFree.split("\n")) {
      const line = rawLine.trim();
      const m = markdownDishLineRe.exec(line);
      if (m) {
        const localName = m[1].trim();
        let desc = m[2].trim().replace(/[.;,]+$/, "");
        let price = m[3] ? m[3].trim() : "";
        if (!price) {
          const inlinePrice = /(~?\d+(?:[.,]\d+)?(?:\s*[–-]\s*\d+(?:[.,]\d+)?)?\s*€(?:\s*\/\s*чел\.?)?)/i.exec(
            desc
          );
          if (inlinePrice) {
            price = inlinePrice[1];
            desc = desc.replace(inlinePrice[0], "").replace(/\(\s*\)/g, "").trim();
          }
        }
        parsed.push({
          localName,
          russianDescription: desc.replace(/[—–-]\s*$/, "").trim(),
          pricePerPerson: price || "~6–11 € / чел.",
        });
      }
    }
    if (parsed.length >= 2) {
      return parsed.slice(0, 5);
    }
  }

  const nLow = (placeName || "").toLowerCase();
  const cat = (layerCategory || "").toLowerCase();

  // Специалитеты для сыроварен и салашей (например, Salaš Krajinka)
  if (/krajinka|салаш|salaš|salas|сыроварн/.test(nLow)) {
    return [
      {
        localName: "Bryndzové halušky so slaninou",
        russianDescription:
          "Традиционные картофельные галушки со свежей овечьей брынзой и хрустящими шкварками",
        pricePerPerson: "8.50–10 € / чел.",
      },
      {
        localName: "Domáca kapustnica s hríbmi",
        russianDescription:
          "Густой суп из квашеной капусты с копчеными колбасками и белыми грибами",
        pricePerPerson: "5.00–6.50 € / чел.",
      },
      {
        localName: "Čerstvý ovčí syr & Údené korbáčiky",
        russianDescription:
          "Свежий фермерский овечий сыр и плетеные копченые сырные косички с собой",
        pricePerPerson: "4.00–6.50 €",
      },
      {
        localName: "Teplé oškvarkové pagáče & Žinčica",
        russianDescription:
          "Горячие слоеные булочки со шкварками из дровяной печи и традиционная овечья сыворотка",
        pricePerPerson: "2.50–4.00 € / чел.",
      },
    ];
  }

  // Специалитеты для кафе, кондитерских и перекусов (`snack`)
  if (cat === "snack" || /кафе|kaviareň|cafe|пекарн|кондитер/.test(nLow)) {
    return [
      {
        localName: "Bratislavské rožky (makové / orechové)",
        russianDescription:
          "Традиционные подковки из песочно-дрожжевого теста с густой маковой или ореховой начинкой",
        pricePerPerson: "2.50–3.80 € / шт.",
      },
      {
        localName: "Domáca štrúdľa s tvarohom a višňami",
        russianDescription:
          "Домашний тянутый штрудель с нежным творогом и вишней к эспрессо или капучино",
        pricePerPerson: "3.50–5.00 € / чел.",
      },
      {
        localName: "Horúca čokoláda & Tatranský bylinkový čaj",
        russianDescription:
          "Густой горячий шоколад и согревающий травяной сбор из высокогорных трав Татр",
        pricePerPerson: "3.20–4.50 € / чел.",
      },
      {
        localName: "Zemiakové lokše (sladké alebo s pečienkou)",
        russianDescription:
          "Тонкие печеные картофельные лепешки со сливовым повидлом и маком или с паштетом",
        pricePerPerson: "4.50–6.50 € / чел.",
      },
    ];
  }

  // Классическая словацкая колыба / ресторан (`meal`)
  return [
    {
      localName: "Bryndzové halušky",
      russianDescription:
        "Главное национальное блюдо Словакии: картофельные галушки с нежной овечьей брынзой и беконом",
      pricePerPerson: "9.00–12.00 € / чел.",
    },
    {
      localName: "Bryndzové pirohy so smotanou",
      russianDescription:
        "Домашние вареники с овечьей брынзой, сметаной, зеленым луком и шкварками",
      pricePerPerson: "8.50–11.50 € / чел.",
    },
    {
      localName: "Cesnaková polievka v bochníku (Cesnačka)",
      russianDescription:
        "Ароматный чесночный суп с расплавленным сыром, подаваемый в свежей хлебной буханке",
      pricePerPerson: "5.50–7.00 € / чел.",
    },
    {
      localName: "Grilovaný oštiepok s brusnicovou omáčkou",
      russianDescription:
        "Подкопченный овечий сыр на гриле с теплым брусничным соусом",
      pricePerPerson: "7.50–10.00 € / чел.",
    },
  ];
}
