const profiles = byId("connected-models");
const profileForm = byId("model-profile");
const preferencesForm = byId("city-settings-form");
const modelStatus = byId("model-status");
const modelOptions = byId("provider-models");
let connectedModels = [];
let editing = null;
let working = false;

const providerNames = {
  local: "Локальные правила", deepseek: "DeepSeek API", compatible: "OpenAI-совместимый API",
  custom: "OpenAI-совместимый API", ollama: "Ollama", huggingface: "Hugging Face",
};

const modeHelp = {
  "+agents": "Обычный режим. Ищет места и похожие маршруты, затем проверяет план и при необходимости предлагает замены.",
  baseline: "Контрольный режим. Берёт места в порядке каталога и проверяет, что они помещаются в расписание.",
  "+dict": "Подбирает места по названиям и словам в каталоге. Подходит для сравнения с гибридным поиском.",
  "+rag": "Объединяет поиск по словам и векторное сходство, учитывает похожие маршруты и проверяет ограничения.",
  "+ensemble": "Объединяет кандидатов гибридного поиска и справочника, затем запускает проверку агентами.",
};

function loadModelSettings(data) {
  connectedModels = data.models;
  model = data.default_model;
  mode = data.mode || "+agents";
  modeSelect.value = mode;
  byId("mode-description").textContent = modeHelp[mode];
  renderModels();
}

function renderModels() {
  const active = connectedModels.find((entry) => entry.id === model);
  byId("active-model-label").textContent = active ? "Модель · " + active.name : "";
  profiles.replaceChildren();
  for (const entry of connectedModels) {
    const card = node("article", "", "model-card");
    const main = node("div", "", "model-card-info");
    main.append(node("strong", entry.name), node("small", providerNames[entry.provider] || entry.provider));
    if (entry.base_url) main.append(node("span", entry.model_name + " · " + entry.base_url, "muted"));
    const lastCheck = entry.check;
    const summary = lastCheck ? (lastCheck.status === "ready" ? "На связи" : "Ошибка проверки") +
      " · " + lastCheck.latency_ms + " мс" : entry.provider === "local" ? "Доступна локально" : "Подключена на сервере · проверку ещё не запускали";
    main.append(node("span", summary, lastCheck?.status === "error" ? "city-error model-check-result" : "model-check-result muted"));
    if (lastCheck) {
      const checked = node("small", lastCheck.detail + " " + new Date(lastCheck.checked_at).toLocaleString("ru-RU"));
      main.append(checked);
    }
    const controls = node("div", "", "model-controls");
    if (entry.id === model) {
      controls.append(node("span", "Активная", "model-active"));
    } else {
      controls.append(button("Выбрать", () => withModelAction(async () => {
        await api("preferences", { model: entry.id, mode });
        model = entry.id;
        return "Активная модель · " + entry.name;
      })));
    }
    if (entry.provider !== "local") {
      controls.append(button("Проверить", () => withModelAction(async () => {
        entry.check = await api("models/check", { model: entry.id });
        return entry.check.detail;
      }, "Отправляем пробный запрос…")));
    }
    if (entry.tunable) controls.append(button(entry.custom ? "Изменить" : "Параметры", () => editProfile(entry)));
    if (entry.custom) {
      controls.append(button("Отключить", () => withModelAction(async () => {
        await api("models/" + encodeURIComponent(entry.id), undefined, "DELETE");
        if (editing?.id === entry.id) resetProfile();
        loadModelSettings(await api("settings"));
        return "Подключение удалено.";
      })));
    }
    for (const control of controls.querySelectorAll("button")) control.disabled = working;
    card.append(main, controls);
    profiles.append(card);
  }
}

async function restoreModelSettings(data) {
  if (!data.preferences_saved) {
    const previousModel = localStorage.getItem("tripai-model");
    const previousMode = localStorage.getItem("tripai-mode");
    if (data.models.some((entry) => entry.id === previousModel) || modeHelp[previousMode]) {
      const selected = data.models.some((entry) => entry.id === previousModel) ? previousModel : data.default_model;
      const next = modeHelp[previousMode] ? previousMode : data.mode;
      try {
        await api("preferences", { model: selected, mode: next });
        data = { ...data, default_model: selected, mode: next };
      } catch {
        // Settings can still open when the old selection cannot be restored.
      }
    }
  }
  loadModelSettings(data);
}

async function withModelAction(action, waiting = "Сохраняем настройки…") {
  if (working) return;
  working = true;
  modelStatus.textContent = waiting;
  modelStatus.classList.remove("city-error");
  renderModels();
  for (const control of settings.querySelectorAll('form button')) control.disabled = true;
  try {
    modelStatus.textContent = await action();
  } catch (error) {
    modelStatus.textContent = error.message;
    modelStatus.classList.add("city-error");
  } finally {
    working = false;
    renderModels();
    for (const control of settings.querySelectorAll('form button')) control.disabled = false;
  }
}

