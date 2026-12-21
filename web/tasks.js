/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

const tasksPage = (() => {
  const byId = id => document.getElementById(id);
  const filters = byId("taskFilters");
  const taskType = byId("taskType"), targetMenu = byId("taskTagMenu"), targetSearch = byId("taskTagSearch");
  const useTag = byId("useTaskTag"), tagRule = byId("taskTagRule");
  const run = byId("runTagTask"), undo = byId("undoTagTask"), previewText = byId("taskTagPreview");
  const menus = [...filters.querySelectorAll("details"), targetMenu];
  const tagMenu = byId("tagsFilter"), tagSearch = byId("tagSearch"), tagChoices = byId("tagChoices");
  const untagged = byId("taskUntagged");
  const optionFilters = ["time", "extra"].map(createOptionFilter);
  const download = byId("downloadPaths"), includeRaw = byId("includeRaw");
  const folderFilter = byId("taskFolderFilter");
  const tags = new Set();
  const ranges = [...filters.querySelectorAll(".sharpness-filter")]
    .map(menu => ({menu, control:createNumericSharpnessRange(menu)}));
  const categories = [
    {key:"rating", items:"ratings", menu:byId("ratingFilter"), choices:byId("ratingChoices")},
    {key:"color", items:"colors", menu:byId("colorFilter"), choices:byId("colorChoices")},
    {key:"color_center", items:"colors", menu:byId("colorCenterFilter"), choices:byId("colorCenterChoices")},
    {key:"focus", items:"focus", menu:byId("focusFilter"), choices:byId("focusChoices")},
    {key:"contrast", items:"contrast", menu:byId("contrastFilter"), choices:byId("contrastChoices")},
  ];
  const number = new Intl.NumberFormat();
  let config, configRequest, folder = "";
  let tagsRequest, tagsTimer, selectionTimer;
  let activeQuery = "", hasMatches = false;
  let targetTag = "", preview, previewRequest, lastChange, saving = false;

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
    if (untagged.checked) params.append("tag", NONE);
    for (const tag of tags) params.append("tag", tag);
    showFilterSelection(tagMenu, (untagged.checked ? ["No tags", ...tags] : [...tags]).join(", "));
    for (const {menu, control} of ranges){
      const range = control.selection();
      showFilterSelection(menu, range?.label);
      if (range){
        params.set(menu.dataset.key + "_min", range.min);
        params.set(menu.dataset.key + "_max", range.max);
      }
    }
    for (const group of optionFilters) group.append(params);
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
    previewTagTask();
    clearTimeout(selectionTimer);
    if (state.page === "tasks"){
      clearSelectionResults();
      selectionExport();
      selectionTimer = setTimeout(refreshSelection, 130);
    }
    for (const group of optionFilters) group.refresh();
  }

  function setFolder(path, toggle){
    folder = toggle && folder === path ? "" : path;
    folderFilter.hidden = !folder;
    folderFilter.textContent = folder ? "Folder: " + folder + " ×" : "";
    folderFilter.title = folder ? "Clear folder filter" : "";
    applyFilters();
  }

  function queueTags(menu){
    clearTimeout(tagsTimer);
    tagsRequest?.abort();
    if (menu === targetMenu) byId("taskTagChoices").replaceChildren();
    tagsTimer = setTimeout(() => loadTags(menu), 120);
  }

  function taskChoice(label, selected, choose){
    const button = document.createElement("button");
    button.type = "button";
    button.className = "task-choice";
    button.textContent = label;
    button.setAttribute("aria-pressed", String(selected));
    button.onclick = choose;
    return button;
  }

  function setTargetTag(tag){
    targetTag = tag;
    targetSearch.value = tagRule.textContent = "";
    useTag.disabled = true;
    byId("taskTagChoices").replaceChildren();
    showFilterSelection(targetMenu, tag);
    targetMenu.open = false;
    if (tag) targetMenu.querySelector("summary").focus();
    previewTagTask();
  }

  async function loadTags(menu){
    const controller = tagsRequest = new AbortController();
    const target = menu === targetMenu;
    const status = byId(target ? "taskTagStatus" : "tagStatus");
    const choices = target ? byId("taskTagChoices") : tagChoices;
    status.textContent = "Loading tags…";
    const query = (target ? targetSearch : tagSearch).value.trim();
    const params = new URLSearchParams({limit:30, q:query});
    try {
      const {items} = await getJSON("/api/tags", params, controller.signal);
      if (controller.signal.aborted) return;
      const matches = new Set(items.map(item => item.tag));
      choices.replaceChildren();
      if (target){
        for (const tag of matches){
          choices.append(taskChoice(tag, tag === targetTag, () => setTargetTag(tag)));
        }
      } else {
        for (const tag of [...tags].filter(tag => !matches.has(tag)).concat([...matches])){
          choices.append(makeCheckbox("tag", {k:tag, l:tag}, tags.has(tag)));
        }
      }
      status.textContent = matches.size ? (matches.size === 30 ? "Search for more tags." : "") : "No matching tags.";
      if (target && taskType.value === "add" && !matches.size)
        status.textContent = query ? "" : "Type a new tag to get started.";
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = "Could not load tags. Search or reopen to retry.";
    }
  }

  taskType.onchange = () => {
    const exporting = taskType.value === "export";
    for (const el of [includeRaw.parentElement, download, byId("taskExportHint"), document.querySelector(".task-help")])
      el.hidden = !exporting;
    byId("taskTagControls").hidden = exporting;
    useTag.hidden = taskType.value !== "add";
    targetSearch.placeholder = useTag.hidden ? "Search existing tags" : "Search or type a new tag";
    targetSearch.setAttribute("aria-label", targetSearch.placeholder);
    setTargetTag("");
  };

  function skipped(data){
    return data.full ? " " + number.format(data.full) + " skipped at the " + data.max_tags + "-tag limit." : "";
  }

  async function previewTagTask(){
    previewRequest?.abort();
    preview = null;
    run.disabled = true;
    previewText.textContent = "";
    if (taskType.value === "export" || saving || !targetTag) return;
    if (!hasMatches){
      previewText.textContent = "No matching photos.";
      return;
    }
    const params = new URLSearchParams(activeQuery);
    params.set("operation", taskType.value);
    params.set("target_tag", targetTag);
    const url = "/api/tasks/tags?" + params;
    const controller = previewRequest = new AbortController();
    previewText.textContent = "Checking photos…";
    try {
      const data = await requestJSON(url, {signal:controller.signal});
      if (controller.signal.aborted) return;
      preview = {...data, url};
      showFilterSelection(targetMenu, data.tag);
      const photos = data.matched === 1 ? "photo" : "photos";
      const scope = activeQuery ? "matching " + photos : photos + " in the entire archive";
      previewText.textContent = number.format(data.changed) + " of " + number.format(data.matched) +
        " " + scope + " will change." + skipped(data);
      run.disabled = !data.changed;
    } catch (error){
      if (!controller.signal.aborted) previewText.textContent = requestMessage(error, "Could not check photos.");
    }
  }

  function showTagResult(data, undone = false){
    lastChange = undone ? null : data;
    const verb = data.operation === "add" ? "Added" : "Removed";
    byId("taskTagMessage").textContent = (undone ? "Undone. " : "") + verb + " “" + data.tag + "” " +
      (data.operation === "add" ? "to " : "from ") + number.format(data.changed) +
      (data.changed === 1 ? " photo." : " photos.") + skipped(data);
    byId("taskTagResult").hidden = false;
    undo.hidden = !lastChange;
  }

  async function saveTagTask(undoing){
    const errorBox = byId("taskTagError");
    errorBox.hidden = true;
    if (saving || (undoing ? !lastChange : !preview?.changed)) return;
    if (bulkTagSave || [...photoSaves.values()].some(fields => fields.has("tags"))){
      errorBox.textContent = "Tags are still being saved. Try again shortly.";
      errorBox.hidden = false;
      return;
    }
    const plan = preview;
    const url = undoing ? "/api/tasks/tags/undo" : plan.url;
    const body = new URLSearchParams(undoing ? {token:lastChange.token} : {revision:plan.revision});
    saving = true;
    taskType.disabled = run.disabled = undo.disabled = targetMenu.inert = true;
    previewRequest?.abort();
    (undoing ? undo : run).textContent = undoing ? "Undoing…" : "Running…";
    const task = postJSON(url, body);
    bulkTagSave = {all:true, task};
    syncBulkTagEditors();
    try {
      const data = await task;
      if (data.changed){
        showTagResult(undoing ? data : {...plan, ...data}, undoing);
        // The last occurrence of a tag may just have been removed.
        setTargetTag("");
        bulkTagVersion++;
        photoSelectionVersion++;
        state.statsLoaded = false;
        if (photoTimeline.started) photoTimeline.tagsChanged = true;
        if (state.page === "timeline") resetPhotoTimeline(false);
        else if (state.page === "statistics" || state.page === "indepth") load();
        if (tagMenu.open) queueTags(tagMenu);
        for (const group of optionFilters) group.refresh();
      }
    } catch (error){
      if (undoing && error.data && Object.hasOwn(error.data, "undo")){
        if (error.data.undo) showTagResult(error.data.undo);
        else {
          lastChange = null;
          undo.hidden = true;
        }
      }
      errorBox.textContent = error instanceof HttpError && error.status < 500 ? error.message :
        "Could not confirm the result. Check the selection before retrying.";
      errorBox.hidden = false;
    } finally {
      bulkTagSave = null;
      syncBulkTagEditors();
      saving = false;
      taskType.disabled = undo.disabled = targetMenu.inert = false;
      undo.textContent = "Undo";
      run.textContent = "Run task";
      refreshSelection();
    }
  }

  run.onclick = () => saveTagTask(false);
  undo.onclick = () => saveTagTask(true);

  function createOptionFilter(name){
    const type = byId(name + "Type"), menu = byId(name + "Filter"), search = byId(name + "Search");
    const choices = byId(name + "Choices"), more = byId(name + "More"), status = byId(name + "Status");
    let value = "", request, timer;

    function choice(key, label, count){
      const text = count === undefined ? label : label + " · " + number.format(count);
      return taskChoice(text, key === value, () => {
        value = key;
        showFilterSelection(menu, value ? label : "");
        menu.open = false;
        menu.querySelector("summary").focus();
        applyFilters();
      });
    }

    function cancel(){
      clearTimeout(timer);
      request?.abort();
    }

    function refresh(){
      cancel();
      if (!menu.open || !type.value) return;
      choices.replaceChildren(choice("", "Any value"));
      more.hidden = true;
      status.textContent = "Loading options…";
      timer = setTimeout(() => loadOptions(0), 120);
    }

    async function loadOptions(offset){
      const controller = request = new AbortController();
      const params = new URLSearchParams(activeQuery);
      params.set("field", type.value);
      params.set("q", search.value.trim());
      params.set("offset", offset);
      status.textContent = "Loading options…";
      more.hidden = true;
      try {
        const {items, next} = await getJSON("/api/tasks/options", params, controller.signal);
        if (controller.signal.aborted) return;
        for (const item of items) choices.append(choice(item.k, item.l, item.n));
        status.textContent = !offset && !items.length ? "No matching options." : "";
        more.textContent = "More";
        more.hidden = next === null;
        more.onclick = () => loadOptions(next);
      } catch (error) {
        if (controller.signal.aborted) return;
        status.textContent = "Could not load options.";
        more.textContent = "Try again";
        more.hidden = false;
        more.onclick = () => loadOptions(offset);
      }
    }

    function reset(){
      cancel();
      menu.open = false;
      menu.hidden = !type.value;
      choices.replaceChildren();
      search.value = value = "";
      showFilterSelection(menu);
    }

    search.oninput = refresh;
    menu.addEventListener("toggle", refresh);
    type.onchange = () => {
      reset();
      applyFilters();
      menu.open = !!type.value;
    };
    return {reset, refresh, append(params){
      if (!value) return;
      params.set(name + "_type", type.value);
      params.set(name + "_value", value);
    }};
  }

  for (const menu of menus){
    menu.addEventListener("toggle", () => {
      if (!menu.open) return;
      for (const other of menus) if (other !== menu) other.open = false;
      if (menu === tagMenu || menu === targetMenu) queueTags(menu);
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

  tagSearch.oninput = () => queueTags(tagMenu);
  targetSearch.oninput = () => {
    if (targetTag){
      targetTag = "";
      showFilterSelection(targetMenu);
      previewTagTask();
    }
    const tag = tagClean(targetSearch.value);
    const error = tagError(tag);
    useTag.disabled = !!error;
    tagRule.textContent = !useTag.hidden && tag ? error : "";
    queueTags(targetMenu);
  };
  useTag.onclick = () => setTargetTag(tagClean(targetSearch.value));
  targetSearch.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing && !useTag.hidden){
      event.preventDefault();
      useTag.click();
    }
  };
  includeRaw.onchange = () => showDownload(hasMatches);
  folderFilter.onclick = () => setFolder("");
  filters.onsubmit = event => event.preventDefault();
  filters.onchange = event => {
    const input = event.target;
    if (input.name === "tag"){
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
    for (const group of optionFilters) group.reset();
    tags.clear();
    tagChoices.replaceChildren();
    for (const {control} of ranges) control.sync(config.sharpness, config.sharpness_range);
    setFolder("");
  };
  async function start(){
    filters.inert = true;
    byId("taskLoadStatus").hidden = true;
    try {
      config = await getJSON("/api/tasks/filters");
      if (config.undo) showTagResult(config.undo);
      for (const {key, choices, items} of categories)
        choices.replaceChildren(...config[items].map(item => makeCheckbox(key, item)));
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
      previewTagTask();
    },
  };
})();
