/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */

let stripItems = [], stripPhotoQuery;


function renderStrip(items, version, query){
  stripItems = items.map(it => mergePhoto(it, version));
  stripPhotoQuery = query;
  prunePhotos();
  const box = $("strip");
  releaseThumbs(box);
  box.innerHTML = "";
  const deck = stripItems;
  deck.forEach(it => {
    const wrap = document.createElement("div");
    wrap.className = "cellwrap";
    const b = document.createElement("button");
    b.className = "cell";
    b.classList.toggle("has-raw", !!it.has_raw);
    b.innerHTML = '<span class="noimg"></span><span class="cap"></span>';
    b.querySelector(".noimg").textContent = (it.ext || "").toUpperCase();
    b.querySelector(".cap").textContent = (it.taken || "").slice(0, 10);
    b.setAttribute("aria-label", "Open photo " + it.filename);
    photoHover.bind(b, it);
    b.onclick = () => openDetail(it, deck);
    b.appendChild(noteIcon(it));
    b.appendChild(rawBadge(it));
    wrap.appendChild(b);
    wrap.appendChild(ratingControl(it));
    box.appendChild(wrap);
    queueThumb(b, it, 200);
  });
}

/* ---------- selection ---------- */
let listItems = [], listPhotoQuery, listPageRequest;
const selectionPages = new IntersectionObserver(entries => {
  for (const {target, isIntersecting} of entries){
    if (isIntersecting && target.isConnected && state.view === "photos" &&
        (state.page === "statistics" || state.page === "tasks" || state.page === "indepth") && !ctl.selection) target.click();
  }
});

function resetSelectionList(query){
  const box = $("list");
  releaseThumbs(box);
  box.replaceChildren();
  listItems = [];
  listPhotoQuery = query;
  listPageRequest = null;
  lastGroup = null;
  state.listTotal = 0;
  selectionPages.disconnect();
  rowTagResize.disconnect();
  $("sheetFoot").replaceChildren();
  prunePhotos();
}

function act(action, id){
  return postJSON("/api/" + action + "/" + id)
    .catch(e => toast(requestMessage(e, "Could not open the file.")));
}

function rawFileInfo(it, buttonClass = "act"){
  const files = it.has_raw ? it.raw_files || [] : [];
  if (!files.length) return null;
  const box = document.createElement("div"); box.className = "raw-files";
  files.forEach(file => {
    const row = document.createElement("div"); row.className = "raw-file";
    const label = document.createElement("span"); label.className = "raw-file-label";
    label.textContent = "RAW file";
    const path = document.createElement("div"); path.className = "raw-path";
    path.textContent = file.path; path.title = file.path;
    row.append(label, path);
    if (state.files){
      const button = document.createElement("button"); button.className = buttonClass + " raw-reveal";
      button.textContent = "Show RAW in Explorer";
      button.onclick = () => act("reveal-raw/" + it.id, file.id);
      row.appendChild(button);
    }
    box.appendChild(row);
  });
  return box;
}

/* The band names come from the server with the photo, so the card and the
   panels cannot disagree about where "soft" begins. The numbers are there for
   whoever is tuning those bounds by eye. */
function sharpText(it){
  return "centre " + it.sharp_center_l + " (" + Math.round(it.sharp_center) + ")" +
    "  ·  edges " + it.sharp_edge_l + " (" + Math.round(it.sharp_edge) + ")" +
    (it.focus ? "  ·  " + it.focus : "");
}

