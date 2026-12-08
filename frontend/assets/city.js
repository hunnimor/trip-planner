const byId = (id) => document.getElementById(id);
const form = byId("city-form");
const result = byId("city-result");
const submit = byId("city-submit");
const settings = byId("city-settings");
const modelSelect = byId("city-model");
const modeSelect = byId("city-mode");
const chat = byId("city-chat");
const chatMessages = byId("city-chat-messages");
const chatForm = byId("city-chat-form");
let model = "";
let mode = "+agents";
let map;
let activePlan;
let activeDay = 0;
let chatEntries = [];
let chatBusy = false;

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

async function api(path, payload) {
  const response = await fetch("/api/v1/city/" + path, payload === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте параметры маршрута.");
  return data;
}

function show(...children) {
  if (map) {
    map.remove();
    map = undefined;
  }
  result.replaceChildren(...children);
  result.hidden = false;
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
    color: "#173d33", weight: 5, opacity: 0.84, dashArray: day.geometry_source === "osrm" ? null : "6 9",
  }).addTo(map);
  const bounds = [];
  for (const [index, visit] of day.visits.entries()) {
    const point = [visit.place.lat, visit.place.lon];
    bounds.push(point);
    const icon = L.divIcon({ html: String(index + 1), className: "city-pin", iconSize: [25, 25], iconAnchor: [12, 12] });
    L.marker(point, { icon, title: placeName(visit) }).bindPopup(node("strong", placeName(visit))).addTo(map);
  }
  map.fitBounds(bounds, { padding: [32, 32], maxZoom: 16 });
  caption.textContent = day.geometry_source === "osrm" ? "Пеший маршрут по сети улиц · OSRM"
    : "Пунктир соединяет точки по прямой.";
}

function render(plan, selectedDay = 0, scroll = true) {
  activePlan = plan;
  activeDay = selectedDay;
  const title = node("h2", plan.city_name + " · " + plan.request.days + " дня");
  const summary = node("div", "", "city-summary muted");
  summary.append(node("span", "Смета на всех " + money(plan.total)), node("span", "Бюджет " + money(plan.request.budget)),
    node("span", "Начало с " + time(plan.start_after)), node("span", "Ходьба до " + minutes(plan.max_walk) + " в день"));
  const tabs = node("div", "", "tabs");
  for (const [index, day] of plan.days.entries()) {
    const tab = button("День " + day.number, () => {
      render(plan, index, false);
      result.querySelectorAll(".tabs button")[index].focus({ preventScroll: true });
    });
    tab.setAttribute("aria-selected", String(index === selectedDay));
    tabs.append(tab);
  }
  tabs.append(button("Обсудить с агентом ↗", openChat, "pill chat-open"));
  const status = node("p", "", "muted");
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
  timeline.append(node("h3", "День " + day.number), node("p", money(day.cost) + " · " + minutes(day.walk_minutes) + " пешком" +
    ((day.routing || plan.routing) !== "osrm" ? " по оценке" : ""), "muted"));
  for (const [index, visit] of day.visits.entries()) {
    const card = node("div", "", "city-visit");
    const details = node("div");
    details.append(node("time", time(visit.starts) + "–" + time(visit.ends) + (visit.walk_minutes ? " · " + minutes(visit.walk_minutes) + " от предыдущего места" : "")),
      node("h4", (index + 1) + ". " + placeName(visit)),
      node("p", money(visit.cost) + " на всех · " + (visit.place.kind === "restaurant" ? "ориентир по чеку" : "вход по каталогу"), "muted"));
    if (visit.copy?.summary) details.append(node("p", visit.copy.summary, "place-summary"));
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
        } else {
          render(updated, selectedDay, false);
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
    card.append(details, actions);
    timeline.append(card);
  }
  if (!day.visits.length) timeline.append(node("p", "При заданных условиях на этот день не подобрались места.", "muted"));
  const mapCard = node("article", "", "map-card");
  const target = node("div", "", "city-map");
  target.setAttribute("aria-label", "Карта пешего маршрута");
  const caption = node("p", "", "muted city-map-caption");
  mapCard.append(target, caption);
  const grid = node("div", "", "plan-grid");
  grid.append(timeline, mapCard);
  const log = node("details", "", "log-box");
  const entries = node("ul");
  for (const entry of plan.reasoning_log) entries.append(node("li", entry.agent + " · " + entry.summary));
  log.append(node("summary", "Как проверяли маршрут"), entries);
  const notes = node("p", "TripTailor · Справочные цены и часы. Пешее время рассчитано между остановками; до первой и после последней точки добираетесь самостоятельно.", "muted");
  show(title, summary, tabs, status, grid, ...(plan.errors || []).map((error) => node("p", error, "city-error")),
    ...(plan.assessment ? [node("p", plan.assessment, "assessment")] : []), notes, log);
  mapDay(day, target, caption);
  if (scroll) result.scrollIntoView({ behavior: "smooth" });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const fields = new FormData(form);
  const payload = Object.fromEntries(fields);
  for (const key of ["days", "guests", "budget", "max_walk"]) payload[key] = Number(payload[key]);
  const [hours, mins] = payload.start_after.split(":").map(Number);
  payload.start_after = hours * 60 + mins;
  submit.disabled = true;
  submit.textContent = "Подбираем места…";
  show(node("p", "Сверяем бюджет, часы работы и пешие переходы.", "message"));
  try {
    const data = await api("plans", { ...payload, model, mode });
    if (data.status === "unsatisfied") show(node("p", data.message, "message"));
    else render(data);
  } catch (error) {
    show(node("p", error.message, "message error"));
  } finally {
    submit.disabled = false;
    submit.textContent = "Собрать маршрут ↗";
  }
});

