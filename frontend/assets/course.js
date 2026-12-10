const byId = (id) => document.getElementById(id);
const status = byId("course-status");
const queue = byId("review-queue");
const reviewSelect = byId("review-select");
const editor = byId("catalog-edit");

function node(tag, text = "") {
  const item = document.createElement(tag);
  item.textContent = text;
  return item;
}

async function api(path, payload, method = payload ? "POST" : "GET") {
  const response = await fetch("/api/v1" + path, {method, ...(payload ? {
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  } : {})});
  const body = response.status === 204 ? null : await response.json();
  if (!response.ok) {
    const error = new Error(typeof body?.detail === "string" ? body.detail : "Проверьте введённые данные.");
    error.status = response.status;
    throw error;
  }
  return body;
}

async function run(action, trigger) {
  if (trigger) trigger.disabled = true;
  status.textContent = "Выполняем запрос…";
  try {
    const message = await action();
    status.textContent = message || "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    if (trigger) trigger.disabled = false;
  }
}

const reviewDetail = byId("review-detail");
const reviewFeedback = byId("review-feedback");
const cityNames = {Shanghai: "Шанхай", Nanjing: "Нанкин", Suzhou: "Сучжоу", Hangzhou: "Ханчжоу"};
let selectedReviewId;

function reviewReason(payload) {
  const reasons = [];
  if (typeof payload.score === "number" && payload.score < 7) {
    reasons.push(`Оценка Critic — ${payload.score.toLocaleString("ru-RU")} из 10. Пример попал в очередь, потому что оценка ниже 7.`);
  }
  reasons.push(...(payload.errors || []));
  return reasons.length ? reasons : ["Планировщик предложил проверить этот вариант вручную."];
}

function showReview(entry) {
  selectedReviewId = entry.id;
  reviewSelect.value = entry.id;
  reviewFeedback.textContent = "";
  for (const button of queue.querySelectorAll("button")) {
    if (button.value === entry.id) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  }

  const {payload} = entry;
  const item = node("form");
  item.className = "review-item";
  const heading = node("h2", cityNames[payload.city] || payload.city);
  const reasonTitle = node("h3", "Почему нужна проверка");
  const reasons = node("ul");
  for (const reason of reviewReason(payload)) reasons.append(node("li", reason));
  item.append(heading, reasonTitle, reasons);
  if (payload.assessment) item.append(node("p", payload.assessment));

  const query = node("textarea");
  query.value = payload.query;
  query.required = true;
  query.maxLength = 1500;
  query.rows = 3;
  const queryLabel = node("label", "Запрос для базы знаний");
  queryLabel.className = "review-query";
  queryLabel.append(query);
  item.append(queryLabel);

  const stops = node("fieldset");
  stops.className = "review-stops";
  stops.append(node("legend", "Остановки, которые сохранятся"));
  const places = [...new Map((payload.places || []).map(place => [place.id, place])).values()];
  for (const place of places) {
    const choice = node("input");
    choice.type = "checkbox";
    choice.name = "place";
    choice.value = place.id;
    choice.checked = true;
    const label = node("label");
    label.append(choice, node("span", place.name));
    stops.append(label);
  }
  if (!places.length) stops.append(node("p", "В этом варианте нет остановок для сохранения."));
  item.append(stops);

  const buttons = node("div");
  buttons.className = "review-actions";
  const approve = node("button", "Сохранить как пример");
  approve.value = "approved";
  approve.className = "primary";
  const reject = node("button", "Отклонить");
  reject.value = "rejected";
  reject.className = "pill";
  reject.formNoValidate = true;
  buttons.append(approve, reject);
  item.append(buttons);

  function updateApproval() {
    approve.disabled = !stops.querySelector("input:checked");
  }
  updateApproval();
  stops.addEventListener("change", updateApproval);
  item.onsubmit = async (event) => {
    event.preventDefault();
    const decision = event.submitter.value;
    const example = decision === "approved"
      ? {city: payload.city, query: query.value.trim(), places: new FormData(item).getAll("place")}
      : null;
    if (example && (!example.query || !example.places.length)) {
      reviewFeedback.textContent = "Укажите запрос и оставьте хотя бы одну остановку.";
      return;
    }
    const controls = item.querySelectorAll("button, input, textarea");
    queue.inert = true;
    reviewSelect.disabled = true;
    for (const control of controls) control.disabled = true;
    reviewFeedback.textContent = example ? "Сохраняем пример и обновляем поиск…" : "Отклоняем пример…";
    try {
      await api("/hitl/" + entry.id, {decision, example});
      await loadQueue();
      reviewFeedback.textContent = example ? "Пример добавлен в базу знаний." : "Пример отклонён.";
      reviewDetail.querySelector("h2")?.focus();
    } catch (error) {
      reviewFeedback.textContent = error.message;
    } finally {
      queue.inert = false;
      reviewSelect.disabled = false;
      for (const control of controls) control.disabled = false;
      updateApproval();
    }
  };
  heading.tabIndex = -1;
  reviewDetail.replaceChildren(item);
}

