const byId = (id) => document.getElementById(id);
const form = byId("city-form");
const result = byId("city-result");
const submit = byId("city-submit");
const settings = byId("city-settings");
const chat = byId("city-chat");
const chatMessages = byId("city-chat-messages");
const chatForm = byId("city-chat-form");
const planner = byId("city-planner");
const tripNav = byId("workspace-trip");
let model = "";
let mode = "+agents";
let map;
let activePlan;
let activeDay = 0;
let chatState;
let viewRequest = 0;

function node(tag, text = "", klass = "") {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = klass;
  return item;
}

function button(text, handler, klass = "pill") {
  const item = node("button", text, klass);
  item.type = "button";
  item.addEventListener("click", handler);
  return item;
}

async function api(path, payload, method = payload === undefined ? "GET" : "POST") {
  const response = await fetch("/api/v1/city/" + path, {
    method, ...(payload === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  });
  if (response.status === 204) return;
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте параметры маршрута.");
  return data;
}

function show(view, ...children) {
  if (map) {
    map.remove();
    map = undefined;
  }
  document.body.dataset.view = view;
  planner.hidden = view !== "edit";
  chat.hidden = view !== "route";
  tripNav.hidden = view !== "route";
  byId("city-history").setAttribute("aria-current", view === "history" ? "page" : "false");
  byId("city-new-trip").setAttribute("aria-current", view === "edit" ? "page" : "false");
  result.replaceChildren(...children);
  result.hidden = !children.length;
}

const money = (value) => value.toLocaleString("ru-RU") + " ¥";
const time = (value) => [Math.floor(value / 60), value % 60].map((part) => String(part).padStart(2, "0")).join(":");
const minutes = (value) => value < 60 ? value + " мин." : Math.floor(value / 60) + " ч " + value % 60 + " мин.";
const placeName = (visit) => visit.copy?.name || visit.place.name;

function mapDay(day, target, caption) {
  if (map) map.remove();
  if (!window.L || !day.visits.length) {
    target.replaceChildren(node("p", day.visits.length ? "Карта недоступна. Расписание и места показаны рядом." : "На этот день нет остановок.", "city-map-caption"));
    caption.textContent = "";
    return;
  }
  map = L.map(target, { scrollWheelZoom: false });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  if (day.geometry.length > 1) L.polyline(day.geometry, {
    color: getComputedStyle(target).getPropertyValue("--accent").trim(),
    weight: 5, opacity: 0.84, dashArray: day.geometry_source === "osrm" ? null : "6 9",
  }).addTo(map);
  const bounds = [];
  for (const [index, visit] of day.visits.entries()) {
    const point = [visit.place.lat, visit.place.lon];
    bounds.push(point);
    const icon = L.divIcon({ html: String(index + 1), className: "city-pin", iconSize: [25, 25], iconAnchor: [12, 12] });
    L.marker(point, { icon, title: placeName(visit) }).bindPopup(node("strong", placeName(visit))).addTo(map);
  }
  const framing = { padding: [32, 32], maxZoom: 16, animate: false };
  map.fitBounds(bounds, framing);
  map.on("resize", ({ target }) => target.fitBounds(bounds, framing));
  caption.textContent = day.geometry_source === "osrm" ? "Пеший маршрут по сети улиц · OSRM"
    : "Пунктир соединяет точки по прямой.";
}

function render(plan, selectedDay = 0, scroll = true) {
  activePlan = plan;
  activeDay = selectedDay;
  const title = node("h2", plan.city_name + " на " + plan.request.days + " дня");
  const heading = node("header", "", "route-heading");
  heading.append(title);
  const summary = node("dl", "", "city-summary");
  for (const [label, value] of [["Бюджет", money(plan.request.budget)], ["Смета", money(plan.total)]]) {
    const metric = node("div");
    metric.append(node("dt", label), node("dd", value));
    summary.append(metric);
  }
  heading.append(summary, node("p", "Пешком · с " + time(plan.start_after) + " · до " + minutes(plan.max_walk) + " в день", "route-description"));
  const tabs = node("div", "", "tabs");
  const sidebarDays = node("div", "", "workspace-days");
  for (const [index, day] of plan.days.entries()) {
    const tab = button("День " + day.number, () => {
      render(plan, index, false);
      result.querySelectorAll(".tabs button")[index].focus({ preventScroll: true });
    });
    tab.setAttribute("aria-pressed", String(index === selectedDay));
    tabs.append(tab);
    const link = button("День " + day.number, () => {
      render(plan, index, false);
      tripNav.querySelectorAll("button")[index].focus({ preventScroll: true });
      result.scrollIntoView({ block: "start" });
    }, "nav-link");
    link.setAttribute("aria-current", index === selectedDay ? "true" : "false");
    sidebarDays.append(link);
  }
  tripNav.replaceChildren(node("strong", title.textContent, "workspace-trip-title"), sidebarDays);
  const chatLink = node("a", "К чату ↓", "chat-open");
  chatLink.href = "#city-chat";
  const mapLink = node("a", "К карте ↓", "map-open");
  mapLink.href = "#city-route-map";
  const jumps = node("div", "", "route-jumps");
  jumps.append(mapLink, chatLink);
  tabs.append(jumps);
  const status = node("p", "", "muted route-status");
  status.setAttribute("role", "status");
  if (plan.revision) {
    const { before, after, cost_delta: cost, walk_delta: walk } = plan.revision;
    const changes = [];
    if (cost) changes.push((cost > 0 ? "+" : "−") + money(Math.abs(cost)));
    if (walk) changes.push((walk > 0 ? "+" : "−") + minutes(Math.abs(walk)) + " пешком");
    status.textContent = before + " → " + after + (changes.length ? " · " + changes.join(" · ") : " · та же смета и время ходьбы");
  }
  const day = plan.days[selectedDay];
  const timeline = node("article", "", "timeline");
  timeline.append(tabs, node("h3", "План на день " + day.number), node("p", money(day.cost) + " за день · " + minutes(day.walk_minutes) + " пешком" +
    ((day.routing || plan.routing) !== "osrm" ? " по оценке" : ""), "muted timeline-summary"));
  const stops = node("ol", "", "city-stops");
  for (const [index, visit] of day.visits.entries()) {
    const card = node("li", "", "city-visit");
    const marker = node("span", String(index + 1), "stop-marker");
    marker.setAttribute("aria-hidden", "true");
    const timing = node("div", "", "stop-timing");
    const start = node("time", time(visit.starts), "stop-start");
    const end = node("time", time(visit.ends), "stop-end");
    start.dateTime = time(visit.starts);
    end.dateTime = time(visit.ends);
    timing.append(start, node("span", "до "), end);
    const details = node("details", "", "stop-content");
    const label = node("summary", "", "stop-label");
    const stopCopy = node("span", "", "stop-copy");
    stopCopy.append(node("strong", placeName(visit)), node("span", visit.copy?.summary ||
      (visit.place.kind === "restaurant" ? "Ресторан" : "Достопримечательность"), "stop-description"));
    label.append(marker, stopCopy);
    details.append(label);
    const price = money(visit.cost) + " на всех · " + (visit.place.kind === "restaurant" ? "ориентир по чеку" : "вход по каталогу");
    const walk = visit.walk_minutes ? " · " + minutes(visit.walk_minutes) + " пешком от предыдущей остановки" : "";
    details.append(node("p", price + walk, "muted stop-meta"));
    if (visit.copy?.reason) {
      const reason = node("p", "", "place-reason");
      reason.append(node("span", "Почему в маршруте"), document.createTextNode(visit.copy.reason));
      details.append(reason);
    }
    if (!visit.place.opening) details.append(node("p", "Часы работы ресторана нужно уточнить.", "muted"));
    const description = node("details");
    const full = node("div", "", "place-details");
    description.append(node("summary", "Подробнее о месте"), full);
    let loaded = false;
    description.addEventListener("toggle", async () => {
      if (!description.open || loaded) return;
      loaded = true;
      full.replaceChildren(node("p", "Загружаем полное описание…", "muted"));
      try {
        const info = await api("plans/" + plan.id + "/place?place_id=" + encodeURIComponent(visit.place.id));
        full.replaceChildren(node("p", info.facts, "muted"));
        if (info.description) full.append(node("p", info.description));
        else full.append(node("p", "Развёрнутый перевод сейчас недоступен.", "muted"));
      } catch (error) {
        loaded = false;
        full.replaceChildren(node("p", error.message, "city-error"));
      }
    });
    details.append(description);
    async function revise(action) {
      const controls = timeline.querySelectorAll(".stop-action");
      controls.forEach((item) => { item.disabled = true; });
      status.textContent = action === "replace" ? "Ищем замену для этого времени…" : "Перестраиваем маршрут…";
      result.setAttribute("aria-busy", "true");
      try {
        const updated = await api("plans/" + plan.id + "/revise", { place_id: visit.place.id, action });
        if (updated.status === "unsatisfied") {
          status.textContent = updated.message;
        } else if (!chat.hidden && activePlan.id === plan.id) {
          render(updated, activeDay, false);
          result.querySelector(".timeline h3").setAttribute("tabindex", "-1");
          result.querySelector(".timeline h3").focus({ preventScroll: true });
        }
      } catch (error) {
        status.textContent = error.message;
      } finally {
        controls.forEach((item) => { item.disabled = false; });
        result.removeAttribute("aria-busy");
      }
    }
    const actions = node("div", "", "stop-actions");
    for (const [label, action] of [["Заменить", "replace"], ["Убрать", "remove"]]) {
      const control = button(label, () => revise(action), "stop-action");
      control.setAttribute("aria-label", label + " " + placeName(visit));
      actions.append(control);
    }
    details.append(actions);
    card.append(timing, details);
    stops.append(card);
  }
  timeline.append(day.visits.length ? stops : node("p", "При заданных условиях на этот день не подобрались места.", "muted"));
  const mapCard = node("article", "", "map-card");
  mapCard.id = "city-route-map";
  const target = node("div", "", "city-map");
  target.setAttribute("aria-label", "Карта пешего маршрута");
  const caption = node("p", "", "muted city-map-caption");
  mapCard.append(node("h3", "Карта маршрута"), target, caption);
  const chatWasVisible = !chat.hidden;
  const log = node("details", "", "log-box");
  const entries = node("ul");
  for (const entry of plan.reasoning_log) entries.append(node("li", entry.agent + " · " + entry.summary));
  log.append(node("summary", "Как проверяли маршрут"), entries);
  const notes = node("p", "TripTailor · Справочные цены и часы. Пешее время рассчитано между остановками; до первой и после последней точки добираетесь самостоятельно.", "muted");
  show("route", heading, status, timeline, mapCard, ...(plan.errors || []).map((error) => node("p", error, "city-error")),
    ...(plan.assessment ? [node("p", plan.assessment, "assessment")] : []), notes, log);
  if (chatState?.planId !== plan.id) loadChat(plan);
  else if (!chatWasVisible) renderChat(chatState);
  mapDay(day, target, caption);
  if (scroll) {
    byId("city-main").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const request = ++viewRequest;
  const fields = new FormData(form);
  const payload = Object.fromEntries(fields);
  for (const key of ["days", "guests", "budget", "max_walk"]) payload[key] = Number(payload[key]);
  const [hours, mins] = payload.start_after.split(":").map(Number);
  payload.start_after = hours * 60 + mins;
  submit.disabled = true;
  submit.textContent = "Подбираем места…";
  show("edit", node("p", "Сверяем бюджет, часы работы и пешие переходы.", "message"));
  try {
    const data = await api("plans", { ...payload, model, mode });
    if (request !== viewRequest) return;
    if (data.status === "unsatisfied") show("edit", node("p", data.message, "message"));
    else render(data);
  } catch (error) {
    if (request === viewRequest) show("edit", node("p", error.message, "message error"));
  } finally {
    submit.disabled = false;
    submit.textContent = "Собрать маршрут →";
  }
});

byId("planner-options").addEventListener("invalid", () => { byId("planner-options").open = true; }, true);

function renderChat(state, status = "") {
  if (state !== chatState || chat.hidden) return;
  chatForm.querySelector("button").disabled = state.busy;
  chatMessages.replaceChildren();
  if (!state.entries.length) {
    chatMessages.append(node("p", "Спроси о маршруте или предложи правку. Изменения применяются после подтверждения.", "chat-agent"));
  }
  for (const entry of state.entries) {
    chatMessages.append(node("p", entry.message, "chat-user"), node("p", entry.reply, "chat-agent"));
    if (!entry.proposal) continue;
    const proposal = node("section", "", "chat-proposal");
    if (entry.decision || entry.base_plan !== state.planId) {
      const labels = { accepted: "Правка применена", rejected: "Правка отклонена" };
      proposal.append(node("strong", labels[entry.decision] || "Предложение к предыдущей версии"));
    } else {
      const preview = entry.proposal;
      proposal.append(node("strong", "Предложение агента · ждёт подтверждения"),
        node("p", "Смета " + money(activePlan.total) + " → " + money(preview.total) + " · бюджет " + money(preview.budget) +
          " · с " + time(preview.start_after) + " · " + minutes(preview.walk_minutes) + " между остановками" +
          (preview.estimated_walk ? " по оценке" : ""), "muted"));
      for (const day of preview.days) {
        const schedule = day.places.map((stop) => time(stop.starts) + " " + stop.name).join(" · ");
        proposal.append(node("p", "День " + day.number + " · " + (schedule || "свободный"), "chat-preview-day"));
      }
      const controls = node("div", "", "review-row");
      for (const [label, decision, style] of [["Применить", "accepted", "primary"], ["Отклонить", "rejected", "pill"]]) {
        const control = button(label, () => decide(entry, decision), style);
        control.disabled = state.busy;
        controls.append(control);
      }
      proposal.append(controls);
    }
    chatMessages.append(proposal);
  }
  if (status) chatMessages.append(node("p", status, "muted"));
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

async function loadChat(plan) {
  const thread = plan.thread_id || plan.id;
  const sameThread = thread === chatState?.thread;
  const state = { planId: plan.id, thread, entries: sameThread ? chatState.entries : [], busy: true };
  chatState = state;
  if (!sameThread) chatForm.elements.message.value = "";
  renderChat(state, "Загружаем историю…");
  let errorMessage = "";
  try {
    state.entries = await api("plans/" + state.planId + "/chat");
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.busy = false;
    renderChat(state, errorMessage);
  }
}

async function decide(entry, decision) {
  const state = chatState;
  if (!state || state.busy) return;
  state.busy = true;
  renderChat(state);
  let errorMessage = "";
  try {
    const response = await api("plans/" + state.planId + "/chat/" + entry.id, { decision });
    entry.decision = response.decision;
    if (response.plan && state === chatState && !chat.hidden) render(response.plan, activeDay, false);
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.busy = false;
    renderChat(state, errorMessage);
  }
}

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const field = chatForm.elements.message;
  const message = field.value.trim();
  const state = chatState;
  if (!state || state.busy || !message) return;
  state.busy = true;
  renderChat(state, "Агент готовит ответ…");
  let errorMessage = "";
  try {
    state.entries.push(await api("plans/" + state.planId + "/chat", { message }));
    if (state === chatState && field.value.trim() === message) field.value = "";
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.busy = false;
    renderChat(state, errorMessage);
  }
});

