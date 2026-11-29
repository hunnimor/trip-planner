"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("trip-form");
const result = byId("result");
const submit = byId("submit");
const dialog = byId("settings-dialog");
const modelSelect = byId("model-select");
const modeSelect = byId("mode-select");
const formatter = new Intl.NumberFormat("ru-RU");
let settings, currentPlan;
let selection = localStorage.getItem("trip-model");
let mode = localStorage.getItem("trip-mode") || "+agents";

const money = (n) => formatter.format(n) + " ¥";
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

async function init() {
  try {
    settings = await call("/api/v1/settings");
    const options = settings.cities.map((item) => new Option(item.name, item.id));
    for (const [id, preferred] of [["origin", "Beijing"], ["destination", "Shanghai"]]) {
      const select = byId(id);
      select.replaceChildren(new Option("Указать в запросе", ""), ...options.map((o) => o.cloneNode(true)));
      select.value = settings.cities.some((c) => c.id === preferred) ? preferred : "";
    }
    if (!settings.models.some((m) => m.id === selection && m.available)) selection = settings.default_model;
    for (const model of settings.models) {
      const opt = new Option(model.name + (model.available ? "" : " · требуется ключ"), model.id);
      opt.disabled = !model.available;
      modelSelect.add(opt);
    }
    byId("catalog-info").textContent = settings.catalog + " · " + formatter.format(settings.records) + " записей · цены и расписания из снимка данных";
    for (const example of document.querySelectorAll(".example")) {
      example.hidden = !settings.cities.some((c) => c.id === example.dataset.origin) || !settings.cities.some((c) => c.id === example.dataset.destination);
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
  [form.elements.origin.value, form.elements.destination.value] = [form.elements.destination.value, form.elements.origin.value];
});

byId("new-trip").addEventListener("click", () => {
  result.hidden = true;
  document.querySelector(".hero").scrollIntoView({ behavior: "smooth" });
});

document.querySelectorAll(".example").forEach((example) => {
  example.addEventListener("click", () => {
    byId("text-only").checked = false;
    applyTextMode();
    for (const field of ["origin", "destination", "prompt", "budget"]) form.elements[field].value = example.dataset[field];
    form.elements.prompt.focus();
    byId("planner").scrollIntoView({ behavior: "smooth", block: "center" });
  });
});

function applyTextMode() {
  const active = byId("text-only").checked;
  form.querySelector(".field-row").hidden = active;
  for (const key of ["origin", "destination", "days", "guests", "budget"]) form.elements[key].disabled = active;
}
byId("text-only").addEventListener("change", applyTextMode);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = Object.fromEntries(new FormData(form));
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
      item.append(node("strong", city(trip.trip.origin) + " → " + city(trip.trip.destination)), node("span", money(trip.plans[0].total)));
      list.append(item);
    }
    show(node("h2", "Мои поездки"), list);
  } catch (error) {
    message("Не удалось открыть поездки", error.message, true);
  }
});

function visitRow(when, title, detail = "") {
  const row = node("div", "", "line-item");
  const description = node("div");
  description.append(node("strong", title));
  if (detail) description.append(node("small", detail));
  row.append(node("time", when), description);
  return row;
}

function detailsBlock(label, content) {
  const view = node("details", "", "log-box");
  view.append(node("summary", label), content);
  return view;
}

function render(data, index = 0, scroll = true) {
  currentPlan = data;
  const plan = data.plans[index];
  const title = node("h2", city(data.trip.origin) + " → " + city(data.trip.destination));
  const meta = node("p", [data.trip.days + " дня", data.trip.guests + " чел.", data.trip.start_date, data.source].filter(Boolean).join(" · "), "muted");
  const tabs = node("div", "", "tabs");
  data.plans.forEach((item, i) => {
    const tab = button("Вариант " + (i + 1) + " · " + money(item.total), () => render(data, i, false));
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
  for (const day of plan.days) {
    const card = node("article", "", "timeline");
    card.append(node("h3", "День " + day.number));
    for (const visit of day.visits) card.append(visitRow(time(visit.starts) + "–" + time(visit.ends), visit.place.name, visit.place.description));
    if (!day.visits.length) card.append(node("small", "День оставлен без запланированных посещений."));
    primary.append(card);
  }
  const lodging = node("article", "", "option-card");
  lodging.append(node("h3", "Отель"), node("strong", plan.hotel.name), node("small", plan.rooms + " ном. · " + money(plan.hotel.price) + " за ночь · " + plan.hotel.description));
  const cost = node("article", "", "cost-card");
  cost.append(node("h3", "Смета на всех"));
  for (const [label, value] of [["Дорога", plan.transport_cost], ["Отель", plan.hotel_cost], ["Посещения", plan.visits_cost], ["Всего", plan.total]]) {
    const row = node("div", "", "cost-line");
    row.append(node("span", label), node("span", money(value)));
    cost.append(row);
  }
  cost.append(node("p", "Оценка по снимку каталога. Проверьте тарифы и доступность перед покупкой.", "muted"));
  aside.append(lodging, cost);
  const log = node("ul");
  for (const entry of data.reasoning_log) log.append(node("li", entry.agent + " — " + entry.summary));
  aside.append(detailsBlock("Как проверяли маршрут", log));
  if (data.assessment) aside.append(node("p", data.assessment, "muted"));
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
  if (scroll) show(title, meta, tabs, grid);
  else {
    result.replaceChildren(title, meta, tabs, grid);
    tabs.children[index]?.focus({ preventScroll: true });
  }
}

init();