async function loadQueue() {
  const reviewEntries = await api("/hitl");
  byId("review-count").textContent = reviewEntries.length;
  queue.replaceChildren();
  reviewSelect.replaceChildren();
  reviewSelect.closest("label").hidden = !reviewEntries.length;
  for (const entry of reviewEntries) {
    const item = node("li");
    const button = node("button");
    button.type = "button";
    button.value = entry.id;
    button.className = "review-choice";
    const {city, query, places, score} = entry.payload;
    const name = cityNames[city] || city;
    const title = node("strong", name);
    if (typeof score === "number") {
      title.append(node("small", `${score.toLocaleString("ru-RU")} / 10`));
    }
    const description = query === city || query === name
      ? (places || []).slice(0, 2).map(place => place.name).join(" · ") || "Без пожеланий"
      : query;
    button.append(title, node("span", description));
    reviewSelect.add(new Option(`${name} · ${description}`, entry.id));
    button.onclick = () => {
      showReview(entry);
      reviewDetail.querySelector("h2").focus();
    };
    item.append(button);
    queue.append(item);
  }
  reviewSelect.onchange = () => {
    const entry = reviewEntries.find(item => item.id === reviewSelect.value);
    if (entry) showReview(entry);
  };
  const selected = reviewEntries.find(entry => entry.id === selectedReviewId) || reviewEntries[0];
  if (selected) showReview(selected);
  else {
    const empty = node("h2", "Очередь пуста");
    empty.tabIndex = -1;
    reviewDetail.replaceChildren(empty, node("p", "Здесь появятся маршруты, которым нужна ручная проверка."));
  }
}

async function refresh() {
  let user;
  try { user = await api("/auth/me"); } catch (error) { if (error.status !== 401) throw error; }
  byId("admin-access").hidden = Boolean(user);
  byId("account-form").hidden = Boolean(user);
  byId("account").hidden = !user;
  byId("account-name").textContent = user ? user.email + " · " + user.role : "";
  byId("catalog").hidden = byId("operations").hidden = user?.role !== "admin";
  await loadQueue();
  await refreshPlans();
}

byId("account-form").onsubmit = (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    await api("/auth/login", Object.fromEntries(new FormData(form)));
    form.reset();
    await refresh();
  }, event.submitter);
};
byId("logout").onclick = (event) => run(async () => { await api("/auth/logout", {}, "POST"); await refresh(); }, event.currentTarget);

byId("catalog-form").onsubmit = (event) => {
  event.preventDefault();
  const params = new URLSearchParams(new FormData(event.currentTarget));
  run(async () => {
    const entries = await api("/admin/catalog?" + params);
    const results = byId("catalog-results");
    results.replaceChildren();
    for (const entry of entries) {
      const item = node("li");
      const control = node("button", entry.name || entry.query);
      control.className = "nav-link";
      control.onclick = () => {
        editor.elements.record.value = JSON.stringify({id: entry.id, kind: params.get("kind"), data: entry}, null, 2);
        editor.elements.record.focus();
      };
      item.append(control);
      results.append(item);
    }
    if (!entries.length) results.append(node("li", "Записи не найдены."));
  }, event.submitter);
};