byId("city-history").addEventListener("click", async () => {
  const request = ++viewRequest;
  show("history", node("p", "Загружаем поездки…", "message"));
  try {
    const plans = await api("plans");
    if (request !== viewRequest) return;
    const list = node("div", "", "history-list");
    for (const plan of plans) list.append(button(plan.city_name + " · " + plan.request.days + " дня · " + money(plan.total), () => render(plan), "history-item"));
    if (!plans.length) list.append(node("p", "Ваши маршруты появятся здесь.", "muted"));
    show("history", node("h2", "Мои поездки"), list);
    result.scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    if (request === viewRequest) show("history", node("p", error.message, "message error"));
  }
});

byId("city-new-trip").addEventListener("click", () => {
  viewRequest++;
  show("edit");
  planner.scrollIntoView({ block: "start" });
  form.elements.city.focus({ preventScroll: true });
});

async function init() {
  try {
    const data = await api("settings");
    for (const city of data.cities) form.elements.city.add(new Option(city.name, city.id));
    await restoreModelSettings(data);
    submit.disabled = !data.records;
    byId("city-data").textContent = data.records
      ? "В каталоге " + data.records.toLocaleString("ru-RU") + " мест. Смета включает входные билеты и выбранные рестораны."
      : "Каталог TripTailor нужно импортировать перед запуском. Команда есть в README.";
  } catch (error) {
    byId("city-data").textContent = error.message;
  }
}

window.addEventListener("DOMContentLoaded", init);