function duplicateGroupControl(photo){
  const group = document.createElement("div"); group.className = "duplicate-group";
  const status = document.createElement("div"); status.setAttribute("role", "status");
  const paths = document.createElement("div"); paths.className = "duplicate-paths";
  const button = document.createElement("button"); button.className = "act2 duplicate-group-toggle";
  button.textContent = "Show duplicate group";
  const members = [];
  group.append(status, paths, button);
  button.onclick = async () => {
    button.disabled = true;
    status.textContent = "Loading duplicate group…";
    try {
      const query = new URLSearchParams({sort:"folder", offset:members.length});
      const {data, version} = await ask("duplicate-group-" + photo.id, "/api/photos/" + photo.id + "/duplicates?" + query, true);
      if (!group.isConnected) return;
      if (data.total < 2){
        paths.replaceChildren();
        members.length = 0;
        status.textContent = "No other copies are currently in the catalogue.";
        button.textContent = "Show duplicate group";
        return;
      }
      for (const record of data.items){
        const index = members.length;
        members.push({record, version});
        const copy = document.createElement("button"); copy.className = "act2";
        copy.textContent = record.path + (record.id === photo.id ? " (this file)" : "");
        copy.onclick = () => {
          const deck = members.map(({record, version}) => mergePhoto(record, version));
          openDetail(deck[index], deck);
        };
        paths.appendChild(copy);
      }
      status.textContent = nf(data.total) + " matching files in the catalogue.";
      button.textContent = "Show more files";
      button.hidden = members.length >= data.total;
    } catch (error){
      if (group.isConnected && error.name !== "AbortError"){
        status.textContent = error.status === 404
          ? "Restart the PhotoArchiveMax server to load duplicate groups, then try again."
          : requestMessage(error, "Could not load the duplicate group.");
      }
    } finally {
      button.disabled = false;
    }
  };
  return group;
}

/* The summary under a row. Expanded rows do not close one another: that way
   several frames can be laid out side by side and compared without losing your
   place in the list. */
function expandRow(row, it){
  photoHover.hide();
  const next = row.nextElementSibling;
  if (next && next.classList.contains("lexp")){   // clicking again collapses it
    removeThumbTree(next);
    row.classList.remove("open");
    return;
  }
  const box = document.createElement("div");
  box.className = "lexp";
  box.innerHTML =
    '<button class="pic"><span class="noimg"></span></button>' +
    '<div class="info"><div class="facts"></div><div class="path"></div>' +
    '<div class="tagline"></div><div class="acts2"></div></div>';

  const pic = box.querySelector(".pic");
  pic.querySelector(".noimg").textContent = it.ext.toUpperCase();
  pic.setAttribute("aria-label", "Open photo " + it.filename);
  photoHover.bind(pic, it);
  pic.onclick = () => openDetail(it);
  const path = box.querySelector(".path");
  path.textContent = it.path;
  path.title = it.path;
  const rawInfo = rawFileInfo(it, "act2");
  if (rawInfo) path.after(rawInfo);

  const facts = box.querySelector(".facts");
  const line = (text, hex) => {
    if (!text) return;
    const d = document.createElement("div");
    if (hex){
      const sw = document.createElement("i");
      sw.className = "sw";
      sw.style.background = hex;
      d.appendChild(sw);
    }
    d.appendChild(document.createTextNode(text));
    facts.appendChild(d);
  };

  const fl = selectionFocal(it);
  line(it.taken + (it.date_src === "file" ? "  (file date)" : ""));
  if (it.has_raw) line("RAW file available");
  line([it.camera, it.lens].filter(Boolean).join("  ·  ") || "camera not specified");
  line([fl ? Math.round(fl) + " mm" : null,
        it.fnumber ? "f/" + it.fnumber : null,
        it.shutter,
        it.iso ? "ISO " + it.iso : null].filter(Boolean).join("  ·  "));
  if (it.color){
    const mixed = it.color_share && it.color_share < state.mixedMax;
    line((mixed ? "mixed, most often " + it.color : it.color) +
         (it.color_share ? ", " + Math.round(it.color_share * 100) + "% of frame" : ""),
         it.color_hex);
  }
  if (it.color_center){
    const cmix = it.color_center_share && it.color_center_share < state.mixedMax;
    line("centre: " + (cmix ? "mixed, most often " + it.color_center
                            : it.color_center) +
         (it.color_center_share
            ? ", " + Math.round(it.color_center_share * 100) + "%" : ""),
         it.color_center_hex);
  }
  if (it.brightness !== null && it.brightness !== undefined)
    line("brightness " + Math.round(it.brightness * 100) + "%  ·  contrast " +
         it.contrast.toFixed(2));
  if (it.sharp_center !== null && it.sharp_center !== undefined)
    line("sharpness: " + sharpText(it));
  line((it.width && it.height ? it.width + "×" + it.height + "  ·  " : "") +
       (it.size / 1048576).toFixed(1) + " MB  ·  " + nf(it.size) + " bytes");
  if (it.dup_n > 1){
    line(it.dup_n + " matching files in the catalogue.");
    facts.after(duplicateGroupControl(it));
  }

  box.querySelector(".tagline").appendChild(tagControl(it));

  const acts = box.querySelector(".acts2");
  acts.appendChild(ratingControl(it));
  [state.files && ["show in explorer", () => act("reveal", it.id)],
   state.files && ["open file", () => act("open", it.id)],
   ["whole folder", () => filterSelectionFolder(it.folder)],
   ["large", () => openDetail(it)]
  ].filter(Boolean).forEach(([label, fn]) => {
    const b = document.createElement("button");
    b.className = "act2";
    b.textContent = label;
    b.onclick = fn;
    acts.appendChild(b);
  });

  row.classList.add("open");
  row.after(box);
  queueThumb(pic, it, 260);
}

