"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("trip-form");
const result = byId("result");
const submit = byId("submit");
const dialog = byId("settings-dialog");
const modelSelect = byId("model-select");
const modeSelect = byId("mode-select");
const regionSelect = byId("region");
const currencySymbols = { CNY: "¥", RUB: "₽" };
let settings, currentPlan;
let selection = localStorage.getItem("trip-model");
let mode = localStorage.getItem("trip-mode") || "+agents";

const money = (value, currency = "CNY") => new Intl.NumberFormat("ru-RU", {
  style: "currency", currency, currencyDisplay: "narrowSymbol", maximumFractionDigits: 0,
}).format(value);
const time = (value) => value?.slice(0, 5) ?? "—";
const city = (id) => settings?.cities.find((item) => item.id === id)?.name ?? id;

function node(tag, text = "", className = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  if (className) el.className = className;
  return el;
}

function button(text, action, klass = "pill") {
  const el = node("button", text, klass);
  el.type = "button";
  el.addEventListener("click", action);
  return el;
}

async function call(path, payload, method = "POST") {
  const options = payload === undefined ? {} : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) };
  const response = await fetch(path, options);
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте параметры поездки.");
  return data;
}

function show(...children) {
  result.hidden = false;
  result.replaceChildren(...children);
  result.scrollIntoView({ behavior: "smooth", block: "start" });
}

function message(title, detail, error = false) {
  const panel = node("div", "", error ? "message error" : "message");
  panel.append(node("h2", title), node("p", detail));
  show(panel);
}

function setCityOptions(select, choices, preferred) {
  select.replaceChildren(new Option("Указать в запросе", ""), ...choices.map((item) => new Option(item.name, item.id)));
  select.value = choices.some((item) => item.id === preferred) ? preferred : "";
}

function selectDestinations(preferred) {
  const origin = form.elements.origin.value;
  const destinations = settings.routes.filter((route) => route.origin === origin).map((route) => route.destination);
  const cities = settings.cities.filter((item) => item.region === regionSelect.value && (!origin || destinations.includes(item.id)));
  setCityOptions(form.elements.destination, cities, preferred);
}

function selectRegion(regionId, preferredOrigin, preferredDestination) {
  regionSelect.value = regionId;
  const region = settings.regions.find((item) => item.id === regionId);
  const origins = settings.cities.filter((item) => item.region === regionId && settings.routes.some((route) => route.origin === item.id));
  const [sampleOrigin, sampleDestination] = region.sample_route;
  const defaultRoute = settings.routes.find((route) => route.origin === sampleOrigin && route.destination === sampleDestination)
    ?? settings.routes.find((route) => origins.some((item) => item.id === route.origin));
  setCityOptions(form.elements.origin, origins, preferredOrigin ?? defaultRoute?.origin);
  selectDestinations(preferredDestination ?? defaultRoute?.destination);
  form.elements.budget.value = region.sample_budget;
  byId("budget-label").textContent = "Бюджет поездки, " + currencySymbols[region.currency];
  byId("catalog-info").textContent = region.illustrative
    ? region.source + " · примерные цены и расписания"
    : region.source + " · цены и расписания из снимка данных";
  for (const example of document.querySelectorAll(".example")) {
    const source = settings.cities.find((item) => item.id === example.dataset.origin);
    const routeExists = settings.routes.some((route) => route.origin === example.dataset.origin && route.destination === example.dataset.destination);
    example.hidden = source?.region !== regionId || !routeExists;
  }
}

async function init() {
  try {
    settings = await call("/api/v1/settings");
    regionSelect.replaceChildren(...settings.regions.map((region) => new Option(region.name, region.id)));
    selectRegion(settings.regions[0].id);
    if (!settings.models.some((m) => m.id === selection && m.available)) selection = settings.default_model;
    for (const model of settings.models) {
      const opt = new Option(model.name + (model.available ? "" : " · требуется ключ"), model.id);
      opt.disabled = !model.available;
      modelSelect.add(opt);
    }
  } catch (error) {
    byId("catalog-info").textContent = error.message;
  }
}

