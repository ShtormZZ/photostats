/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

function flowLayer(photo){
  const rating = effRating(photo);
  if (rating === "great" || rating === "5") return 2;
  return rating === null || rating === "4" ? 1 : 0;
}

function flowPhotoShape(photo){
  // The decoded image has already been rotated using EXIF. Portraits take
  // precedence over Portfolio's square crop for soft edges.
  const ratio = photoTimeline.sourceRatios.get(photo.id) ??
    (photo.width > 0 && photo.height > 0 ? photo.width / photo.height : 1);
  return ratio < 1 ? portfolioTileSizes.portrait : portfolioPhotoShape(photo, ratio);
}

function flowScale(width, height){
  return Math.min(Math.sqrt(width * height / (1920 * 950)), height / 680, width / 720);
}

function flowPhotoSize(photo, width, height){
  return [140, 224, 520][flowLayer(photo)] * flowScale(width, height) * (.8 + Math.random() * .4);
}

function shuffleFlow(items, last){
  for (let i = items.length - 1; i > 0; i--){
    const j = Math.floor(Math.random() * (i + 1));
    [items[i], items[j]] = [items[j], items[i]];
  }
  // Avoid a double appearance at the boundary between two passes.
  if (items.length > 1 && items[0] === last){
    const j = 1 + Math.floor(Math.random() * (items.length - 1));
    [items[0], items[j]] = [items[j], items[0]];
  }
}

function flowThumbnailSize(photo, size, pixelRatio = window.devicePixelRatio || 1){
  const pixels = size * pixelRatio;
  if (flowLayer(photo) !== 2) return pixels > 200 ? 800 : 200;
  // Above 800 the server decodes the main JPEG. Use a few reusable cache
  // sizes and allow for cropping and high-density displays.
  return pixels <= 1120 ? 1400 : pixels <= 1680 ? 2100 : 2800;
}

// Use distance travelled by the middle layer as the clock. Each tile has a
// fixed trajectory, so seeking backwards retraces the same path.
function placeFlowPhoto(photo, width, height, previous, density, size = flowPhotoSize(photo, width, height), prior = null){
  const layer = flowLayer(photo);
  const shape = flowPhotoShape(photo);
  const unit = size / Math.max(shape.width, shape.height);
  const w = shape.width * unit, h = shape.height * unit;
  const gap = width / density;
  const spacing = prior?.spacing ?? (.8 + Math.random() * .4);
  let start = previous.length ? previous.at(-1).start + gap * spacing : 0;
  const active = [];
  for (let i = previous.length - 1; i >= 0; i--){
    const tile = previous[i];
    if (tile.start < start - 2.5 * width) break;
    if (tile.end <= start) continue;
    if (tile.photo.id === photo.id) start = tile.end;
    else active.push(tile);
  }
  // The maximum horizontal intersection occurs at the closest approach
  // of the two left edges (or while the smaller rectangle fits inside).
  // Budget the sum of those maxima, even when they occur at different times.
  // At each entry time, try two speeds with a clear foreground, then
  // allow the middle layer behind it. Only the last try may touch a second
  // foreground photo. Small photos always stay clear of the foreground.
  for (let attempt = 0; ; attempt++){
    const trial = attempt % 4;
    if (attempt && trial === 0) start += gap / 4;
    const speed = prior && !attempt ? prior.speed : [.8, 1, 1.22][layer] * (.9 + Math.random() * .2);
    const end = start + (width + w) / speed;
    const pairs = [];
    for (const tile of active){
      if (tile.end <= start) continue;
      const initial = (start - tile.start) * tile.speed;
      const final = initial + (tile.speed - speed) * (Math.min(end, tile.end) - start);
      const clearance = Math.abs(layer - tile.layer) === 2 ? 2 : 0;
      const overlap = Math.min(w, tile.w, tile.w - Math.min(initial, final) + clearance);
      if (overlap > 0) pairs.push({tile, overlap, clearance});
    }
    const offset = Math.random();
    for (let i = 0; i < 32; i++){
      const y = prior && !attempt && !i ? Math.max(0, Math.min(height - h, prior.y + (prior.h - h) / 2))
        : ((offset + i * .618034) % 1) * (height - h);
      let covered = 0, fits = true, neighbor = null;
      for (const pair of pairs){
        const {tile, overlap, clearance} = pair;
        const dy = Math.max(0, Math.min(y + h, tile.y + tile.h) - Math.max(y, tile.y) + clearance);
        pair.area = overlap * dy;
        if (!pair.area) continue;
        if (layer === 2 || tile.layer === 2){
          if (clearance || trial < 2){ fits = false; break; }
          if (layer === 2 && tile.layer === 2){
            // A foreground photo may share an edge with just one other
            // foreground photo over its entire path, never a stack.
            if (trial < 3 || neighbor || tile.paired || pair.area > .1 * Math.min(w * h, tile.w * tile.h)){
              fits = false; break;
            }
            neighbor = tile;
          }
        }
        if (layer < tile.layer) covered += pair.area;
        else if (tile.covered + pair.area > .4 * tile.w * tile.h){ fits = false; break; }
      }
      if (!fits || covered > .4 * w * h) continue;
      for (const pair of pairs) if (layer >= pair.tile.layer) pair.tile.covered += pair.area;
      if (neighbor) neighbor.paired = true;
      return {photo, layer, speed, spacing, w, h, start, end, y, covered, paired:!!neighbor};
    }
  }
}