let lastGroup = null;

/* The folders of the current selection. With a month or a camera filtered, it is
   more useful to see where those photos live before paging through them one by
   one. */
function renderFolders(data){
  resetSelectionList();
  if (state.page === "tasks") tasksPage.matches(data.total);
  const box = $("list");
  if (!data.items.length){
    box.innerHTML = '<div class="empty">Nothing matches these conditions.</div>';
    $("sheetNote").textContent = "";
    return;
  }
  const activeFolder = selectionParams().get("folder");
  data.items.forEach(it => {
    const b = document.createElement("button");
    b.className = "frow" + (activeFolder === it.folder ? " on" : "");
    b.innerHTML = '<span class="fpath"></span><span class="fspan"></span>' +
                  '<span class="fnum"></span>';
    // direction:rtl clips the path from the left — the tail matters more
    b.querySelector(".fpath").textContent = it.folder ? it.folder + "\u200e" : "Unknown folder";
    b.querySelector(".fpath").title = it.folder;
    const dates = b.querySelector(".fspan");
    const first = it.first?.slice(0, 7), last = it.last?.slice(0, 7);
    dates.textContent = first && first !== last ? first + " — " + last : first || "—";
    dates.title = it.first === it.last ? it.first || "" : it.first + " — " + it.last;
    b.querySelector(".fnum").textContent = nf(it.n);
    b.disabled = !it.folder;
    b.onclick = () => filterSelectionFolder(it.folder, true);
    box.appendChild(b);
  });
  $("sheetNote").textContent = nf(data.total) +
    plural(data.total, " folder", " folders");
}

/* While the list is sorted by sharpness, the last column shows the number it is
   sorted by instead of the focal length — a sort you cannot see is a sort you
   cannot check, and these numbers are what the bands are tuned against. */
const SHARP_SORTS = {
  sharpness: it => it.sharp_center === null || it.sharp_edge === null ? null
    : Math.max(it.sharp_center, it.sharp_edge),
  sharp_center: it => it.sharp_center,
  sharp_edge: it => it.sharp_edge,
};
function sharpSort(){ return SHARP_SORTS[state.sort]; }
function sharpValue(it){
  const v = SHARP_SORTS[state.sort](it);
  return v === undefined ? null : v;
}

function selectionFocal(it){
  const equivalent = state.page === "indepth" ? indepthPage.equivalent() : state.eq;
  return equivalent ? it.focal35 : it.focal;
}

// Measure only multi-tag cells. The title keeps the complete list even if a
// single long name needs an ellipsis. Keep the +N count outside that clipping.
const tagMeasure = document.createElement("canvas").getContext("2d");
const rowTagResize = new ResizeObserver(entries => {
  const style = getComputedStyle(entries[0].target);
  tagMeasure.font = style.fontWeight + " " + style.fontSize + " " + style.fontFamily;
  for (const {target:cell, contentRect:{width}} of entries){
    if (!width) continue;
    const names = cell.title.split(" ");
    let shown = names.length;
    while (shown > 1){
      const text = names.slice(0, shown).join(" ");
      const extra = shown === names.length ? 0 : tagMeasure.measureText("+" + (names.length - shown)).width + 4;
      if (tagMeasure.measureText(text).width + extra <= width) break;
      shown--;
    }
    cell.firstElementChild.textContent = names.slice(0, shown).join(" ");
    const more = cell.lastElementChild;
    more.hidden = shown === names.length;
    more.textContent = more.hidden ? "" : "+" + (names.length - shown);
  }
});

function renderRowTags(cell, photo){
  const names = tagsOf(photo);
  rowTagResize.unobserve(cell);
  const label = document.createElement("span");
  cell.title = label.textContent = names.join(" ");
  cell.replaceChildren(label);
  if (names.length < 2) return;
  const more = document.createElement("span");
  more.className = "tag-more";
  more.hidden = true;
  cell.appendChild(more);
  rowTagResize.observe(cell);
}

