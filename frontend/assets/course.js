const byId = (id) => document.getElementById(id);
const status = byId("course-status");
const queue = byId("review-queue");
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

async function loadQueue() {
  const entries = await api("/hitl");
  queue.replaceChildren();
  if (!entries.length) queue.append(node("p", "Нет маршрутов на проверке."));
  for (const {id, payload} of entries) {
    if (!id) {
      const summary = node("div");
      summary.className = "review-item";
      summary.append(node("h3", payload.city), node("p", `Предложено остановок: ${payload.stop_count}.`));
      queue.append(summary);
      continue;
    }
    const item = node("form");
    item.className = "stack review-item";
    item.append(node("h3", payload.city), node("p", payload.assessment || payload.errors.join(". ")));
    const query = node("input");
    query.value = payload.query;
    query.required = true;
    query.maxLength = 1500;
    const places = node("input");
    places.value = payload.places.map((place) => place.id).join(", ");
    for (const [text, field] of [["Запрос", query], ["ID проверенных остановок через запятую", places]]) {
      const label = node("label", text);
      label.append(field);
      item.append(label);
    }
    const list = node("p", payload.places.map((place) => place.name).join(" · "));
    const buttons = node("div");
    for (const [name, value, style] of [["Подтвердить", "approved", "primary"], ["Отклонить", "rejected", "pill"]]) {
      const button = node("button", name);
      button.value = value;
      button.className = style;
      buttons.append(button, " ");
    }
    item.append(list, buttons);
    item.onsubmit = (event) => {
      event.preventDefault();
      const decision = event.submitter.value;
      run(async () => {
        await api("/hitl/" + id, {decision, example: decision === "approved" ? {
          city: payload.city, query: query.value, places: places.value.split(",").map((id) => id.trim()).filter(Boolean),
        } : null});
        await loadQueue();
        return "Решение сохранено.";
      }, event.submitter);
    };
    queue.append(item);
  }
}

async function refresh() {
  let user;
  try { user = await api("/auth/me"); } catch (error) { if (error.status !== 401) throw error; }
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
    await api("/auth/" + event.submitter.value, Object.fromEntries(new FormData(form)));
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