function createTimelineFlow(){
  const t = photoTimeline, stage = $("timelineStage"), play = $("flowPlay");
  const mounted = new Map(), pending = [];
  let random = null;
  let densityFactor = Number($("flowDensity").value);
  let otherRatings, flowRatings = {ratingMode:"all", includeUnrated:true};
  let width = 0, height = 0, distance = 0, dayIndex = 0, photoIndex = 0;
  let frame = 0, lastTime = 0, paused = false, opening = false;
  let track = [], anchor = null, currentDay = "", failedDay = null;
  let earliest = 0;
  const active = () => state.page === "timeline" && t.view === "flow" && !document.hidden;
  const blocked = () => paused || opening || state.shown;
  const left = tile => width - (distance - tile.start) * tile.speed;
  const targetDensity = () => densityFactor * 1.2 * Math.min(21, Math.max(7, Math.round(width / height * 12)));

  function wake(){
    if (active() && !frame) frame = requestAnimationFrame(tick);
  }

  function unmount(){
    for (const button of mounted.values()) removeThumbTree(button);
    mounted.clear();
    for (const item of pending){
      if (item.button) removeThumbTree(item.button);
      item.button = null;
    }
    timelineThumbWindow = null;
  }

  function leave(){
    cancelAnimationFrame(frame);
    frame = lastTime = 0;
    unmount();
    document.body.classList.remove("flow-full");
    if (document.fullscreenElement === document.body) document.exitFullscreen();
  }

  function reset(){
    cancelAnimationFrame(frame);
    frame = lastTime = dayIndex = photoIndex = distance = earliest = 0;
    track = [];
    anchor = failedDay = null;
    currentDay = "";
    opening = false;
    unmount();
    pending.length = 0;
    random = t.view === "flow" && $("flowOrder").value === "random"
      ? {ids:null, offset:0, items:[], index:0, pass:0} : null;
  }

  function switchView(next){
    const entering = next === "flow";
    const ratings = {ratingMode:t.ratingMode, includeUnrated:t.includeUnrated};
    if (entering){
      otherRatings = ratings;
      paused = false;
      play.textContent = "Pause";
    } else {
      leave();
      flowRatings = ratings;
    }
    Object.assign(t, entering ? flowRatings : otherRatings);
    t.view = next;
    $("timelineRating").value = t.ratingMode;
    $("timelineRating").querySelector('[value="all"]').textContent = entering ? "All" : "Good to bad";
    $("timelineUnrated").checked = t.includeUnrated;
    $("photoTimeline").classList.toggle("portfolio", next === "portfolio");
    $("photoTimeline").classList.toggle("flow", entering);
    stage.setAttribute("aria-label", entering ? "Flow photos" : "Photos by day");
    if (entering) $("timelineView").blur();
  }

  function status(){
    const error = t.error || failedDay;
    if ($("timelineRetry").hidden === !!error) $("timelineRetry").hidden = !error;
    if ($("timelineRefresh").disabled !== t.loading) $("timelineRefresh").disabled = t.loading;
    const busy = String(t.loading || !!t.days[dayIndex]?.allLoading);
    if (stage.getAttribute("aria-busy") !== busy) stage.setAttribute("aria-busy", busy);
    const message = error ? "Could not load photos." : currentDay ||
      (t.ended && !t.days.length ? "No dated photos match the Timeline filters." : "Loading photos…");
    if ($("timelineStatus").textContent !== message) $("timelineStatus").textContent = message;
  }

  function retry(){
    if (failedDay) failedDay.allError = false;
    failedDay = null;
    t.error = false;
    wake();
  }

  // Only the ID list spans the whole selection. Photo records are kept for
  // the current batch, pending images and the bounded rewind history.
  function keepPhotos(keep){
    keep(random.items);
    keep(track.map(tile => tile.photo));
    keep(pending.map(item => item.photo));
  }

  async function loadRandom(){
    const source = random;
    t.started = t.loading = true;
    status();
    try {
      if (!source.ids){
        const params = timelineParams({daily:t.limitDaily ? 1 : 0});
        const {data} = await ask("timeline-flow", "/api/timeline/flow/ids?" + params, true);
        if (source !== random) return;
        source.ids = data.ids;
        shuffleFlow(source.ids);
        state.files = !!data.files;
        if (data.version) $("ver").textContent = "v" + data.version;
      }
      if (!source.ids.length){ t.ended = true; return; }
      if (source.offset === source.ids.length){
        shuffleFlow(source.ids, source.ids.at(-1));
        source.offset = 0;
        source.pass++;
      }
      const batch = source.ids.slice(source.offset, source.offset + 64);
      const params = timelineParams();
      for (const id of batch) params.append("id", id);
      const {data, version} = await ask("timeline-flow", "/api/timeline/flow/photos?" + params, true);
      if (source !== random) return;
      source.items = data.items.map(item => mergePhoto(item, version));
      source.index = 0;
      // Photos can disappear between the index and batch requests.
      if (source.items.length !== batch.length)
        source.ids.splice(source.offset, batch.length, ...source.items.map(item => item.id));
      source.offset += source.items.length;
      t.ended = !source.ids.length;
      prunePhotos();
    } catch (error){
      if (source === random && error.name !== "AbortError") t.error = true;
    } finally {
      if (source === random){ t.loading = false; status(); wake(); }
    }
  }

  function nextRandomPhoto(){
    if (random.index === random.items.length){
      if (random.items.length && random.items.length === random.ids.length){
        shuffleFlow(random.items, random.items.at(-1));
        random.index = 0;
        random.pass++;
      } else {
        if (!t.loading && !t.ended && !t.error) loadRandom();
        return null;
      }
    }
    return random.items[random.index++];
  }

  // The API selects highlights by rating. A full day must finish loading
  // before sorting it, otherwise early frames could arrive after later ones.
  function nextPhoto(){
    if (random) return nextRandomPhoto();
    if (dayIndex >= t.days.length){
      if (!t.ended){
        if (!t.loading && !t.error) loadTimelineDays();
        return null;
      }
      if (!t.days.length) return null;
      dayIndex = 0;
    }
    const day = t.days[dayIndex];
    if (day.refreshing) return null;
    if (day.expanded && day.allNext !== null){
      if (day.allError) failedDay = day;
      else if (!day.allLoading) loadAllTimelineDay(day);
      return null;
    }
    const items = timelineItems(day);
    if (anchor && !track.length && !pending.length){
      const index = items.findIndex(it => timelinePhotoOrder(it, anchor) >= 0);
      photoIndex = Math.max(0, (index < 0 ? items.length : index) - 9);
    }
    const photo = items[photoIndex++];
    if (photoIndex >= items.length){ photoIndex = 0; dayIndex++; }
    return photo;
  }

  function focusedTile(){
    const delta = tile => Math.abs(left(tile) + tile.w/2 - width/2);
    return [...mounted.keys()].find(tile => tile.photo.id === state.shown?.id) ||
      [...mounted.keys()].sort((a,b) => delta(a) - delta(b))[0];
  }

  function rebuild(){
    // Keep the photo nearest the centre when resizing or editing a rating.
    const previous = focusedTile()?.photo || anchor;
    reset();
    anchor = previous;
    if (anchor){
      dayIndex = t.days.findIndex(day => day.day >= photoDay(anchor));
      if (dayIndex < 0){ dayIndex = t.days.length; anchor = null; }
    }
    wake();
  }

  function changeDensity(){
    const next = Number($("flowDensity").value);
    if (next === densityFactor) return;
    // Area per photo varies inversely with the requested count. Spacing
    // alone has little effect in a stream of large, mostly non-overlapping shots.
    const scale = Math.sqrt(densityFactor / next);
    densityFactor = next;
    reflow(scale);
  }

  function reflow(scale){
    const focus = focusedTile();
    const centre = focus && (left(focus) + focus.w / 2) / width;
    width = stage.clientWidth;
    height = stage.clientHeight;
    for (const item of pending) item.size *= scale;
    if (focus){
      const placed = [];
      // Recheck the entire rewind buffer while reusing the decoded images.
      // Keep the cursor and the horizontal position of the central photo.
      for (const tile of track){
        const size = Math.max(tile.w, tile.h) * scale;
        Object.assign(tile, placeFlowPhoto(tile.photo, width, height, placed, targetDensity(), size, tile));
        placed.push(tile);
        const button = mounted.get(tile);
        if (button) mount(tile, button);
      }
      earliest = (width + track[0].w) / (2 * track[0].speed);
      distance = Math.max(earliest, focus.start + (width + focus.w / 2 - centre * width) / focus.speed);
    }
    lastTime = 0;
    wake();
  }

  // Decode just ahead of playback. A faster response must never move a
  // later shot ahead of an earlier one, or change a trajectory in flight.
  function prepare(item){
    const {photo} = item;
    const button = item.button = createPhotoTile(photo, true);
    button.inert = true;
    Object.assign(button.style, {visibility:"hidden", width:"1px", height:"1px"});
    stage.appendChild(button);
    item.ready = false;
    const ready = image => {
      if (image?.naturalWidth && image.naturalHeight)
        t.sourceRatios.set(photo.id, image.naturalWidth / image.naturalHeight);
      item.ready = true;
      wake();
    };
    queueThumb(button, photo, flowThumbnailSize(photo, item.size), {virtualized:true, loaded:ready, failed:ready});
  }

  function fill(){
    const density = targetDensity();
    while (anchor || !track.length || track.at(-1).start < distance + width * .4){
      while (pending.length < THUMB_SLOTS){
        const photo = nextPhoto();
        if (!photo) break;
        pending.push({photo, size:flowPhotoSize(photo, width, height) / Math.sqrt(densityFactor),
          last:!photoIndex, pass:random?.pass});
      }
      for (const item of pending) if (!item.button) prepare(item);
      if (!pending[0]?.ready) break;
      const {photo, size, button, last, pass} = pending.shift();
      const tile = placeFlowPhoto(photo, width, height, track, density, size);
      tile.pass = pass;
      track.push(tile);
      mount(tile, button);
      if (track.length === 1){
        earliest = (width + tile.w) / (2 * tile.speed);
        distance = Math.max(earliest, width * .9 / tile.speed);
      }
      if (anchor && (timelinePhotoOrder(photo, anchor) >= 0 || last)){
        distance = tile.start + (width + tile.w) / (2 * tile.speed);
        anchor = null;
      }
    }
    // Keep a rolling history for the wheel, never an ever-growing list of laps.
    if (track.length > 256 && track[64].end < distance - width * 5){
      const retired = new Set(track.splice(0, 64).map(tile => photoDay(tile.photo)));
      earliest = track[0].start + width;
      if (random){ prunePhotos(); return; }
      for (const tile of track) retired.delete(photoDay(tile.photo));
      // Large days can contain thousands of records. Keep only the initial
      // candidates once the day is out of rewind range, and reload on the next lap.
      for (const date of retired){
        const day = t.days[t.dayIndices.get(date)];
        if (!day || day.allLoading || day.refreshing || day === state.timelineDay) continue;
        day.details = null;
        if (!day.expanded || day.allItems.length <= day.items.length) continue;
        day.allItems = day.items.slice();
        day.allById = new Map(day.items.map(it => [it.id, it]));
        day.allNext = 0;
      }
      if (retired.size) prunePhotos();
    }
  }

  function mount(tile, button, previous){
    const {photo} = tile;
    if (!button){
      // Rewind and returning from another page reuse the recorded geometry.
      button = createPhotoTile(photo, true);
      stage.insertBefore(button, previous ? previous.nextSibling : stage.firstChild);
      queueThumb(button, photo, flowThumbnailSize(photo, Math.max(tile.w, tile.h)), {virtualized:true});
    }
    Object.assign(button.style, {visibility:"", width:tile.w + "px", height:tile.h + "px", zIndex:tile.layer});
    button.onclick = async () => {
      if (random){
        // A short selection may already have several passes in rewind history.
        const deck = [...track, ...pending].filter(item => item.pass === tile.pass).map(item => item.photo);
        if (tile.pass === random.pass) deck.push(...random.items.slice(random.index));
        lastTime = 0;
        return openDetail(photo, deck);
      }
      const day = t.days[t.dayIndices.get(photoDay(photo))];
      if (!day || opening) return;
      opening = true;
      lastTime = 0;
      try { await openTimelinePhoto(day, photo.id, button); }
      finally { opening = false; wake(); }
    };
    mounted.set(tile, button);
    return button;
  }

  function paint(){
    const view = startTimelineThumbWindow();
    const visible = new Set();
    let nearest = Infinity, previous = null;
    for (const tile of track){
      if (tile.start > distance + width * .4) break;
      if (tile.end <= distance) continue;
      const x = left(tile);
      const button = mounted.get(tile) || mount(tile, null, previous);
      previous = button;
      visible.add(tile);
      button.style.transform = "translate3d(" + x + "px," + tile.y + "px,0)";
      if (button.inert !== (x >= width)) button.inert = x >= width;
      const delta = Math.abs(x + tile.w/2 - width/2);
      if (delta < nearest){ nearest = delta; currentDay = photoDay(tile.photo); }
      if (thumbQueue.has(button)){
        if (x >= width) view.ahead.push({job:button.thumbJob, distance:x - width});
        else trackTimelineThumb(view, button, 0, tile.h);
      }
    }
    for (const [tile, button] of mounted){
      if (!visible.has(tile)){ removeThumbTree(button); mounted.delete(tile); }
    }
    commitTimelineThumbWindow(view);
    status();
  }

  function tick(now){
    frame = 0;
    if (!active()) return;
    if (random && t.tagsChanged && !state.shown) return resetPhotoTimeline(false);
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    if ((width !== w || height !== h) && track.length){
      if (random) reflow(flowScale(w, h) / flowScale(width, height));
      else rebuild();
    }
    width = w; height = h;
    fill();
    if (!blocked() && track.length && distance < track.at(-1).start){
      const elapsed = lastTime ? Math.min(80, now - lastTime) : 0;
      distance = Math.min(track.at(-1).start, distance + width * elapsed * Number($("flowSpeed").value) / 30000);
      lastTime = now;
      wake();
    } else lastTime = 0;
    paint();
  }

  function togglePlay(){
    paused = !paused;
    play.textContent = paused ? "Play" : "Pause";
    lastTime = 0;
    wake();
  }

  async function fullscreen(){
    if (document.body.classList.contains("flow-full")){
      document.body.classList.remove("flow-full");
      if (document.fullscreenElement === document.body) await document.exitFullscreen();
      wake();
      return;
    }
    try {
      await document.body.requestFullscreen();
    } catch {
      // Some embedded browsers only allow filling the current tab.
      if (!active()) return;
      document.body.classList.add("flow-full");
      toast("Using the full tab. Press Esc to exit.");
      wake();
    }
  }

  play.onclick = togglePlay;
  $("flowOrder").onchange = () => resetPhotoTimeline(false);
  $("flowDensity").onchange = changeDensity;
  $("flowFullscreen").onclick = fullscreen;
  stage.addEventListener("wheel", event => {
    if (!active() || state.shown || event.ctrlKey || !track.length) return;
    event.preventDefault();
    const units = event.deltaMode === 1 ? 18 : event.deltaMode === 2 ? width : 1;
    const delta = (event.deltaY || event.deltaX) * units;
    distance = Math.max(earliest, Math.min(track.at(-1).start, distance + delta));
    wake();
  }, {passive:false});
  document.addEventListener("keydown", event => {
    if (!active() || state.shown || event.repeat || event.ctrlKey || event.altKey || event.metaKey ||
        event.target.closest?.("input,textarea,[contenteditable],summary")) return;
    if (event.code === "Space"){
      if (event.target.closest?.("button,select")) return;
      event.preventDefault();
      togglePlay();
    } else if (event.code === "KeyF" || event.key.toLowerCase() === "f"){
      event.preventDefault();
      fullscreen();
    }
  });
  document.addEventListener("visibilitychange", () => { lastTime = 0; wake(); });
  document.addEventListener("fullscreenchange", () => {
    document.body.classList.toggle("flow-full", document.fullscreenElement === document.body && t.view === "flow");
    wake();
  });
  return {wake, reset, rebuild, switchView, leave, status, retry, fullscreen,
    get random(){ return !!random; }, loadRandom, keepPhotos};
}