function createFileRow(it){
  const b = document.createElement("button");
  b.className = "lrow";
  b.innerHTML = '<span class="c-time"></span><span class="c-name"></span>' +
    '<span class="c-tags"></span>' +
    '<span class="c-cam"></span><span class="c-lens"></span><span class="c-fl"></span>';
  const put = (cls, v) => { const e = b.querySelector(cls); e.textContent = v; e.title = v; };
  const fl = selectionFocal(it);
  put(".c-time", (it.taken || "").slice(0, 16));
  const name = it.filename + (it.dup_n > 1 ? "  ×" + it.dup_n : "");
  const nm = document.createElement("span");
  nm.className = "nm";
  nm.textContent = name;
  photoHover.bind(nm, it);
  b.querySelector(".c-name").append(nm, rawBadge(it), noteIcon(it));
  // The row is a button. Tags are edited in the expanded row or the card.
  const tagCell = b.querySelector(".c-tags");
  tagCell.dataset.pid = it.id;
  renderRowTags(tagCell, it);
  if (state.page === "statistics" && state.filters.dup){
    const group = it.filename.toLowerCase() + "|" + it.size + "|" + it.taken;
    if (lastGroup !== null && group !== lastGroup) b.classList.add("gsep");
    lastGroup = group;
  }
  put(".c-cam", it.camera || "—");
  put(".c-lens", it.lens || "—");
  if (sharpSort()){
    const v = sharpValue(it);
    put(".c-fl", v === null ? "—" : Math.round(v));
  } else {
    put(".c-fl", fl ? Math.round(fl) : "—");
  }
  b.onclick = () => expandRow(b, it);
  return b;
}

function renderList(data, append, version, query){
  const gallery = state.view === "photos", box = $("list");
  const browsing = !append && (state.page === "tasks" || state.page === "indepth") && state.deck === listItems;
  if (!append) resetSelectionList(query);
  box.classList.toggle("show-sharpness", gallery && !!sharpSort());
  if (!gallery){
    $("flHead").textContent = sharpSort() ? "sharp" : "mm";
    $("flHead").title = sharpSort() ? "The sharpness the list is sorted by" : "";
  }
  if (!data.items.length && !append){
    box.innerHTML = '<div class="empty">Nothing matches these conditions.<br>' +
      'Remove one of the filters above.</div>';
  }
  const deck = listItems;
  for (const record of data.items){
    const it = mergePhoto(record, version);
    deck.push(it);
    if (gallery){
      const tile = createPhotoTile(it);
      tile.onclick = () => openDetail(it, deck);
      box.appendChild(tile);
      queueThumb(tile, it, 200);
    } else {
      box.appendChild(createFileRow(it));
    }
  }
  // how many the selection holds in all, not how many are listed: the arrows in
  // the photo card ask for the next page when they run past what is loaded
  state.listTotal = data.total;
  if (state.page === "tasks") tasksPage.matches(data.total);
  if (browsing && deck.includes(state.shown)){
    state.deck = deck;
    $("detail").querySelector(".nav.prev").disabled = !canStep(-1);
    $("detail").querySelector(".nav.next").disabled = !canStep(1);
  }
  $("sheetNote").textContent = nf(data.total) + " photos" +
    (data.total > listItems.length ? " · listed " + nf(listItems.length) : "");
  selectionPages.disconnect();
  const foot = $("sheetFoot"); foot.replaceChildren();
  if (listItems.length < data.total){
    const m = document.createElement("button");
    m.className = "more";
    m.textContent = "show " + nf(Math.min(state.limit, data.total - listItems.length)) + " more";
    m.onclick = () => loadPhotos(listItems.length);
    foot.appendChild(m);
    if (gallery) selectionPages.observe(m);
  }
}

function loadSelection(){
  return state.view === "folders" ? loadFolders() : loadPhotos(0);
}

function selectionParams(extra){
  if (state.page !== "tasks" && state.page !== "indepth") return params(extra);
  const query = state.page === "tasks" ? tasksPage.params() : indepthPage.params();
  query.set("sort", state.sort);
  query.set("dir", state.dir);
  for (const [key, value] of Object.entries(extra || {})) query.set(key, value);
  return query;
}

