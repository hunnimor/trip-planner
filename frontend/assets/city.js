const byId = (id) => document.getElementById(id);
const form = byId("city-form");
const result = byId("city-result");
const submit = byId("city-submit");
const settings = byId("city-settings");
const chat = byId("city-chat");
const chatMessages = byId("city-chat-messages");
const chatForm = byId("city-chat-form");
let model = "";
let mode = "+agents";
let map;
let activePlan;
let activeDay = 0;
let chatState;
let pendingRevision;
let resultRequest = 0;

function node(tag, text = "", klass = "") {
  const item = document.createElement(tag);
  item.textContent = text;
  item.className = klass;
  return item;
}

function setProgress(status, message = "") {
  status.textContent = message;
  status.classList.toggle("is-loading", Boolean(message));
}

function loadingStatus(message) {
  const status = node("p", "", "loading-status");
  status.setAttribute("role", "status");
  setProgress(status, message);
  return status;
}

function skeleton(lines) {
  const placeholder = node("div", "", "loading-skeleton");
  placeholder.setAttribute("aria-hidden", "true");
  for (let line = 0; line < lines; line++) placeholder.append(node("span"));
  return placeholder;
}

function loadingCard(title, detail, lines) {
  const panel = node("section", "", "loading-card");
  panel.append(loadingStatus(title));
  if (detail) panel.append(node("p", detail, "muted"));
  panel.append(skeleton(lines));
  return panel;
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
const cityPhotoAlt = {
  Shanghai: "Павильоны сада Юйюань в Шанхае",
  Nanjing: "Сад Чжанъюань в Нанкине",
  Suzhou: "Сад скромного чиновника в Сучжоу",
  Hangzhou: "Павильон под ивами в Ханчжоу",
};

function mapDay(day, target, caption, progress) {
  if (map) map.remove();
  if (!window.L || !day.visits.length) {
    target.replaceChildren(node("p", day.visits.length ? "Карта недоступна. Расписание и места показаны рядом." : "На этот день нет остановок.", "city-map-caption"));
    caption.textContent = "";
    return;
  }
  map = L.map(target, { scrollWheelZoom: false });
  let tilesLoaded = false;
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).on("loading", () => setProgress(progress, "Загружаем карту…"))
    .on("tileload", () => { tilesLoaded = true; })
    .on("load", () => {
      setProgress(progress);
      if (!tilesLoaded) progress.textContent = "Подложка карты недоступна. Точки маршрута видны.";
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
  const headingText = node("div", "", "route-heading-text");
  headingText.append(title, node("p", "Пеший маршрут по городу"));
  const photoAlt = cityPhotoAlt[plan.request.city];
  if (photoAlt) {
    const photo = node("img", "", "route-photo");
    photo.alt = photoAlt;
    photo.src = "/assets/cities/" + plan.request.city.toLowerCase() + ".webp";
    heading.append(photo);
  }
  heading.append(headingText);
  const summary = node("dl", "", "city-summary");
  for (const [label, value] of [["Бюджет", money(plan.request.budget)], ["Смета на всех", money(plan.total)],
    ["Начало дня", time(plan.start_after)], ["Лимит ходьбы в день", minutes(plan.max_walk)]]) {
    const metric = node("div");
    metric.append(node("dt", label), node("dd", value));
    summary.append(metric);
  }
  heading.append(summary);
  const tabs = node("div", "", "tabs");
  for (const [index, day] of plan.days.entries()) {
    const tab = button("День " + day.number, () => {
      render(plan, index, false);
      result.querySelectorAll(".tabs button")[index].focus({ preventScroll: true });
    });
    tab.setAttribute("aria-selected", String(index === selectedDay));
    tabs.append(tab);
  }
  const reviewNeeded = plan.status === "review" ||
    (typeof plan.critic_score === "number" && plan.critic_score < 7);
  const chatLink = node("a", reviewNeeded ? "Оценить маршрут ↓" : "К чату ↓", "chat-open");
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
  const revisionHint = loadingStatus("");
  timeline.append(revisionHint);
  timeline.append(tabs, node("h3", "Расписание"), node("p", money(day.cost) + " за день · " + minutes(day.walk_minutes) + " пешком" +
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
    timing.append(marker, start, node("span", "до "), end);
    const details = node("div", "", "stop-content");
    details.append(node("h4", placeName(visit)));
    const price = money(visit.cost) + " на всех · " + (visit.place.kind === "restaurant" ? "ориентир по чеку" : "вход по каталогу");
    const walk = visit.walk_minutes ? " · " + minutes(visit.walk_minutes) + " пешком от предыдущей остановки" : "";
    details.append(node("p", price + walk, "muted stop-meta"));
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
      full.replaceChildren(loadingStatus("Готовим описание места…"), skeleton(2));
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
    const actionStatus = loadingStatus("");
    actionStatus.classList.add("stop-progress");
    async function revise(action) {
      if (pendingRevision) return;
      const operation = { planId: plan.id, placeId: visit.place.id, action,
        message: action === "replace" ? "Ищем замену для этой остановки…" : "Убираем остановку и обновляем маршрут…" };
      pendingRevision = operation;
      syncRevision();
      let errorMessage = "";
      try {
        const updated = await api("plans/" + plan.id + "/revise", { place_id: visit.place.id, action });
        if (updated.status === "unsatisfied") {
          errorMessage = updated.message;
        } else if (operation.planId === activePlan.id && chat.isConnected) {
          render(updated, activeDay, false);
          result.querySelector(".timeline h3").setAttribute("tabindex", "-1");
          result.querySelector(".timeline h3").focus({ preventScroll: true });
        }
      } catch (error) {
        errorMessage = error.message;
      } finally {
        pendingRevision = undefined;
        result.querySelector(".timeline")?.dispatchEvent(new Event("revisionchange"));
        if (errorMessage && activePlan.id === operation.planId && chat.isConnected) {
          const errorTarget = actionStatus.isConnected ? actionStatus : result.querySelector(".route-status");
          errorTarget.textContent = errorMessage;
          errorTarget.classList.add("city-error");
        }
      }
    }
    const actions = node("div", "", "stop-actions");
    for (const [label, action] of [["Заменить", "replace"], ["Убрать", "remove"]]) {
      const control = button(label, () => revise(action), "stop-action");
      control.setAttribute("aria-label", label + " " + placeName(visit));
      control.dataset.action = action;
      actions.append(control);
    }
    details.append(actions, actionStatus);
    card.dataset.place = visit.place.id;
    card.append(timing, details);
    stops.append(card);
  }
  function syncRevision() {
    const pending = pendingRevision?.planId === plan.id ? pendingRevision : undefined;
    const activeCard = pending && Array.from(stops.children).find((card) => card.dataset.place === pending.placeId);
    setProgress(revisionHint, pendingRevision && !activeCard ? pending?.message || "Ждём обновления другого маршрута…" : "");
    for (const card of stops.children) {
      const progress = card.querySelector(".stop-progress");
      setProgress(progress, card === activeCard ? pending.message : "");
      progress.classList.remove("city-error");
      card.classList.toggle("stop-pending", card === activeCard);
      for (const control of card.querySelectorAll(".stop-action")) {
        control.disabled = Boolean(pendingRevision);
        control.classList.toggle("is-loading", card === activeCard && control.dataset.action === pending.action);
      }
    }
  }
  timeline.addEventListener("revisionchange", syncRevision);
  syncRevision();
  timeline.append(day.visits.length ? stops : node("p", "При заданных условиях на этот день не подобрались места.", "muted"));
  const mapCard = node("article", "", "map-card");
  mapCard.id = "city-route-map";
  const target = node("div", "", "city-map");
  target.setAttribute("aria-label", "Карта пешего маршрута");
  const caption = node("p", "", "muted city-map-caption");
  const mapProgress = loadingStatus("");
  mapCard.append(node("h3", "Карта маршрута"), target, mapProgress, caption);
  const grid = node("div", "", "plan-grid");
  const aside = node("div", "", "city-side");
  const chatWasVisible = chat.isConnected && !chat.hidden;
  const chatScroll = chatMessages.scrollTop;
  aside.append(mapCard, chat);
  chat.hidden = false;
  grid.append(timeline, aside);
  const log = node("details", "", "log-box");
  const entries = node("ul");
  for (const entry of plan.reasoning_log) entries.append(node("li", entry.agent + " · " + entry.summary));
  log.append(node("summary", "Как проверяли маршрут"), entries);
  const notes = node("p", "TripTailor · Справочные цены и часы. Пешее время рассчитано между остановками; до первой и после последней точки добираетесь самостоятельно.", "muted");
  show(heading, status, grid, ...(plan.errors || []).map((error) => node("p", error, "city-error")),
    ...(plan.assessment ? [node("p", plan.assessment, "assessment")] : []), notes, log);
  if (chatState?.planId !== plan.id) loadChat(plan);
  else if (chatWasVisible) chatMessages.scrollTop = chatScroll;
  else renderChat(chatState);
  mapDay(day, target, caption, mapProgress);
  if (scroll) result.scrollIntoView({ behavior: "smooth" });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  const request = ++resultRequest;
  const fields = new FormData(form);
  const payload = Object.fromEntries(fields);
  for (const key of ["days", "guests", "budget", "max_walk"]) payload[key] = Number(payload[key]);
  const [hours, mins] = payload.start_after.split(":").map(Number);
  payload.start_after = hours * 60 + mins;
  submit.disabled = true;
  submit.classList.add("is-loading");
  submit.textContent = "Подбираем места…";
  show(loadingCard("Собираем маршрут…", "Подбираем места, сверяем бюджет и часы работы, рассчитываем пешие переходы.", 3));
  result.scrollIntoView({ block: "nearest" });
  try {
    const data = await api("plans", { ...payload, model, mode });
    if (request !== resultRequest) return;
    if (data.status === "unsatisfied") show(node("p", data.message, "message"));
    else render(data);
  } catch (error) {
    if (request === resultRequest) show(node("p", error.message, "message error"));
  } finally {
    submit.disabled = false;
    submit.classList.remove("is-loading");
    submit.textContent = "Собрать маршрут →";
  }
});

byId("planner-options").addEventListener("invalid", () => { byId("planner-options").open = true; }, true);

function renderChat(state, errorMessage = "") {
  if (state !== chatState || !chat.isConnected) return;
  chatForm.querySelector("button").disabled = Boolean(state.pending);
  chatMessages.replaceChildren();
  if (!state.entries.length && !state.pending) {
    chatMessages.append(node("p", "Спроси о маршруте или предложи правку. Изменения применяются после подтверждения.", "chat-agent"));
  }
  for (const entry of state.entries) {
    if (entry.kind === "route_review") {
      chatMessages.append(routeReviewCard(entry, state));
      continue;
    }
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
        control.disabled = Boolean(state.pending);
        controls.append(control);
      }
      proposal.append(controls);
    }
    chatMessages.append(proposal);
  }
  if (state.sending) chatMessages.append(node("p", state.sending, "chat-user"));
  if (state.pending) {
    const progress = loadingStatus(state.pending);
    progress.classList.add("chat-agent");
    chatMessages.append(progress);
  }
  if (errorMessage) {
    const error = node("p", errorMessage, "city-error");
    error.setAttribute("role", "status");
    chatMessages.append(error);
  }
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

function routeReviewCard(entry, state) {
  const card = node("section", "", "chat-proposal");
  card.append(node("strong", "Тебе подходит этот маршрут?"), node("p", entry.reason, "muted"));
  if (entry.assessment) card.append(node("p", entry.assessment));
  if (entry.errors.length) {
    const errors = node("ul");
    for (const error of entry.errors) errors.append(node("li", error));
    card.append(errors);
  }
  if (entry.decision) {
    const message = entry.decision === "confirmed"
      ? "Ты подтвердил этот маршрут."
      : "Ты попросил доработать маршрут. Напиши, что изменить, например время начала или одну из остановок.";
    card.append(node("p", message, "route-review-decision"));
    return card;
  }
  const controls = node("div", "", "review-row");
  for (const [label, decision, style] of [["Подходит", "confirmed", "primary"], ["Нужны правки", "rejected", "pill"]]) {
    const control = button(label, () => reviewRoute(entry, decision), style);
    control.disabled = Boolean(state.pending);
    controls.append(control);
  }
  card.append(controls);
  return card;
}

async function reviewRoute(entry, decision) {
  const state = chatState;
  if (!state || state.pending) return;
  state.pending = "Сохраняем твоё решение…";
  renderChat(state);
  let errorMessage = "";
  try {
    const review = await api("plans/" + state.planId + "/review", { decision });
    entry.decision = review.decision;
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.pending = "";
    renderChat(state, errorMessage);
  }
  if (!errorMessage && decision === "rejected" && state === chatState) {
    chatForm.elements.message.focus();
  }
}

function orderChatEntries(entries, planId) {
  const review = entries.find(entry => entry.kind === "route_review");
  if (!review) return entries;
  const messages = entries.filter(entry => entry.kind !== "route_review");
  const firstForPlan = messages.findIndex(entry => entry.base_plan === planId);
  messages.splice(firstForPlan < 0 ? messages.length : firstForPlan, 0, review);
  return messages;
}

async function loadChat(plan) {
  const thread = plan.thread_id || plan.id;
  const sameThread = thread === chatState?.thread;
  const state = { planId: plan.id, thread, entries: sameThread ? chatState.entries.filter(entry => entry.kind !== "route_review") : [], pending: "Загружаем переписку…" };
  chatState = state;
  if (!sameThread) chatForm.elements.message.value = "";
  renderChat(state);
  let errorMessage = "";
  try {
    const entries = await api("plans/" + state.planId + "/chat");
    state.entries = orderChatEntries(entries, state.planId);
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.pending = "";
    renderChat(state, errorMessage);
  }
}

async function decide(entry, decision) {
  const state = chatState;
  if (!state || state.pending) return;
  state.pending = decision === "accepted" ? "Применяем правку к маршруту…" : "Отклоняем правку…";
  renderChat(state);
  let errorMessage = "";
  try {
    const response = await api("plans/" + state.planId + "/chat/" + entry.id, { decision });
    entry.decision = response.decision;
    if (response.plan && state === chatState && chat.isConnected) render(response.plan, activeDay, false);
  } catch (error) {
    errorMessage = error.message;
  } finally {
    state.pending = "";
    renderChat(state, errorMessage);
  }
}

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const field = chatForm.elements.message;
  const message = field.value.trim();
  const state = chatState;
  if (!state || state.pending || !message) return;
  state.pending = "Агент готовит ответ…";
  state.sending = message;
  field.value = "";
  renderChat(state);
  let errorMessage = "";
  try {
    state.entries.push(await api("plans/" + state.planId + "/chat", { message }));
  } catch (error) {
    if (state === chatState && !field.value) field.value = message;
    errorMessage = error.message;
  } finally {
    state.pending = "";
    state.sending = "";
    renderChat(state, errorMessage);
  }
});