function renderChat(status = "") {
  byId("city-chat-route").textContent = activePlan.city_name + " · " + activePlan.request.days + " дня";
  chatForm.querySelector("button").disabled = chatBusy;
  chatMessages.replaceChildren();
  if (!chatEntries.length) {
    chatMessages.append(node("p", "Спроси, почему выбрали место, или напиши, что изменить. Правка вступит в силу после твоего подтверждения.", "chat-agent"));
  }
  for (const entry of chatEntries) {
    chatMessages.append(node("p", entry.message, "chat-user"), node("p", entry.reply, "chat-agent"));
    if (!entry.proposal) continue;
    const proposal = node("section", "", "chat-proposal");
    if (entry.decision || entry.base_plan !== activePlan.id) {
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
        control.disabled = chatBusy;
        controls.append(control);
      }
      proposal.append(controls);
    }
    chatMessages.append(proposal);
  }
  if (status) chatMessages.append(node("p", status, "muted"));
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

async function openChat() {
  chatEntries = [];
  chatBusy = true;
  chat.showModal();
  renderChat("Загружаем историю…");
  const planId = activePlan.id;
  let errorMessage = "";
  try {
    chatEntries = await api("plans/" + planId + "/chat");
  } catch (error) {
    errorMessage = error.message;
  } finally {
    chatBusy = false;
    renderChat(errorMessage);
  }
}

async function decide(entry, decision) {
  if (chatBusy) return;
  const planId = activePlan.id;
  chatBusy = true;
  renderChat();
  let errorMessage = "";
  try {
    const response = await api("plans/" + planId + "/chat/" + entry.id, { decision });
    entry.decision = response.decision;
    if (response.plan && activePlan.id === planId) render(response.plan, activeDay, false);
  } catch (error) {
    errorMessage = error.message;
  } finally {
    chatBusy = false;
    renderChat(errorMessage);
  }
}

byId("city-chat-close").onclick = () => chat.close();
chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const field = chatForm.elements.message;
  const message = field.value.trim();
  if (chatBusy || !message) return;
  chatBusy = true;
  renderChat("Агент готовит ответ…");
  let errorMessage = "";
  try {
    chatEntries.push(await api("plans/" + activePlan.id + "/chat", { message }));
    field.value = "";
  } catch (error) {
    errorMessage = error.message;
  } finally {
    chatBusy = false;
    renderChat(errorMessage);
  }
});

byId("city-history").addEventListener("click", async () => {
  try {
    const plans = await api("plans");
    const list = node("div", "", "history-list");
    for (const plan of plans) list.append(button(plan.city_name + " · " + plan.request.days + " дня · " + money(plan.total), () => render(plan), "history-item"));
    if (!plans.length) list.append(node("p", "Ваши маршруты появятся здесь.", "muted"));
    show(node("h2", "Мои маршруты"), list);
    result.scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    show(node("p", error.message, "message error"));
  }
});
byId("city-settings-open").onclick = () => settings.showModal();
byId("city-settings-close").onclick = () => settings.close();
byId("city-settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  model = modelSelect.value;
  mode = modeSelect.value;
  localStorage.setItem("tripai-model", model);
  localStorage.setItem("tripai-mode", mode);
  settings.close();
});

async function init() {
  try {
    const data = await api("settings");
    for (const city of data.cities) form.elements.city.add(new Option(city.name, city.id));
    for (const choice of data.models.filter((item) => item.available)) modelSelect.add(new Option(choice.name, choice.id));
    modelSelect.value = localStorage.getItem("tripai-model") || data.default_model;
    if (!modelSelect.value) modelSelect.value = data.default_model;
    model = modelSelect.value;
    modeSelect.value = localStorage.getItem("tripai-mode") || "+agents";
    if (!modeSelect.value) modeSelect.value = "+agents";
    mode = modeSelect.value;
    submit.disabled = !data.records;
    byId("city-data").textContent = data.records
      ? "TripTailor · " + data.records.toLocaleString("ru-RU") + " мест в четырёх городах. Смета включает посещения и выбранные рестораны."
      : "Каталог TripTailor нужно импортировать перед запуском. Команда есть в README.";
  } catch (error) {
    byId("city-data").textContent = error.message;
  }
}

init();