function selectionURL(endpoint, extra){
  return (state.page === "tasks" ? "/api/tasks/" : "/api/") + endpoint + "?" + selectionParams(extra);
}

function selectionExport(){
  $("pathsCsv").href = selectionURL("export/paths");
}

function reloadSelection(){
  selectionExport();
  if (state.held) return;
  const request = loadSelection();
  loadStrip();
  return request;
}

function filterSelectionFolder(folder, toggle = false){
  if (!folder) return;
  if (state.page === "tasks") return tasksPage.setFolder(folder, toggle);
  if (state.page === "indepth") return indepthPage.setFolder(folder, toggle);
  if (toggle) return toggleFilter("folder", folder);
  state.filters.folder = [folder];
  return load();
}

function loadFolders(){
  const url = selectionURL("folders", {sort: state.folderSort, dir: state.folderDir});
  return loadPanel("selection", url,
    "list", "Could not load the folder list.", renderFolders);
}

/* Returns the request: the arrows in the photo card wait on it before stepping
   into a page that was not loaded yet. */
function loadPhotos(offset = 0){
  const query = selectionParams().toString();
  const gallery = state.view === "photos";
  if (offset > 0){
    if (listPhotoQuery !== query || listItems.length !== offset) return Promise.resolve(false);
    if (listPageRequest) return listPageRequest;
    if (ctl.selection) return Promise.resolve(false);
  } else if (gallery && listPhotoQuery !== undefined && listPhotoQuery !== query){
    resetSelectionList();
    $("sheetNote").textContent = "";
  }
  const more = $("sheetFoot").firstElementChild, label = more?.textContent;
  if (more){
    more.disabled = true;
    if (offset > 0){
      selectionPages.unobserve(more);
      more.textContent = "Loading photos…";
    }
  }
  const extra = {offset, limit: state.limit};
  if (state.page === "tasks") extra.details = 1;
  const request = loadPanel("selection", selectionURL("photos", extra),
    "list", "Could not load the photo list.", ({data, version}) => renderList(data, offset > 0, version, query), true);
  listPageRequest = offset > 0 ? request : null;
  request.then(loaded => {
    if (listPageRequest === request) listPageRequest = null;
    if (more?.isConnected && !ctl.selection){
      more.disabled = false;
      more.textContent = !loaded && offset > 0 ? "retry loading photos" : label;
    }
  });
  return request;
}

function loadStrip(){
  if (state.view === "photos") return;
  const query = selectionParams().toString();
  return loadPanel("random", selectionURL("random", {n: 10}),
    "strip", "Could not load random photos.", ({data, version}) => renderStrip(data.items, version, query), true);
}

/* ---------- a selection that waits for the scanner ----------
   The selection is where the photographs come from: ten thumbnails, each
   decoded from the original on the same disk the scanner is reading as fast as
   it can. Opening the page during a pass made both crawl, so the panel waits
   until the pass is over, or until it is asked for. Only at opening: photos
   already on screen are not taken away by a pass that starts later. */
function holdSelection(j){
  state.held = true;
  document.querySelector(".right").classList.add("held");
  const box = $("held");
  box.innerHTML = '<div class="empty"></div>';
  box.firstChild.textContent = "The scanner is busy — " +
    j.label.charAt(0).toLowerCase() + j.label.slice(1) + ". The photos are not " +
    "loaded meanwhile: reading them off the disk the scanner is reading would " +
    "slow down both. They appear here by themselves once the pass is over.";
  const b = document.createElement("button");
  b.className = "more";
  b.textContent = "show them now";
  b.onclick = releaseSelection;
  box.appendChild(b);
}

function releaseSelection(){
  if (!state.held) return;
  state.held = false;
  document.querySelector(".right").classList.remove("held");
  if (state.page === "tasks") return tasksPage.refreshSelection();
  if (state.page === "indepth") return indepthPage.refreshSelection();
  if (state.page !== "statistics"){ state.statsLoaded = false; return; }
  reloadSelection();
}

let stripCollapsed = false;
function updateStripVisibility(){
  const button = $("stripToggle");
  button.textContent = stripCollapsed ? "show" : "hide";
  button.setAttribute("aria-label", stripCollapsed ? "Show random photos" : "Hide random photos");
  button.setAttribute("aria-expanded", String(!stripCollapsed));
  $("stripContent").hidden = stripCollapsed;
  $("reshuffle").disabled = stripCollapsed;
}