byId("city-history").addEventListener("click", async (event) => {
  const request = ++resultRequest;
  const historyButton = event.currentTarget;
  historyButton.disabled = true;
  historyButton.classList.add("is-loading");
  show(loadingCard("Загружаем маршруты…", "", 2));
  result.scrollIntoView({ block: "nearest" });
  try {
    const plans = await api("plans");
    if (request !== resultRequest) return;
    const list = node("div", "", "history-list");
    for (const plan of plans) list.append(button(plan.city_name + " · " + plan.request.days + " дня · " + money(plan.total), () => render(plan), "history-item"));
    if (!plans.length) list.append(node("p", "Ваши маршруты появятся здесь.", "muted"));
    show(node("h2", "Мои маршруты"), list);
    result.scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    if (request === resultRequest) show(node("p", error.message, "message error"));
  } finally {
    historyButton.disabled = false;
    historyButton.classList.remove("is-loading");
  }
});

async function init() {
  const status = byId("city-data");
  setProgress(status, "Загружаем каталог TripTailor…");
  let message;
  try {
    const data = await api("settings");
    for (const city of data.cities) form.elements.city.add(new Option(city.name, city.id));
    await restoreModelSettings(data);
    submit.disabled = !data.records;
    message = data.records
      ? "В каталоге " + data.records.toLocaleString("ru-RU") + " мест. Смета включает входные билеты и выбранные рестораны."
      : "Каталог TripTailor нужно импортировать перед запуском. Команда есть в README.";
  } catch (error) {
    message = error.message;
  }
  setProgress(status);
  status.textContent = message;
}

window.addEventListener("DOMContentLoaded", init);
