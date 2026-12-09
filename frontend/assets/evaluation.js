const byId = (id) => document.getElementById(id);
const form = byId("evaluation-form");
const status = byId("evaluation-status");
const progress = byId("evaluation-progress");
let timer;
const metrics = [
  ["usable", "Выполнимость"], ["within_budget", "В бюджете"], ["hours_verified", "По часам"],
  ["walk_feasible", "Переходы"], ["complete_days", "Полные дни"],
  ["reference_precision", "Точность"], ["reference_recall", "Полнота, %"],
  ["mean_walk_minutes_per_usable_trip", "Пешком, мин"], ["evaluation_time", "Прогон, с"],
  ["llm_successes", "Ответы LLM"], ["llm_failures", "Ошибки LLM"],
];

function node(tag, value = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}

async function api(path, payload) {
  const response = await fetch(path, payload && {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте параметры прогона.");
  return data;
}

function display(job) {
  const active = ["queued", "running"].includes(job.state);
  progress.hidden = !active;
  progress.max = job.completed.total;
  progress.value = job.completed.done;
  status.textContent = active ? `Обработано маршрутов: ${job.completed.done} из ${job.completed.total}` : job.error || "Оценка завершена.";
  byId("evaluation-results").hidden = !job.report;
  if (!job.report) return active;
  const table = node("table");
  const header = table.createTHead().insertRow();
  for (const label of ["Модель", "Режим", "Запросов", ...metrics.map((item) => item[1])]) header.append(node("th", label));
  const body = table.createTBody();
  for (const row of job.report.results) {
    const line = body.insertRow();
    for (const key of ["model", "mode", "sample_size"]) line.insertCell().textContent = row[key];
    for (const [index, [key, label]] of metrics.entries()) {
      const cell = line.insertCell();
      const value = row[key];
      cell.textContent = value == null ? "—" : index < 7 ? (value * 100).toFixed(1) + "%" : value;
      if (key === "reference_recall") {
        const bar = node("meter");
        bar.value = value;
        bar.setAttribute("aria-label", label);
        cell.append(" ", bar);
      }
    }
  }
  byId("evaluation-table").replaceChildren(table);
  return active;
}

async function watch(id) {
  clearTimeout(timer);
  try {
    if (display(await api("/api/v1/evaluate/" + id))) {
      timer = setTimeout(() => watch(id), 1000);
    } else {
      await history();
    }
  } catch (error) {
    status.textContent = error.message;
  }
}

async function history() {
  const entries = await api("/api/v1/evaluate/history");
  const list = byId("evaluation-history");
  list.replaceChildren();
  for (const job of entries) {
    const label = new Date(job.created_at).toLocaleString("ru") + " · " + job.configuration.models.join(", ");
    const item = node("li");
    const control = node("button", label);
    control.className = "nav-link";
    control.onclick = () => watch(job.id);
    item.append(control);
    list.append(item);
  }
  if (!entries.length) list.append(node("li", "Оценок пока нет."));
}

form.onsubmit = async (event) => {
  event.preventDefault();
  const fields = new FormData(form);
  const payload = {models: fields.getAll("model"), modes: fields.getAll("mode"), sizes: fields.getAll("size").map(Number)};
  if (Object.values(payload).some((list) => !list.length)) {
    status.textContent = "Выберите модель, режим и размер выборки.";
    return;
  }
  const trigger = event.submitter;
  trigger.disabled = true;
  trigger.classList.add("is-loading");
  try {
    const job = await api("/api/v1/evaluate/batch", payload);
    await watch(job.id);
  } catch (error) {
    status.textContent = error.message;
  } finally {
    trigger.disabled = false;
    trigger.classList.remove("is-loading");
  }
};

Promise.all([api("/api/v1/city/settings"), history()]).then(([settings]) => {
  const container = byId("evaluation-models");
  container.replaceChildren();
  for (const model of settings.models.filter((item) => item.available !== false)) {
    const label = node("label");
    const input = node("input");
    input.type = "checkbox";
    input.name = "model";
    input.value = model.id;
    input.checked = model.id === "local";
    label.append(input, " ", model.title || model.name);
    container.append(label);
  }
  form.querySelector("button").disabled = false;
}).catch((error) => { status.textContent = error.message; });