function updateModelNote() {
  const available = settings?.models.some((m) => m.provider === "deepseek" && m.available);
  byId("model-note").textContent = available
    ? "Настройка применяется ко всем шагам работы агента в этом браузере."
    : "Для подключения DeepSeek понадобится серверный ключ. Сейчас доступен локальный расчёт.";
}

byId("open-settings").addEventListener("click", () => {
  modelSelect.value = selection;
  modeSelect.value = mode;
  updateModelNote();
  dialog.showModal();
});
byId("close-settings").addEventListener("click", () => dialog.close());
byId("settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  selection = modelSelect.value;
  mode = modeSelect.value;
  localStorage.setItem("trip-model", selection);
  localStorage.setItem("trip-mode", mode);
  dialog.close();
});

byId("swap").addEventListener("click", () => {
  if (!settings) return;
  const { origin, destination } = form.elements;
  const previous = origin.value;
  origin.value = destination.value;
  selectDestinations(previous);
});
regionSelect.addEventListener("change", () => selectRegion(regionSelect.value));
form.elements.origin.addEventListener("change", () => selectDestinations(form.elements.destination.value));

byId("new-trip").addEventListener("click", () => {
  result.hidden = true;
  document.querySelector(".hero").scrollIntoView({ behavior: "smooth" });
});

document.querySelectorAll(".example").forEach((example) => {
  example.addEventListener("click", () => {
    if (!settings) return;
    byId("text-only").checked = false;
    applyTextMode();
    const region = settings.cities.find((item) => item.id === example.dataset.origin).region;
    selectRegion(region, example.dataset.origin, example.dataset.destination);
    for (const field of ["prompt", "budget"]) form.elements[field].value = example.dataset[field];
    form.elements.prompt.focus();
    byId("planner").scrollIntoView({ behavior: "smooth", block: "center" });
  });
});

function applyTextMode() {
  const active = byId("text-only").checked;
  form.querySelector(".field-row").hidden = active;
  regionSelect.closest("label").hidden = active;
  for (const key of ["origin", "destination", "days", "guests", "budget"]) form.elements[key].disabled = active;
}
byId("text-only").addEventListener("change", applyTextMode);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(form));
  if (!byId("text-only").checked) fields.currency = settings?.regions.find((region) => region.id === regionSelect.value)?.currency;
  for (const key of ["days", "guests", "budget"]) fields[key] = fields[key] ? Number(fields[key]) : null;
  submit.disabled = true;
  submit.textContent = "Подбираем варианты…";
  result.setAttribute("aria-busy", "true");
  message("Собираем маршрут", "Сверяем транспорт, отели и программу поездки.");
  try {
    const data = await call("/api/v1/trips", { ...fields, model: selection, mode });
    if (data.status === "clarify") {
      message("Уточним детали", data.questions.map((item) => item.question).join(" "));
      (byId("text-only").checked ? form.elements.prompt : form.elements[data.questions[0]?.field])?.focus();
    } else if (data.status === "unsatisfied") {
      message("Нужны другие условия", data.message);
    } else {
      render(data);
    }
  } catch (error) {
    message("Не удалось собрать маршрут", error.message, true);
  } finally {
    submit.disabled = false;
    submit.replaceChildren(document.createTextNode("Собрать поездку "), node("span", "↗"));
    result.removeAttribute("aria-busy");
  }
});

byId("history").addEventListener("click", async () => {
  try {
    const trips = await call("/api/v1/trips");
    if (!trips.length) {
      message("Мои поездки", "Здесь появятся маршруты, которые вы собрали в этом браузере.");
      return;
    }
    const list = node("div", "", "history-list");
    for (const trip of trips) {
      const item = button("", () => render(trip), "history-item");
      item.append(node("strong", city(trip.trip.origin) + " → " + city(trip.trip.destination)), node("span", money(trip.plans[0].total, trip.trip.currency)));
      list.append(item);
    }
    show(node("h2", "Мои поездки"), list);
  } catch (error) {
    message("Не удалось открыть поездки", error.message, true);
  }
});