let photoSortOptions, selectionViewButtons;
let selectionPage = "statistics";
const selectionSettings = {
  indepth: {view:"files", sort:"taken", dir:"asc", folderSort:"count", folderDir:"desc"},
  tasks: {view:"files", sort:"taken", dir:"desc", folderSort:"count", folderDir:"desc"},
};
const selectionSettingKeys = ["view", "sort", "dir", "folderSort", "folderDir"];
const folderSortOptions = [
  new Option("photo count", "count"),
  new Option("folder path", "folder"),
  new Option("first photo date", "first"),
  new Option("last photo date", "last"),
];

function updateSelectionSortDirection(){
  const direction = state.view === "folders" ? state.folderDir : state.dir;
  $("sortDir").textContent = direction === "asc" ? "↑" : "↓";
  $("sortDir").setAttribute("aria-label", "Reverse order (currently " +
    (direction === "asc" ? "ascending" : "descending") + ")");
}

function syncSelectionView(){
  const {view} = state, folders = view === "folders", gallery = view === "photos";
  for (const [mode, button] of Object.entries(selectionViewButtons)){
    button.classList.toggle("on", view === mode);
    button.setAttribute("aria-pressed", String(view === mode));
  }
  $("fileListHead").hidden = view !== "files";
  $("folderListHead").hidden = !folders;
  $("sortBy").replaceChildren(...(folders ? folderSortOptions : photoSortOptions));
  $("sortBy").value = folders ? state.folderSort : state.sort;
  updateSelectionSortDirection();
  $("list").classList.toggle("selection-photos", gallery);
  $("selectionStrip").hidden = gallery;
}

function clearSelectionList(){
  ctl.selection?.abort();
  resetSelectionList();
  $("listError").textContent = "";
  $("sheetNote").textContent = "";
}

function clearRandomPhotos(){
  ctl.random?.abort();
  releaseThumbs($("strip"));
  $("strip").replaceChildren();
  $("stripError").textContent = "";
  stripItems = []; stripPhotoQuery = undefined;
}

function clearSelectionResults(){
  clearSelectionList();
  clearRandomPhotos();
}

function enterSelectionPage(page){
  if (selectionPage === page) return false;
  selectionSettings[selectionPage] = Object.fromEntries(selectionSettingKeys.map(key => [key, state[key]]));
  selectionPage = page;
  Object.assign(state, selectionSettings[page]);
  clearSelectionResults();
  syncSelectionView();
  document.querySelector(".right").scrollTop = 0;
  return true;
}

function setView(view, reload = true){
  const wasGallery = state.view === "photos";
  if (view !== state.view){
    state.view = view;
    clearSelectionList();
    syncSelectionView();
    if (view === "photos") clearRandomPhotos();
  }
  if (reload){
    loadSelection();
    if (wasGallery && view !== "photos") loadStrip();
  }
}

function setupSelection(){
  const selectionHeader = $("selectionHeader");
  const selectionResize = new ResizeObserver(entries => {
    for (const {target} of entries){
      const height = target === selectionHeader ? "--selection-header-height" : "--selection-extras-height";
      selectionHeader.parentElement.style.setProperty(height, target.getBoundingClientRect().height + "px");
    }
  });
  selectionResize.observe(selectionHeader, {box:"border-box"});
  selectionResize.observe($("selectionExtras"), {box:"border-box"});

  photoSortOptions = [...$("sortBy").options];
  selectionViewButtons = {files:$("viewFiles"), folders:$("viewFolders"), photos:$("viewPhotos")};

  $("reshuffle").onclick = loadStrip;

  $("stripToggle").onclick = () => {
    stripCollapsed = !stripCollapsed;
    if (stripCollapsed) photoHover.hide();
    updateStripVisibility();
  };

  for (const [view, button] of Object.entries(selectionViewButtons))
    button.onclick = () => setView(view);
  $("sortBy").onchange = () => {
    const key = state.view === "folders" ? "folderSort" : "sort";
    state[key] = $("sortBy").value;
    loadSelection();
  };
  $("sortDir").onclick = () => {
    const key = state.view === "folders" ? "folderDir" : "dir";
    state[key] = state[key] === "asc" ? "desc" : "asc";
    updateSelectionSortDirection();
    loadSelection();
  };
  updateSelectionSortDirection();
}