byId("catalog-file").onchange = (event) => {
  const file = event.currentTarget.files[0];
  if (!file) return;
  run(async () => {
    if (file.size > 4_000_000) throw new Error("Файл должен быть не больше 4 МБ.");
    if (file.name.endsWith(".csv")) {
      const response = await fetch("/api/v1/admin/catalog/parse", {
        method: "POST", headers: {"Content-Type": "text/csv"}, body: await file.text(),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail);
      editor.elements.record.value = JSON.stringify(data, null, 2);
    } else {
      editor.elements.record.value = await file.text();
    }
  });
};

editor.onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    const row = JSON.parse(editor.elements.record.value);
    if (!Array.isArray(row)) {
      const result = await api("/admin/catalog", [row]);
      return "Обновлено записей: " + result.saved;
    }
    let job = await api("/admin/catalog/import", row);
    while (["queued", "running"].includes(job.state)) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      job = await api("/admin/catalog/import/" + job.id);
    }
    if (job.state !== "complete") throw new Error(job.payload);
    return "Импортировано записей: " + job.payload.saved;
  }, event.submitter);
};
byId("catalog-remove").onclick = (event) => run(async () => {
  const row = JSON.parse(editor.elements.record.value);
  if (!row.id || !row.kind) throw new Error("Откройте одну запись.");
  await api("/admin/catalog/" + encodeURIComponent(row.id) + "?kind=" + encodeURIComponent(row.kind), null, "DELETE");
  editor.reset();
  return "Запись удалена.";
}, event.currentTarget);
byId("monitoring").onclick = (event) => run(async () => {
  const data = await api("/monitoring");
  byId("monitoring-output").textContent = JSON.stringify(data, null, 2);
}, event.currentTarget);
byId("reindex").onclick = (event) => run(async () => {
  const queued = await api("/admin/reindex", {});
  return queued.queued ? "Задача индексации поставлена в очередь." : "Индекс обновлён.";
}, event.currentTarget);
async function refreshPlans() {
  const plans = await api("/city/plans");
  const select = byId("log-form").elements.plan;
  select.replaceChildren(...plans.map((plan) => new Option(
    plan.city_name + " · " + plan.request.days + " дня · " + plan.id.slice(0, 8), plan.id)));
  byId("log-form").querySelector("button").disabled = !plans.length;
}

byId("log-form").onsubmit = (event) => {
  event.preventDefault();
  const id = event.currentTarget.elements.plan.value;
  run(async () => {
    const result = await api("/city/plans/" + id + "/log");
    const log = byId("route-log");
    log.replaceChildren();
    for (const step of result.steps) {
      const item = node("li");
      const timing = new Date(step.started_at).toLocaleTimeString("ru");
      item.append(node("strong", step.agent), " · " + timing + " · " + step.summary);
      log.append(item);
    }
    for (const call of result.llm_calls) {
      const item = node("li");
      item.append(node("strong", call.agent), " · " + call.model + " · " + call.status +
        " · " + call.latency_ms + " мс" + (call.tokens == null ? "" : " · " + call.tokens + " токенов"));
      log.append(item);
    }
  }, event.submitter);
};

byId("batch-form").onsubmit = (event) => {
  event.preventDefault();
  const file = event.currentTarget.elements.file.files[0];
  run(async () => {
    if (file.size > 200_000) throw new Error("Файл пакета должен быть не больше 200 КБ.");
    const parsed = JSON.parse(await file.text());
    const payload = Array.isArray(parsed) ? {requests: parsed} : parsed;
    let job = await api("/city/plans/batch", payload);
    while (["queued", "running"].includes(job.state)) {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      job = await api("/city/plans/batch/" + job.id);
    }
    if (job.state !== "complete") throw new Error(job.payload);
    byId("batch-results").replaceChildren(...job.payload.map((plan) => node("li", plan.status === "unsatisfied" ?
      plan.message : plan.city_name + " · " + plan.total + " ¥")));
    await refreshPlans();
    return "Пакет обработан.";
  }, event.submitter);
};

run(refresh);