function visitRow(when, title, detail = "", note = "", source = "") {
  const row = node("div", "", "line-item");
  const description = node("div");
  description.append(node("strong", title));
  if (detail) description.append(node("small", detail));
  if (note) description.append(node("p", note, "stop-note"));
  if (source.startsWith("https://en.wikivoyage.org/wiki/")) {
    const link = node("a", "Wikivoyage ↗", "guide-link");
    link.href = source;
    link.target = "_blank";
    link.rel = "noopener";
    description.append(link);
  }
  row.append(node("time", when), description);
  return row;
}

function detailsBlock(label, content) {
  const view = node("details", "", "log-box");
  view.append(node("summary", label), content);
  return view;
}

const categories = {
  "natural scenery": "Природное место", park: "Парк", "historical site": "Историческое место",
  "museum/memorial hall": "Музей", "cultural landscape": "Культурный ландшафт",
  "art museum": "Художественный музей", "family room": "Семейный номер",
};

function variantTitle(plan, index) {
  if (!plan.benefits) return "Вариант " + (index + 1);
  if (!index) return "Рекомендованный";
  if (plan.benefits.length === 2) return "Дешевле и быстрее по городу";
  if (plan.benefits.includes("lower_cost")) return "Экономнее";
  return plan.benefits.includes("less_city_travel") ? "Быстрее по городу" : "Другой отель";
}

function planOverview(data, index, price) {
  const plan = data.plans[index];
  const explanation = plan.explanation;
  const overview = node("section", "", "plan-overview");
  overview.append(node("h3", "Почему этот вариант"));
  const summary = [];
  if (explanation) {
    summary.push("Запланировано посещений: " + explanation.visit_count);
    summary.push("между городами в обе стороны — " + explanation.intercity_minutes + " мин. в пути");
    if (Number.isFinite(explanation.city_transfer_minutes)) {
      summary.push("переезды по городу — около " + explanation.city_transfer_minutes + " мин.");
    }
    if (explanation.max_distance_from_hotel_km !== null) {
      summary.push("самая дальняя остановка — " + explanation.max_distance_from_hotel_km.toLocaleString("ru-RU") + " км от отеля по прямой");
    }
  }
  if (summary.length) overview.append(node("p", summary.join(" · ")));
  const recommended = data.plans[0];
  const difference = plan.total - recommended.total;
  const cityDifference = explanation?.city_transfer_minutes - recommended.explanation?.city_transfer_minutes;
  const railAirDifference = explanation?.intercity_minutes - recommended.explanation?.intercity_minutes;
  const remaining = data.trip.budget - plan.total;
  if (index && plan.benefits) {
    const changes = [];
    if (difference) changes.push((difference < 0 ? "На " + price(-difference) + " дешевле" : "На " + price(difference) + " дороже") + " рекомендованного");
    if (cityDifference) changes.push("примерно на " + Math.abs(cityDifference) + " мин. " + (cityDifference < 0 ? "меньше" : "больше") + " в городских переездах");
    if (railAirDifference) changes.push("на " + Math.abs(railAirDifference) + " мин. " + (railAirDifference < 0 ? "меньше" : "больше") + " между городами");
    if (changes.length) overview.append(node("p", changes.join(" · ")));
  }
  if (Number.isFinite(remaining) && remaining >= 0) {
    overview.append(node("p", "Остаток бюджета по смете — " + price(remaining)));
  }
  if (index === 0 && data.assessment) overview.append(node("p", data.assessment, "assessment"));
  return overview;
}

