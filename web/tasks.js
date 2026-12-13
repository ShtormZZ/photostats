/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

const tasksPage = (() => {
  const byId = id => document.getElementById(id);
  const filters = byId("taskFilters");
  const menus = [...filters.querySelectorAll("details")];
  const tagMenu = byId("tagsFilter"), tagSearch = byId("tagSearch"), tagChoices = byId("tagChoices");
  const extraMenu = byId("extraFilter"), extraType = byId("extraType"), extraSearch = byId("extraSearch");
  const extraChoices = byId("extraChoices"), extraMore = byId("extraMore");
  const download = byId("downloadPaths"), includeRaw = byId("includeRaw");
  const folderFilter = byId("taskFolderFilter");
  const tags = new Set();
  const ranges = [...filters.querySelectorAll(".sharpness-filter")]
    .map(menu => ({menu, control:createNumericSharpnessRange(menu)}));
  const categories = [
    {key:"rating", menu:byId("ratingFilter"), choices:byId("ratingChoices")},
    {key:"color", menu:byId("colorFilter"), choices:byId("colorChoices")},
    {key:"contrast", menu:byId("contrastFilter"), choices:byId("contrastChoices")},
  ];
  const number = new Intl.NumberFormat();
  let config, configRequest, extraValue = "", extraNext = null, folder = "";
  let tagsRequest, extraRequest, tagsTimer, extraTimer, selectionTimer;
  let activeQuery = "", hasMatches = false;

  async function getJSON(path, params, signal){
    const query = params ? "?" + params : "";
    const response = await fetch(path + query, {signal});
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  function makeCheckbox(key, item, checked = false){
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.name = key;
    input.value = item.k;
    input.checked = checked;
    label.append(input);
    if (item.c){
      const swatch = document.createElement("span");
      swatch.className = "task-swatch";
      swatch.style.background = item.c;
      label.append(swatch);
    }
    label.append(item.l);
    return label;
  }

  function showFilterSelection(menu, text = ""){
    const selection = menu.querySelector(".filter-selected");
    selection.textContent = text;
    selection.hidden = !text;
  }

  function appendFilters(){
    const params = new URLSearchParams();
    for (const group of categories){
      const checked = [...group.choices.querySelectorAll("input:checked")];
      for (const input of checked) params.append(group.key, input.value);
      showFilterSelection(group.menu, checked.map(input => input.parentElement.textContent).join(", "));
    }
    for (const tag of tags) params.append("tag", tag);
    showFilterSelection(tagMenu, [...tags].join(", "));
    for (const {menu, control} of ranges){
      const range = control.selection();
      showFilterSelection(menu, range?.label);
      if (range){
        params.set(menu.dataset.key + "_min", range.min);
        params.set(menu.dataset.key + "_max", range.max);
      }
    }
    if (extraType.value && extraValue){
      params.set("extra_type", extraType.value);
      params.set("extra_value", extraValue);
    }
    if (folder) params.set("folder", folder);
    return params;
  }

  function showDownload(enabled){
    download.setAttribute("aria-disabled", String(!enabled));
    if (!enabled){
      download.removeAttribute("href");
      return;
    }
    const params = new URLSearchParams(activeQuery);
    if (includeRaw.checked) params.set("include_raw", "1");
    download.href = "/api/tasks/export/paths?" + params;
  }

  function refreshSelection(){
    clearTimeout(selectionTimer);
    if (!config || state.held || state.page !== "tasks") return;
    state.files = config.files;
    return reloadSelection();
  }

  function applyFilters(){
    activeQuery = appendFilters().toString();
    hasMatches = false;
    showDownload(false);
    clearTimeout(selectionTimer);
    if (state.page === "tasks"){
      clearSelectionResults();
      selectionExport();
      selectionTimer = setTimeout(refreshSelection, 130);
    }
    if (extraMenu.open) queueExtraOptions();
  }

  function setFolder(path, toggle){
    folder = toggle && folder === path ? "" : path;
    folderFilter.hidden = !folder;
    folderFilter.textContent = folder ? "Folder: " + folder + " ×" : "";
    folderFilter.title = folder ? "Clear folder filter" : "";
    applyFilters();
  }

  function queueTags(){
    clearTimeout(tagsTimer);
    tagsRequest?.abort();
    tagsTimer = setTimeout(loadTags, 120);
  }

  async function loadTags(){
    const controller = tagsRequest = new AbortController();
    const status = byId("tagStatus");
    status.textContent = "Loading tags…";
    const query = tagSearch.value.trim();
    const params = new URLSearchParams({limit:30, q:query});
    try {
      const {items} = await getJSON("/api/tags", params, controller.signal);
      if (controller.signal.aborted) return;
      const matches = new Set(items.map(item => item.tag));
      tagChoices.replaceChildren();
      for (const tag of [...tags].filter(tag => !matches.has(tag)).concat([...matches])){
        tagChoices.append(makeCheckbox("tag", {k:tag, l:tag}, tags.has(tag)));
      }
      status.textContent = matches.size ? (matches.size === 30 ? "Search for more tags." : "") : "No matching tags.";
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = "Could not load tags. Search or reopen to retry.";
    }
  }

  function selectExtra(value, label){
    extraValue = value;
    showFilterSelection(extraMenu, value ? label : "");
  }

  function extraChoice(value, label, count){
    const choice = document.createElement("button");
    choice.type = "button";
    choice.className = "task-choice";
    choice.textContent = count === undefined ? label : label + " · " + number.format(count);
    choice.setAttribute("aria-pressed", String(value === extraValue));
    choice.onclick = () => {
      selectExtra(value, label);
      extraMenu.open = false;
      extraMenu.querySelector("summary").focus();
      applyFilters();
    };
    return choice;
  }

  function queueExtraOptions(){
    clearTimeout(extraTimer);
    extraRequest?.abort();
    extraTimer = setTimeout(() => loadExtraOptions(0), 120);
  }

  async function loadExtraOptions(offset){
    if (!extraType.value) return;
    const controller = extraRequest = new AbortController();
    const params = new URLSearchParams(activeQuery);
    params.set("field", extraType.value);
    params.set("q", extraSearch.value.trim());
    params.set("offset", offset);
    const status = byId("extraStatus");
    status.textContent = "Loading options…";
    if (!offset) extraChoices.replaceChildren(extraChoice("", "Any value"));
    extraMore.hidden = true;
    try {
      const {items, next} = await getJSON("/api/tasks/options", params, controller.signal);
      if (controller.signal.aborted) return;
      for (const item of items) extraChoices.append(extraChoice(item.k, item.l, item.n));
      extraNext = next;
      status.textContent = !offset && !items.length ? "No matching options." : "";
      extraMore.textContent = "More";
      extraMore.hidden = next === null;
    } catch (error) {
      if (controller.signal.aborted) return;
      status.textContent = "Could not load options.";
      extraNext = offset;
      extraMore.textContent = "Try again";
      extraMore.hidden = false;
    }
  }

  for (const menu of menus){
    menu.addEventListener("toggle", () => {
      if (!menu.open) return;
      for (const other of menus) if (other !== menu) other.open = false;
      if (menu === tagMenu) queueTags();
      if (menu === extraMenu) queueExtraOptions();
    });
    menu.addEventListener("keydown", event => {
      if (event.key !== "Escape" || !menu.open) return;
      menu.open = false;
      menu.querySelector("summary").focus();
    });
  }
  document.addEventListener("pointerdown", event => {
    for (const menu of menus) if (!menu.contains(event.target)) menu.open = false;
  });

  for (const {menu} of ranges) menu.addEventListener("input", applyFilters);

  tagSearch.oninput = queueTags;
  extraSearch.oninput = queueExtraOptions;
  extraMore.onclick = () => loadExtraOptions(extraNext);
  includeRaw.onchange = () => showDownload(hasMatches);
  folderFilter.onclick = () => setFolder("");
  filters.onsubmit = event => event.preventDefault();
  filters.onchange = event => {
    const input = event.target;
    if (input === extraType){
      extraRequest?.abort();
      clearTimeout(extraTimer);
      extraMenu.open = false;
      extraMenu.hidden = !extraType.value;
      extraChoices.replaceChildren();
      extraSearch.value = "";
      selectExtra("", "Any value");
    } else if (input.name === "tag"){
      if (input.checked && tags.size >= 100){
        input.checked = false;
        byId("tagStatus").textContent = "Choose up to 100 tags.";
        return;
      }
      if (input.checked) tags.add(input.value);
      else tags.delete(input.value);
    } else if (input.type !== "checkbox") return;
    applyFilters();
  };

  byId("resetFilters").onclick = () => {
    filters.reset();
    menus.forEach(menu => { menu.open = false; });
    extraRequest?.abort();
    clearTimeout(extraTimer);
    tags.clear();
    tagChoices.replaceChildren();
    extraMenu.hidden = true;
    selectExtra("", "Any value");
    for (const {control} of ranges) control.sync(config.sharpness, config.sharpness_range);
    setFolder("");
  };
  async function start(){
    filters.inert = true;
    byId("taskLoadStatus").hidden = true;
    try {
      config = await getJSON("/api/tasks/filters");
      [config.ratings, config.colors, config.contrast].forEach((items, index) => {
        const {key, choices} = categories[index];
        choices.replaceChildren(...items.map(item => makeCheckbox(key, item)));
      });
      for (const {control} of ranges) control.sync(config.sharpness, config.sharpness_range);
      filters.inert = false;
      refreshSelection();
    } catch (error) {
      config = null;
      byId("taskError").textContent = "Could not load filters.";
      byId("taskLoadStatus").hidden = false;
    } finally {
      configRequest = null;
    }
  }

  function enter(){
    if (config) refreshSelection();
    else configRequest ??= start();
  }

  byId("taskRetry").onclick = enter;

  return {
    enter, refreshSelection, setFolder,
    params: () => new URLSearchParams(activeQuery),
    matches: total => {
      hasMatches = total > 0;
      showDownload(hasMatches);
    },
  };
})();