function resetProfile() {
  editing = null;
  profileForm.reset();
  byId("model-profile-title").textContent = "Подключить модель";
  byId("model-profile-submit").textContent = "Проверить и подключить";
  byId("model-profile-cancel").hidden = true;
  byId("model-endpoint").hidden = false;
  profileForm.elements.name.required = true;
  profileForm.elements.base_url.required = true;
  profileForm.elements.api_key.placeholder = "Ключ провайдера";
  byId("model-parameters").open = false;
  modelOptions.replaceChildren();
}

function editProfile(entry) {
  resetProfile();
  editing = entry;
  byId("model-profile-title").textContent = entry.name + " · настройки";
  byId("model-profile-submit").textContent = "Проверить и сохранить";
  byId("model-profile-cancel").hidden = false;
  byId("model-endpoint").hidden = !entry.custom;
  profileForm.elements.name.required = entry.custom;
  profileForm.elements.base_url.required = entry.custom;
  profileForm.elements.base_url.value = entry.base_url;
  profileForm.elements.name.value = entry.model_name;
  profileForm.elements.title.value = entry.name;
  profileForm.elements.api_key.placeholder = entry.has_key ? "Пустое поле сохраняет текущий ключ" : "Ключ провайдера";
  for (const [key, value] of Object.entries(entry.parameters)) {
    if (key === "json_mode") profileForm.elements[key].checked = value;
    else profileForm.elements[key].value = value ?? "";
  }
  byId("model-parameters").open = true;
  profileForm.scrollIntoView({ block: "nearest" });
  profileForm.elements[entry.custom ? "name" : "temperature"].focus();
}

function endpointValues(fields) {
  const key = fields.api_key.trim();
  return { base_url: fields.base_url, ...(key ? { api_key: key } : {}) };
}

byId("discover-models").onclick = () => withModelAction(async () => {
  const fields = Object.fromEntries(new FormData(profileForm));
  const data = await api("models/discover", endpointValues(fields));
  modelOptions.replaceChildren(...data.models.map((id) => new Option(id, id)));
  profileForm.elements.name.focus();
  if (data.models.length === 1) profileForm.elements.name.value = data.models[0];
  return data.models.length ? "Получено моделей: " + data.models.length + ". Введи или выбери идентификатор в поле модели."
    : "Провайдер вернул пустой список. Идентификатор можно ввести вручную.";
}, "Запрашиваем список моделей…");

profileForm.addEventListener("submit", (event) => {
  event.preventDefault();
  withModelAction(async () => {
    const fields = Object.fromEntries(new FormData(profileForm));
    const parameters = {
      temperature: fields.temperature === "" ? null : Number(fields.temperature),
      top_p: fields.top_p === "" ? null : Number(fields.top_p),
      max_tokens: Number(fields.max_tokens), timeout: Number(fields.timeout),
      token_limit_field: fields.token_limit_field, json_mode: profileForm.elements.json_mode.checked,
    };
    let entry;
    if (editing && !editing.custom) {
      entry = await api("models/tune", { model: editing.id, parameters });
    } else {
      const payload = { ...endpointValues(fields), name: fields.name, title: fields.title, ...parameters };
      entry = editing ? await api("models/" + encodeURIComponent(editing.id), payload, "PUT") : await api("models", payload);
      if (!editing) await api("preferences", { model: entry.id, mode });
    }
    resetProfile();
    loadModelSettings(await api("settings"));
    return entry.name + " на связи · " + entry.check.latency_ms + " мс.";
  }, "Проверяем модель пробным запросом…");
});

function settingsTab(experiments) {
  byId("models-panel").hidden = experiments;
  preferencesForm.hidden = !experiments;
  byId("models-tab").setAttribute("aria-selected", String(!experiments));
  byId("experiments-tab").setAttribute("aria-selected", String(experiments));
  if (!working) modelStatus.textContent = "";
}

modeSelect.addEventListener("change", () => { byId("mode-description").textContent = modeHelp[modeSelect.value]; });
preferencesForm.addEventListener("submit", (event) => {
  event.preventDefault();
  withModelAction(async () => {
    await api("preferences", { model, mode: modeSelect.value });
    mode = modeSelect.value;
    return "Режим сохранён.";
  });
});
byId("model-profile-cancel").onclick = resetProfile;
byId("models-tab").onclick = () => settingsTab(false);
byId("experiments-tab").onclick = () => settingsTab(true);
byId("city-settings-open").onclick = async () => {
  settingsTab(false);
  settings.showModal();
  if (!working) {
    try {
      loadModelSettings(await api("settings"));
    } catch (error) {
      modelStatus.textContent = error.message;
    }
  }
};
byId("city-settings-close").onclick = () => {
  profileForm.elements.api_key.value = "";
  settings.close();
};
settings.addEventListener("close", () => { profileForm.elements.api_key.value = ""; });