function render(data, index = 0, scroll = true) {
  currentPlan = data;
  const plan = data.plans[index];
  const price = (value) => money(value, data.trip.currency);
  const title = node("h2", city(data.trip.origin) + " → " + city(data.trip.destination));
  const meta = node("p", [data.trip.days + " дня", data.trip.guests + " чел.", data.trip.start_date, data.source].filter(Boolean).join(" · "), "muted");
  const overview = planOverview(data, index, price);
  const tabs = node("div", "", "tabs");
  data.plans.forEach((item, i) => {
    const tab = button(variantTitle(item, i) + " · " + price(item.total), () => render(data, i, false));
    tab.setAttribute("aria-selected", String(i === index));
    tabs.append(tab);
  });
  const grid = node("div", "", "plan-grid");
  const primary = node("div", "", "trip-main");
  const aside = node("div", "", "trip-aside");
  const transport = node("article", "", "option-card");
  transport.append(node("h3", "Дорога"),
    visitRow(time(plan.outbound.departure) + "–" + time(plan.outbound.arrival), "Туда · " + plan.outbound.name, plan.outbound.description),
    visitRow(time(plan.inbound.departure) + "–" + time(plan.inbound.arrival), "Обратно · " + plan.inbound.name, plan.inbound.description));
  primary.append(transport);
  for (const [dayIndex, day] of plan.days.entries()) {
    const card = node("article", "", "timeline");
    card.append(node("h3", "День " + day.number));
    const logistics = plan.explanation?.days[dayIndex];
    if (logistics?.transfer_minutes) {
      card.append(node("p", "На перемещения от отеля и обратно заложено около " + logistics.transfer_minutes + " мин.", "day-note"));
    }
    for (const [stop, visit] of day.visits.entries()) {
      const transfer = logistics?.transfers[stop];
      const { name, description, guide_note = "", guide_source = "" } = visit.place;
      const category = categories[description.toLowerCase()] ?? description;
      const transferText = transfer ? (stop === 0 ? "От отеля" : "От предыдущего места")
        + (transfer.distance_km === null ? " · заложено " : " · около ") + transfer.minutes + " мин." : "";
      const admission = visit.place.price > 0 ? price(visit.place.price) + " за человека по каталогу" : "Вход по каталогу бесплатный";
      card.append(visitRow(time(visit.starts) + "–" + time(visit.ends), name,
        [category, transferText, admission].filter(Boolean).join(" · "), guide_note, guide_source));
    }
    if (!day.visits.length) card.append(node("small", "День оставлен без запланированных посещений."));
    primary.append(card);
  }
  const lodging = node("article", "", "option-card");
  lodging.append(node("h3", "Отель"), node("strong", plan.hotel.name),
    node("small", [plan.rooms + " ном. × " + (data.trip.days - 1) + " ночи", price(plan.hotel.price) + " за номер в ночь", categories[plan.hotel.description.toLowerCase()] ?? plan.hotel.description].filter(Boolean).join(" · ")));
  const cost = node("article", "", "cost-card");
  cost.append(node("h3", "Смета на всех"));
  for (const [label, value] of [["Дорога", plan.transport_cost], ["Отель", plan.hotel_cost], ["Посещения", plan.visits_cost], ["Всего", plan.total]]) {
    const row = node("div", "", "cost-line");
    row.append(node("span", label), node("span", price(value)));
    cost.append(row);
  }
  cost.append(node("p", data.illustrative
    ? "Учебный сценарий. Смета рассчитана по примерным ценам и расписанию."
    : "Оценка по снимку каталога. Проверьте тарифы и доступность перед покупкой.", "muted"));
  cost.append(node("p", "Питание и городской транспорт оплачиваются отдельно.", "muted"));
  aside.append(lodging, cost);
  const log = node("ul");
  for (const entry of data.reasoning_log) log.append(node("li", entry.agent + " — " + entry.summary));
  aside.append(detailsBlock("Как проверяли маршрут", log));
  const feedback = node("div", "", "review-row");
  if (data.status === "review") aside.append(node("p", "Маршрут ждёт вашей проверки.", "muted"));
  for (const [label, status] of [["Подтвердить план", "confirmed"], ["Отклонить план", "rejected"]]) {
    feedback.append(button(label, async (event) => {
      const control = event.currentTarget;
      control.disabled = true;
      try {
        await call("/api/v1/trips/" + currentPlan.id + "/feedback", { status, notes: "" }, "PUT");
        feedback.replaceChildren(node("span", status === "confirmed" ? "Маршрут подтверждён" : "Маршрут отклонён", "muted"));
      } catch (error) {
        control.disabled = false;
        feedback.append(node("span", error.message, "muted"));
      }
    }));
  }
  aside.append(feedback);
  grid.append(primary, aside);
  tabs.hidden = data.plans.length === 1;
  if (scroll) show(title, meta, tabs, overview, grid);
  else {
    result.replaceChildren(title, meta, tabs, overview, grid);
    tabs.children[index]?.focus({ preventScroll: true });
  }
}

init();
