/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

const indepthPage = (() => {
  const ui = name => document.getElementById("depth" + name);
  const x = ui("X"), y = ui("Y"), value = ui("Value"), scale = ui("Log");
  const scroll = ui("Scroll"), tip = ui("Tip"), wrap = document.querySelector(".wrap");
  const filters = ui("Filters");
  const xy = createXYPlot(ui, loadChart, openSelection, () => selected?.rect);
  const spatial = createPlot3D(ui, loadChart);
  let mode = "Heatmap";
  let filterViews = [];
  const axes = [[x, ui("XExact")], [y, ui("YExact")]];
  const measures = {
    count: ["Photo count", "count"],
    sharpness: ["Average sharpness", "sharp"],
    mean: ["Average sharpness · centre and edges", "sharp"],
    centre: ["Average centre sharpness", "sharp"],
    edges: ["Average edge sharpness", "sharp"],
    good: ["Good photos · % of all", "rate"],
    goodRated: ["Good photos · % of rated", "rate"],
    great: ["5+ photos · % of all", "rate"],
    bad: ["Bad photos · % of all", "rate"],
    bytes: ["Total file size", "bytes"],
    size: ["Average file size", "bytes"],
    brightness: ["Average brightness", "brightness"],
    contrast: ["Average contrast", "contrast"],
  };
  const names = new Map();
  // A real column key can be null (unspecified), a number or any string.
  const byAxis = Symbol("Y axis"), byTotal = Symbol("Total");
  let sortKey = byAxis, ascending = true;
  let config, data, selected, folder = "", firstX = 0, firstY = 0;
  let cells = new Map();
  const cellKey = (a, b) => JSON.stringify([a, b]);
  const element = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  function closeMenus(except){
    for (const menu of filters.querySelectorAll("details[open]")){
      if (menu !== except) menu.open = false;
    }
  }
  function updateScope(){
    const checked = filterViews.map(({boxes}) => {
      const indices = new Set();
      boxes.forEach((box, i) => { if (box.checked) indices.add(i); });
      return indices;
    });
    const active = checked.some(set => set.size);
    ui("Scope").textContent = active ? "Filtered archive" : "Whole archive";
    ui("Clear").disabled = !active;
    // A row matching every filter contributes to all menus. If it misses
    // just one filter it still offers another choice in that same menu.
    const available = filterViews.map(() => new Set());
    if (active){
      rows: for (const row of config.combinations){
        let missed = -1;
        for (let i = 0; i < row.length; i++){
          if (!checked[i].size || checked[i].has(row[i])) continue;
          if (missed !== -1) continue rows;
          missed = i;
        }
        if (missed === -1) row.forEach((index, i) => available[i].add(index));
        else available[missed].add(row[missed]);
      }
    }
    filterViews.forEach((view, i) => view.setAvailable(active ? available[i] : null));
    for (const menu of filters.querySelectorAll("details")){
      const labels = [...menu.querySelectorAll("input:checked")].map(box => box.parentElement.textContent);
      const summary = menu.querySelector("summary span");
      summary.textContent = labels.length > 1 ? labels.length + " selected" : labels[0] ?? "All";
      summary.title = labels.join(", ");
      summary.classList.toggle("active", labels.length > 0);
      menu.querySelector("button").disabled = !labels.length;
    }
  }
  function filterMenu({key, items}, previous){
    const name = names.get(key);
    const menu = element("details"), summary = element("summary", name);
    summary.append(element("span"));
    const panel = element("div", undefined, "depth-menu");
    const bar = element("div", undefined, "depth-search");
    const search = element("input"), clear = element("button", "Clear", "tool");
    search.type = "search";
    search.placeholder = "Search";
    search.setAttribute("aria-label", "Search " + name);
    clear.type = "button";
    clear.setAttribute("aria-label", "Clear " + name);
    bar.append(search, clear);
    const list = element("div", undefined, "depth-choices");
    const empty = element("div", "No matching values");
    const boxes = [];
    for (const {k, l} of items){
      const label = element("label"), box = element("input");
      box.type = "checkbox";
      box.name = key;
      box.value = k;
      box.checked = previous.has(k);
      boxes.push(box);
      label.append(box, l);
      list.append(label);
    }
    search.oninput = () => {
      const term = search.value.trim().toLowerCase();
      let matches = 0;
      for (const box of boxes){
        const label = box.parentElement;
        label.hidden = box.disabled || !label.textContent.toLowerCase().includes(term);
        if (!label.hidden) matches++;
      }
      empty.hidden = matches > 0;
    };
    function setAvailable(allowed){
      boxes.forEach((box, i) => {
        const excluded = allowed !== null && !allowed.has(i);
        // Keep explicit selections reversible when another filter narrows
        // the results to just part of a multi-selection.
        box.disabled = excluded && !box.checked;
        box.parentElement.classList.toggle("depth-unmatched", excluded && box.checked);
      });
      search.oninput();
    }
    clear.onclick = () => {
      for (const box of list.querySelectorAll(":checked")) box.checked = false;
      search.value = "";
      updateScope();
      loadChart();
    };
    menu.ontoggle = () => {
      if (menu.open) closeMenus(menu);
      else {
        search.value = "";
        search.oninput();
        list.scrollTop = 0;
      }
    };
    panel.append(bar, list, empty);
    menu.append(summary, panel);
    return {menu, boxes, setAvailable};
  }
  filters.onsubmit = e => e.preventDefault();
  filters.onchange = e => {
    if (e.target.type !== "checkbox") return;
    updateScope();
    loadChart();
  };
  filters.onkeydown = e => {
    if (e.key !== "Escape") return;
    const menu = e.target.closest("details");
    if (menu?.open){
      menu.open = false;
      menu.querySelector("summary").focus();
      e.stopPropagation();
    }
  };
  document.addEventListener("pointerdown", e => {
    if (state.page === "indepth") closeMenus(e.target.closest("details"));
  });
  function clearFilters(){
    closeMenus();
    filters.reset();
    updateScope();
  }
  ui("Clear").onclick = () => { clearFilters(); loadChart(); };
  const ratio = (num, den) => den ? 100 * num / den : null;
  const number = n => n === null ? "—" : n.toFixed(1);
  function bytes(n){
    if (n === null) return "—";
    const i = Math.min(4, Math.floor(Math.log(Math.max(1, n)) / Math.log(1024)));
    return (n / 1024 ** i).toFixed(i ? 1 : 0) + " " + ["B", "KiB", "MiB", "GiB", "TiB"][i];
  }
  function sample(d){
    if (value.value === "goodRated") return d.rated;
    if (value.value === "bytes") return d.size_n;
    return d[value.value + "_n"] ?? d.count;
  }
  function reading(d){
    const key = value.value;
    if (key === "goodRated") return ratio(d.good, d.rated);
    if (measures[key][1] === "rate") return ratio(d[key], d.count);
    return d[key];
  }
  function format(n){
    if (n === null) return "—";
    switch (measures[value.value][1]){
      case "bytes": return bytes(n);
      case "rate": return number(n) + "%";
      case "brightness": return number(100*n) + "%";
      case "contrast": return n.toFixed(3);
      case "count": return nf(n);
      default: return number(n);
    }
  }

  // Fixed anchors match the Timeline bands. Never normalise sharpness to
  // the current table: the same score must have the same colour everywhere.
  function colourScale(){
    const kind = measures[value.value][1];
    const relative = kind === "count" || kind === "bytes" || kind === "contrast";
    ui("LogLabel").hidden = !relative;
    let max = kind === "rate" ? 100 : 1;
    let palette = ["#352838", "#e39b33"];
    let stops;
    if (relative){
      max = data.cells.reduce((m, d) => Math.max(m, reading(d) ?? 0), 0);
    } else if (kind === "sharp"){
      palette = ["#ff8585", "#ffb373", "#f5d76b", "#c1df77", "#82dd9c"];
      stops = config.sharpness;
      max = stops.at(-1);
    } else if (kind === "rate"){
      palette = ["#ff8585", "#f5d76b", "#82dd9c"];
      if (value.value === "bad") palette.reverse();
    } else palette = ["#26242e", "#f1e9d8"];
    stops ??= palette.map((_, i) => i * max / (palette.length - 1));
    const ramp = element("span", undefined, "depth-ramp");
    ramp.style.background = "linear-gradient(to right," +
      palette.map((c, i) => c + " " + (100*stops[i]/(max || 1)) + "%").join(",") + ")";
    ui("Legend").replaceChildren(element("span", format(0)), ramp,
      element("span", format(max) + (kind === "sharp" ? "+" : "")));
    const rgb = palette.map(c => c.slice(1).match(/../g).map(s => parseInt(s, 16)));
    return (node, n) => {
      if (relative && scale.checked && max) n = max * Math.log1p(n) / Math.log1p(max);
      let i = 1;
      while (i < stops.length-1 && n > stops[i]) i++;
      const t = Math.min(1, Math.max(0, (n-stops[i-1]) / (stops[i]-stops[i-1] || 1)));
      const c = rgb[i-1].map((v,j) => Math.round(v + t*(rgb[i][j]-v)));
      node.style.backgroundColor = "rgb(" + c.join(",") + ")";
      const luminance = c.reduce((sum, v, j) => sum + [0.2126,0.7152,0.0722][j] *
        (v <= 10 ? v/3294.6 : ((v/255+0.055)/1.055)**2.4), 0);
      node.style.color = luminance > 0.18 ? "#09080a" : "#fff";
    };
  }

  function showTip(button, title, d){
    const lines = [title, measures[value.value][0] + " · " + format(reading(d)),
      nf(d.count) + " photos · " + nf(sample(d)) + " used",
      "Sharpness " + number(d.sharpness) + " · " + nf(d.sharpness_n) + " measured",
      "Centre " + number(d.centre) + " · edges " + number(d.edges),
      nf(d.good) + " good · " + nf(d.rated) + " rated", bytes(d.bytes)];
    tip.textContent = lines.join("\n");
    tip.hidden = false;
    const rect = button.getBoundingClientRect();
    tip.style.left = Math.max(6, Math.min(rect.left, innerWidth-tip.offsetWidth-12)) + "px";
    tip.style.top = (rect.bottom + 10 + tip.offsetHeight < innerHeight ?
      rect.bottom + 6 : Math.max(4, rect.top - tip.offsetHeight - 6)) + "px";
  }
  function hideTip(){ tip.hidden = true; }
  scroll.onscroll = hideTip;
  window.addEventListener("scroll", hideTip, {passive:true});
  scroll.onkeydown = e => { if (e.key === "Escape") hideTip(); };

  function cell(a, b, paint, min){
    const key = cellKey(a.key, b.key), d = cells.get(key);
    if (!d) return element("td", "—");
    const td = element("td"), v = reading(d);
    const button = element("button", format(v));
    button.type = "button";
    const title = names.get(y.value) + " · " + b.label + " / " + names.get(x.value) + " · " + a.label;
    button.setAttribute("aria-label", title + ", " + button.textContent + ", " + nf(d.count) + " photos");
    button.setAttribute("aria-pressed", String(selected?.key === key));
    if (v !== null) paint(button, v);
    else button.style.color = "var(--hint)";
    if (sample(d) < min && v !== null) td.classList.add("depth-muted");
    button.onpointerenter = button.onfocus = () => showTip(button, title, d);
    button.onpointerleave = button.onblur = hideTip;
    button.onclick = () => {
      hideTip();
      scroll.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-pressed", "true");
      openSelection({key, title});
    };
    td.append(button);
    return td;
  }

  // Page both axes independently so a sparse lens × camera matrix never
  // turns into millions of empty DOM nodes. Totals always span every page.
  function page(axis, list, start, limit, move){
    if (list.length <= limit) return list;
    const group = element("span");
    const back = element("button", "‹", "tool"), next = element("button", "›", "tool");
    back.disabled = start === 0;
    next.disabled = start + limit >= list.length;
    back.setAttribute("aria-label", "Previous " + axis + " values");
    next.setAttribute("aria-label", "Next " + axis + " values");
    back.onclick = () => move(start-limit);
    next.onclick = () => move(start+limit);
    group.append(back, axis + " " + (start+1) + "–" + Math.min(list.length,start+limit) + " of " + list.length, next);
    ui("Pages").append(group);
    return list.slice(start, start+limit);
  }

  function resetSort(){
    sortKey = byAxis;
    ascending = true;
  }

  function sortedRows(){
    // Keep the server's natural order for ties, ranges and calendar labels.
    // Compare unrounded readings before paging. Missing data always goes last.
    if (sortKey === byAxis && ascending) return data.y;
    return data.y.map((row, i) => {
      if (sortKey === byAxis) return {row, n:row.key === null ? null : i};
      const d = sortKey === byTotal ? row.total : cells.get(cellKey(sortKey, row.key));
      return {row, n:d ? reading(d) : null};
    }).sort((a, b) => {
      if (a.n === null || b.n === null) return Number(a.n === null) - Number(b.n === null);
      return ascending ? a.n - b.n : b.n - a.n;
    }).map(entry => entry.row);
  }

  function sortHeader(label, key){
    const th = element("th"), button = element("button", label);
    th.scope = "col";
    button.type = "button";
    const active = sortKey === key;
    if (active) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
    const restore = key === byAxis ? !active || !ascending : active && ascending;
    const action = restore ? "Restore original order" : active && !ascending ? "Sort ascending" : "Sort descending";
    button.title = action;
    button.setAttribute("aria-label", (key === byAxis ? names.get(y.value) : label) + " · " + action);
    button.onclick = () => {
      const index = th.cellIndex;
      if (restore) resetSort();
      else {
        ascending = active && !ascending;
        sortKey = key;
      }
      firstY = 0;
      render();
      scroll.scrollTop = 0;
      scroll.querySelectorAll("thead button")[index].focus({preventScroll:true});
    };
    th.append(button);
    return th;
  }

  function render(){
    hideTip();
    const d = data.total;
    ui("Results").hidden = ui("MinLabel").hidden = !d.count;
    ui("LogLabel").hidden = true;
    if (!d.count){
      ui("Status").textContent = filters.querySelector(":checked") ? "No photos match these filters." : "No photos in the archive.";
      return;
    }
    const min = Math.max(1, Math.floor(ui("Min").valueAsNumber || 1));
    const kind = measures[value.value][1];
    const used = sample(d);
    ui("Status").textContent = nf(d.count) + " photos · " + nf(used) + " used" +
      (used ? "" : kind === "rate" ? " · No rated photos" : " · Run Analyse images for measurements");
    const guide = {
      sharpness:"Each photo contributes its sharper region.",
      mean:"Centre and edge scores have equal weight for each photo.",
      good:"4, 5 and 5+ as a share of all photos.",
      goodRated:"4, 5 and 5+ as a share of rated photos, including bad ratings in the denominator.",
    };
    ui("Guide").textContent = [guide[value.value], "A dash means no data.",
      min > 1 ? "Dimmed cells have fewer than " + nf(min) + " samples." : "",
      data.x.length > 48 || data.y.length > 80 ? "Totals include all pages." : ""].filter(Boolean).join(" ");
    const paint = colourScale();
    ui("Pages").replaceChildren();
    const xs = page("X", data.x, firstX, 48, n => { firstX=n; render(); scroll.scrollLeft=0; });
    const ys = page("Y", sortedRows(), firstY, 80, n => { firstY=n; render(); scroll.scrollTop=0; });
    if (sortKey !== byAxis && sortKey !== byTotal && !xs.some(a => a.key === sortKey)){
      const column = data.x.find(a => a.key === sortKey);
      ui("Status").textContent += " · Sorted by " + column.label + (ascending ? " ↑" : " ↓");
    }
    const table = element("table");
    table.setAttribute("aria-label", measures[value.value][0] + " by " + names.get(x.value) + " and " + names.get(y.value));
    const head = table.createTHead().insertRow(), body = table.createTBody();
    const rowHeader = text => {
      const th = element("th", text);
      th.scope = "row";
      return th;
    };
    head.append(sortHeader(names.get(y.value) + " / " + names.get(x.value), byAxis));
    for (const a of xs) head.append(sortHeader(a.label, a.key));
    head.append(sortHeader("Total", byTotal));
    const total = item => element("td", format(reading(item)), "depth-total");
    for (const b of ys){
      const row = body.insertRow();
      row.append(rowHeader(b.label));
      for (const a of xs) row.append(cell(a, b, paint, min));
      row.append(total(b.total));
    }
    const foot = table.createTFoot().insertRow();
    foot.append(rowHeader("Total"), ...xs.map(a => total(a.total)), total(d));
    scroll.replaceChildren(table);
  }

  function query(){
    const q = new URLSearchParams(new FormData(filters));
    q.set("x", x.value);
    q.set("y", y.value);
    if (ui("XExact").checked) q.set("x_exact", "1");
    if (ui("YExact").checked) q.set("y_exact", "1");
    return q;
  }
  function params(){
    const q = mode === "XY" ? new URLSearchParams(new FormData(filters)) : query();
    if (mode === "XY"){
      q.set("x", ui("XYX").value);
      q.set("y", ui("XYY").value);
      q.set("xy_rect", JSON.stringify(selected.rect));
    } else q.set("cell", selected.key);
    if (folder) q.set("folder", folder);
    return q;
  }
  function openSelection(choice){
    selected = choice;
    folder = "";
    refreshSelection();
    ui("Chosen").scrollIntoView({block:"start"});
  }
  function closeSelection(){
    selected = null;
    ui("Area").hidden = true;
    folder = "";
    wrap.classList.remove("depth-selected");
    ui("Chosen").hidden = true;
    scroll.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
    clearSelectionResults();
  }
  function refreshSelection(){
    if (!selected || state.page !== "indepth") return;
    clearSelectionResults();
    wrap.classList.add("depth-selected");
    ui("Chosen").hidden = false;
    ui("CellName").textContent = selected.title;
    ui("Folder").hidden = !folder;
    ui("Folder").textContent = folder + " ×";
    return reloadSelection();
  }
  function setFolder(path, toggle){
    folder = toggle && folder === path ? "" : path;
    return refreshSelection();
  }

  function enableAxes(){
    for (const [select, check] of axes){
      const other = select === x ? y : x;
      for (const opt of select.options) opt.disabled = !!opt.value && opt.value === other.value;
      check.parentElement.hidden = !config.exact.includes(select.value);
      if (check.parentElement.hidden) check.checked = false;
    }
    ui("Swap").disabled = !x.value && !y.value;
  }
  function error(e){
    if (e.name === "AbortError" || state.page !== "indepth") return;
    ui("Status").textContent = requestMessage(e, "Could not load the chart.");
    ui("Retry").hidden = false;
  }
  async function loadChart(keep = false){
    ctl.indepth?.abort();
    hideTip();
    xy.clear();
    spatial.clear();
    ui("Retry").hidden = true;
    if (!keep){
      closeSelection();
      data = null;
      cells.clear();
      firstX = firstY = 0;
      ui("Results").hidden = ui("MinLabel").hidden = ui("LogLabel").hidden = true;
      scroll.replaceChildren();
    }
    if (mode !== "Heatmap"){
      const plot = mode === "XY" ? xy : spatial;
      ui("Status").textContent = "Loading " + mode + " plot…";
      try {
        const q = plot.query(new URLSearchParams(new FormData(filters)));
        const endpoint = mode === "XY" ? "xy" : "xyz";
        plot.render(await ask("indepth", "/api/indepth/" + endpoint + "?" + q));
        return true;
      } catch (e){ error(e); return; }
    }
    enableAxes();
    if (!x.value || !y.value || !value.value){
      ui("Status").textContent = "Choose both axes and a value to build a heatmap.";
      return;
    }
    ui("Status").textContent = "Building heatmap…";
    try {
      const result = await ask("indepth", "/api/indepth/heatmap?" + query());
      data = result;
      if (sortKey !== byAxis && sortKey !== byTotal && !data.x.some(a => a.key === sortKey)) resetSort();
      cells = new Map(data.cells.map(c => [cellKey(c.x, c.y), c]));
      if (firstX >= data.x.length) firstX = 0;
      if (firstY >= data.y.length) firstY = 0;
      if (selected && !cells.has(selected.key)) closeSelection();
      render();
      if (selected && (x.value === "rating" || y.value === "rating" || state.sort === "rating"))
        refreshSelection();
      return true;
    } catch (e){ error(e); }
  }
  async function enter(){
    ui("Modes").inert = ui("3DControls").inert = ui("XYControls").inert = ui("Controls").inert = filters.inert = true;
    ui("Status").textContent = "Loading axes and filters…";
    try {
      const options = await ask("indepthOptions", "/api/indepth/options");
      if (!config){
        xy.init(options.xy, options.xyColours);
        spatial.init(options.xy, options.xyColours);
        for (const [select] of axes){
          for (const {name, axes:items} of options.groups){
            const group = element("optgroup");
            group.label = name;
            for (const {key, label} of items){
              group.append(new Option(label, key));
              names.set(key, label);
            }
            select.append(group);
          }
        }
        for (const [key, [label]] of Object.entries(measures)) value.append(new Option(label, key));
      }
      const previous = new FormData(filters);
      filterViews = options.filters.map(f => filterMenu(f, new Set(previous.getAll(f.key))));
      filters.replaceChildren(...filterViews.map(view => view.menu));
      config = options;
      updateScope();
      ui("Modes").inert = ui("3DControls").inert = ui("XYControls").inert = ui("Controls").inert = filters.inert = false;
      $("ver").textContent = "v" + config.version;
    } catch (e){ error(e); return; }
    state.files = config.files;
    state.mixedMax = config.mixedMax;
    return loadChart();
  }
  function leave(){
    closeMenus();
    ctl.indepth?.abort();
    ctl.indepthOptions?.abort();
    xy.clear();
    spatial.clear();
    closeSelection();
    hideTip();
  }
  for (const name of ["Heatmap","XY","3D"]){
    ui(name).onclick = () => {
      if (mode === name) return;
      if (mode === "XY" && name === "3D") spatial.fromXY();
      ui(mode).setAttribute("aria-pressed","false");
      mode = name;
      ui(mode).setAttribute("aria-pressed","true");
      ui("Controls").hidden = mode !== "Heatmap";
      ui("XYControls").hidden = mode !== "XY";
      ui("3DControls").hidden = mode !== "3D";
      loadChart();
    };
  }
  ui("Controls").onsubmit = e => e.preventDefault();
  ui("Controls").onchange = e => {
    if (e.target !== value) resetSort();
    if (e.target === value && value.value && data){
      firstY = 0;
      render();
      scroll.scrollTop = 0;
    }
    else loadChart();
  };
  ui("Swap").onclick = () => {
    resetSort();
    [x.value, y.value] = [y.value, x.value];
    [ui("XExact").checked, ui("YExact").checked] = [ui("YExact").checked, ui("XExact").checked];
    loadChart();
  };
  ui("Reset").onclick = () => {
    resetSort();
    clearFilters();
    ui("Controls").reset();
    ui("XYControls").reset();
    spatial.reset();
    ui("Min").value = 1;
    scale.checked = false;
    if (config) loadChart();
  };
  ui("Min").onchange = () => {
    ui("Min").value = Math.max(1, Math.floor(ui("Min").valueAsNumber || 1));
    if (data) render();
  };
  scale.onchange = () => { if (data) render(); };
  ui("Close").onclick = closeSelection;
  ui("Folder").onclick = () => setFolder("");
  ui("Retry").onclick = enter;
  return {enter, leave, params, refreshSelection, setFolder,
    equivalent: () => (mode === "XY" ? [ui("XYX"), ui("XYY")] : [x,y]).some(axis => axis.value === "focal35"),
    ratingChanged: () => {
      if (config && mode === "Heatmap") loadChart(true);
      else if (mode === "XY" && selected && state.sort === "rating") refreshSelection();
    }};
})();
