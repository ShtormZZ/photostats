/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

function xyNumber(n){
  return String(+n.toPrecision(5));
}

function xyFormat(key, n){
  if (key === "time_of_day" || key === "taken"){
    // The timestamp encodes the camera clock, without a time zone offset.
    const iso = new Date(Math.round(n)*1000).toISOString();
    return key === "time_of_day" ? iso.slice(11,19) : iso.slice(0,19).replace("T"," ");
  }
  if (key === "brightness") return xyNumber(n * 100) + "%";
  if (key === "aperture") return "f/" + xyNumber(n);
  if (key === "focal" || key === "focal35") return xyNumber(n) + " mm";
  if (key === "exposure"){
    const d = Math.round(1/n);
    return (n > 0 && n < 1 && Math.abs(1 - d*n) < 1e-8 ? "1/" + d : xyNumber(n)) + " s";
  }
  return xyNumber(n);
}

function xyScale(key, min, max, log, start = 0, zoom = 1){
  if (key === "brightness"){ min = 0; max = 1; }
  const transform = log ? Math.log10 : n => n;
  const inverse = log ? n => 10 ** n : n => n;
  let lo = transform(min), hi = transform(max);
  if (hi - lo <= Math.abs(lo) * 1e-12){
    const pad = log ? .5 : Math.abs(lo) * .1 || 1;
    lo = log || lo < 0 ? lo - pad : Math.max(0, lo - pad);
    hi += pad;
  }
  const span = (hi - lo) / zoom;
  const fullLow = lo, fullHigh = hi;
  lo += start * (hi-lo);
  hi = lo + span;
  function ticks(limit){
    const ideal = span / limit, unit = 10 ** Math.floor(Math.log10(ideal));
    const step = [1, 2, 2.5, 5, 10].find(v => v * unit >= ideal) * unit;
    const values = [];
    if (log && span >= 1){
      // Whole decades with optional 2 and 5 ticks keep shutter labels readable.
      const factors = span * 3 <= limit ? [1, 2, 5] : [1];
      for (let i = Math.floor(lo); i <= hi; i += Math.ceil(span / limit)){
        for (const factor of factors){
          const n = factor * 10 ** i;
          if (n >= inverse(lo) && n <= inverse(hi)) values.push(n);
        }
      }
      if (values.length >= 2) return values;
      values.length = 0;
    }
    const start = Math.ceil(lo / step - 1e-9);
    for (let i = 0; i <= limit && start+i <= hi / step + 1e-9; i++){
      values.push(inverse((start+i) * step));
    }
    return values;
  }
  function value(t){
    // At the plot edges keep exact catalogue values across a log round trip.
    if (t === 0 && start === 0 && fullLow === transform(min)) return min;
    if (t === 1 && start + 1/zoom === 1 && fullHigh === transform(max)) return max;
    return inverse(lo + t * span);
  }
  return {key, ticks, position:n => (transform(n) - lo) / span, value};
}

// Use the same colour stops for the canvas and its legend.
const xyStops = [[141,112,251], [68,160,248], [34,205,186], [134,222,124], [252,235,91]];
const xyRGB = Array.from({length:257}, (_,i) => {
  const t = i * (xyStops.length-1) / 256, j = Math.min(Math.floor(t), xyStops.length-2);
  return xyStops[j].map((c,k) => Math.round(c + (xyStops[j+1][k]-c)*(t-j)));
});
const xyPalette = xyRGB.map(rgb => "rgb(" + rgb.join(",") + ")");

function xyTrend(points, scale, count, median){
  // EXIF values often occupy only a handful of stops. Don't merge adjacent stops
  // or move their markers to the centres of empty stretches of the axis.
  const discrete = ["iso", "exposure", "aperture", "focal", "focal35"].includes(scale.key);
  let exact = discrete;
  if (discrete){
    const seen = new Set();
    for (const [x] of points){
      if (seen.add(x).size > count){ exact = false; break; }
    }
  }
  const groups = new Map();
  for (const [x, y] of points){
    // Round away binary noise at decimal boundaries such as 0.29 * 100.
    const index = exact ? x : Math.min(count-1, Math.max(0, Math.floor(scale.position(x)*count + 1e-10)));
    let g = groups.get(index);
    if (!g){
      g = {index, n:0, x:0, y:0, values:median ? [] : null};
      groups.set(index, g);
    }
    g.n++;
    g.x += x;
    if (median) g.values.push(y);
    else g.y += y;
  }
  const bins = [...groups.values()].sort((a,b) => a.index - b.index);
  for (const bin of bins){
    bin.x = exact ? bin.index : bin.x / bin.n;
    if (median){
      const values = bin.values.sort((a,b) => a-b), mid = bin.n >> 1;
      bin.y = (values[mid] + values[(bin.n-1) >> 1]) / 2;
      bin.values = null;
    } else bin.y /= bin.n;
  }
  return {bins, exact};
}

function createXYPlot(ui, reload, openSelection, selectedRect){
  const form = ui("XYControls"), plot = ui("Plot"), canvas = ui("Canvas"), tip = ui("Tip");
  const selectArea = ui("SelectArea"), area = ui("Area");
  const x = ui("XYX"), y = ui("XYY"), xLog = ui("XYXLog"), yLog = ui("XYYLog");
  const z = ui("XYZ"), zLog = ui("XYZLog");
  const zMin = ui("ZMin"), zMax = ui("ZMax"), zAuto = ui("ZAuto");
  let zRange;
  const trend = ui("Trend"), bins = ui("Bins"), min = ui("MinXY"), info = ui("TrendInfo");
  const axes = [[x, xLog], [y, yLog]];
  const label = select => select.selectedOptions[0].textContent;
  let points, scales, markers, pixels, width, height, bounds, series, fullX;
  let colours, directColour, counts, zSums, zCounts, frame, drag, pendingDraw, queryKey;
  const view = ["X","Y"].map(axis => ({axis, start:0, zoom:1}));
  const ctx = canvas.getContext("2d");
  const background = document.createElement("canvas");

  function init(options, extraColours){
    for (const {key, label} of [...options,...extraColours]) z.append(new Option(label, key));
    for (const [select] of axes){
      for (const {key, label} of options){
        const selected = key === (select === x ? "brightness" : "sharpness");
        select.append(new Option(label, key, selected, selected));
      }
    }
  }

  function query(params){
    for (const [select, log] of axes){
      const other = select === x ? y : x;
      for (const option of select.options) option.disabled = option.value === other.value;
      log.parentElement.hidden = !["iso", "exposure"].includes(select.value);
      log.disabled = true;
    }
    bins.disabled = min.disabled = trend.value === "off";
    params.set("x", x.value);
    params.set("y", y.value);
    // A colour change keeps the current view of the same population.
    if (queryKey !== params.toString()) resetView();
    queryKey = params.toString();
    zLog.parentElement.hidden = !["iso", "exposure"].includes(z.value);
    zLog.disabled = true;
    if (z.value) params.set("z", z.value);
    return params;
  }

  function clear(){
    cancelAnimationFrame(pendingDraw);
    endDrag();
    pendingDraw = frame = counts = zSums = zCounts = null;
    setSelecting(false);
    area.hidden = true;
    plot.hidden = ui("Zoom").hidden = ui("ZRange").hidden = true;
    points = pixels = markers = scales = series = null;
    background.width = canvas.width = 0;
  }

  function render(data){
    const status = ui("Status");
    status.textContent = nf(data.points.length) + (data.points.length === 1 ? " photo" : " photos") +
      " plotted · " + nf(data.skipped) + " missing a value";
    if (!data.points.length){
      const image = [x, y].some(s => ["brightness","contrast","sharpness","mean","sharp_center","sharp_edge"].includes(s.value));
      status.textContent = data.skipped ? "No complete pairs for these axes · " + nf(data.skipped) +
        " skipped." + (image ? " Run Analyse images if image measurements are missing." : "") : "No photos match these filters.";
      return;
    }
    points = data.points;
    bounds = axes.map(([, log], i) => {
      let low = Infinity, high = -Infinity;
      for (const pair of points){
        low = Math.min(low, pair[i]);
        high = Math.max(high, pair[i]);
      }
      log.disabled = low <= 0;
      if (log.disabled) log.checked = false;
      log.parentElement.title = log.disabled ? "Log scale requires positive values" : "";
      return {low, high};
    });
    canvas.setAttribute("aria-label", label(y) + " by " + label(x) +
      (z.value ? ", coloured by " + label(z) : ""));
    plot.hidden = ui("Zoom").hidden = false;
    initColours();
    draw();
  }

  function initColours(){
    ui("PhotoKey").hidden = !!z.value;
    ui("ZLegend").hidden = !z.value;
    directColour = z.value === "color";
    colours = null;
    if (!z.value || !points) return;
    let low = Infinity, high = -Infinity, missing = 0;
    for (const p of points){
      if (p[2] === null){ missing++; continue; }
      if (directColour) continue;
      low = Math.min(low, p[2]);
      high = Math.max(high, p[2]);
    }
    zRange = {low, high};
    ui("ZMissing").hidden = !missing;
    ui("ZMissing").textContent = nf(missing) + (directColour ? " without colour" : " missing Z");
    const noScale = directColour || low === Infinity;
    ui("ZRange").hidden = ui("ZRamp").hidden = noScale;
    if (noScale){
      if (!directColour) colours = () => "#a39dad";
      ui("ZName").textContent = label(z);
      ui("ZLow").textContent = ui("ZHigh").textContent = "";
      return;
    }
    ui("ZUnit").textContent = {brightness:"%", exposure:"s", focal:"mm", focal35:"mm"}[z.value] || "";
    const type = z.value === "time_of_day" ? "time" : z.value === "taken" ? "datetime-local" : "number";
    for (const input of [zMin,zMax]){
      input.type = type;
      input.step = type === "number" ? "any" : "1";
      const limit = input === zMin ? low : high;
      input.placeholder = type === "number" ? xyNumber(z.value === "brightness" ? limit*100 : limit) : "";
    }
    setColours();
  }

  function zLimit(input, fallback){
    if (!input.value) return fallback;
    if (input.type !== "number") return input.valueAsNumber / 1000;
    return z.value === "brightness" ? input.valueAsNumber / 100 : input.valueAsNumber;
  }

  function setColours(){
    let low = zLimit(zMin,zRange.low), high = zLimit(zMax,zRange.high);
    const auto = !zMin.value && !zMax.value;
    let error = "";
    if (zMin.validity.badInput || zMax.validity.badInput || !Number.isFinite(low) || !Number.isFinite(high))
      error = "Enter valid colour limits.";
    else if (!auto && low >= high) error = "Z min must be less than Z max.";
    else if (zLog.checked && low <= 0 && zMin.value) error = "Log scale needs a positive Z min.";
    ui("ZError").hidden = !error;
    ui("ZError").textContent = error;
    zAuto.disabled = auto && !error;
    for (const input of [zMin,zMax]) input.setAttribute("aria-invalid", String(!!error));
    if (error){
      // While editing, retain the previous valid legend. A fresh data set
      // may no longer fit a single manual limit, so fall back to its full range.
      if (colours) return false;
      ({low,high} = zRange);
    }
    zLog.disabled = low <= 0 || low === high;
    if (zLog.disabled) zLog.checked = false;
    const transform = zLog.checked ? Math.log10 : n => n;
    const lo = transform(low), span = transform(high)-lo;
    // Clip only the colour. Tooltips, overlapping pixel means and Selection
    // keep the original measurements, including values outside the limits.
    colours = n => !span ? xyPalette[128] : n <= low ? xyPalette[0] : n >= high ? xyPalette[256] :
      xyPalette[Math.round(256*(transform(n)-lo)/span)];
    ui("ZName").textContent = label(z) + (zLog.checked ? " (log)" : "");
    ui("ZLow").textContent = xyFormat(z.value,low);
    ui("ZHigh").textContent = low < high ? xyFormat(z.value,high) : "";
    const ramp = ui("ZRamp");
    ramp.style.background = low === high ? xyPalette[128] :
      "linear-gradient(to right," + xyStops.map(c => "rgb(" + c + ")").join(",") + ")";
    return true;
  }

  function updateColours(){
    if (points && z.value && setColours()) draw();
  }
  for (const input of [zMin,zMax]){
    input.onchange = updateColours;
    input.onkeydown = e => {
      if (e.key === "Enter"){ e.preventDefault(); input.blur(); }
    };
  }
  zAuto.onclick = () => {
    zMin.value = zMax.value = "";
    updateColours();
  };

  function draw(){
    if (!points || !canvas.clientWidth) return;
    tip.hidden = true;
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(width*dpr), h = Math.round(height*dpr);
    if (canvas.width !== w || canvas.height !== h){
      background.width = canvas.width = w;
      background.height = canvas.height = h;
    }
    const base = background.getContext("2d");
    base.setTransform(dpr,0,0,dpr,0,0);
    base.clearRect(0,0,width+1,height+1);
    base.globalAlpha = 1;
    const style = getComputedStyle(plot);
    base.font = "12px " + style.getPropertyValue("--data");
    fullX = xyScale(x.value,bounds[0].low,bounds[0].high,xLog.checked);
    scales = axes.map(([select, log], i) => xyScale(select.value, bounds[i].low, bounds[i].high,
      log.checked, view[i].start, view[i].zoom));
    const [sx, sy] = scales;
    const yt = sy.ticks(Math.max(3, Math.floor((height-76)/48)));
    const left = Math.ceil(Math.max(24,...yt.map(t => base.measureText(xyFormat(y.value,t)).width))) + 24;
    const right = width-24, top = 40, bottom = height-54;
    frame = {left,right,top,bottom};
    updateZoom();
    sx.pixel = n => left + sx.position(n)*(right-left);
    sy.pixel = n => bottom - sy.position(n)*(bottom-top);
    base.fillStyle = style.getPropertyValue("--hint");
    base.textAlign = "right";
    base.textBaseline = "middle";
    base.strokeStyle = style.getPropertyValue("--line");
    base.beginPath();
    for (const t of yt){
      const py = Math.round(sy.pixel(t))+.5;
      base.moveTo(left,py);
      base.lineTo(right,py);
      base.fillText(xyFormat(y.value,t),left-10,py);
    }
    base.textAlign = "center";
    let last = 0;
    for (const t of sx.ticks(Math.max(2, Math.floor((right-left)/86)))){
      const px = Math.round(sx.pixel(t))+.5;
      const text = xyFormat(x.value,t), half = base.measureText(text).width/2;
      const centre = Math.min(width-half-4, px);
      if (centre-half < last) continue;
      last = centre+half+8;
      base.moveTo(px,top);
      base.lineTo(px,bottom);
      base.fillText(text,centre,bottom+17);
    }
    base.stroke();
    base.fillStyle = style.getPropertyValue("--paper");
    base.font = "13px " + style.getPropertyValue("--display");
    base.fillText(label(x),(left+right)/2,height-14);
    base.textAlign = "left";
    base.fillText(label(y),left,18);
    // Keep an actual swatch and its matching coordinates when photos overlap.
    // Blending their colours could produce a shade absent from every photo.
    if (!pixels || pixels.length !== width*height){
      pixels = new Uint32Array(width*height);
      counts = new Uint32Array(pixels.length);
      if (colours){
        zSums = new Float64Array(pixels.length);
        zCounts = new Uint32Array(pixels.length);
      }
    } else {
      pixels.fill(0);
      counts.fill(0);
      zSums?.fill(0);
      zCounts?.fill(0);
    }
    let visible = 0;
    for (let i = 0; i < points.length; i++){
      const pair = points[i];
      const px = sx.pixel(pair[0]), py = sy.pixel(pair[1]);
      if (px < left-1e-7 || px > right+1e-7 || py < top-1e-7 || py > bottom+1e-7) continue;
      visible++;
      const p = Math.round(py)*width + Math.round(px);
      if (!directColour || !pixels[p] || points[pixels[p]-1][2] === null) pixels[p] = i+1;
      counts[p]++;
      if (colours && pair[2] !== null){
        zSums[p] += pair[2];
        zCounts[p]++;
      }
    }
    const size = visible < 2000 ? 4 : visible < 20000 ? 2.5 : 1.5;
    const dot = Math.ceil(size);
    base.fillStyle = style.getPropertyValue("--points");
    for (let i = 0; i < pixels.length; i++){
      if (!pixels[i]) continue;
      if (directColour){
        // Integer edges and full opacity keep the centre pixel at the measured RGB.
        base.fillStyle = points[pixels[i]-1][2] ?? "#a39dad";
        base.fillRect(i%width-Math.floor(dot/2), Math.floor(i/width)-Math.floor(dot/2), dot, dot);
        continue;
      }
      if (colours) base.fillStyle = zCounts[i] ? colours(zSums[i]/zCounts[i]) : "#a39dad";
      base.globalAlpha = Math.min(.97, (colours ? .85 : size === 4 ? .65 : .26) + Math.log2(counts[i])*.12);
      base.fillRect(i%width-size/2, Math.floor(i/width)-size/2, size, size);
    }
    if (!visible){
      base.fillStyle = style.getPropertyValue("--paper");
      base.textAlign = "center";
      base.fillText("No photos in view", (left+right)/2,(top+bottom)/2);
    }
    drawTrend();
    restoreArea();
  }

  function drawTrend(){
    tip.hidden = true;
    const off = trend.value === "off";
    bins.disabled = min.disabled = info.hidden = off;
    if (!points) return;
    ctx.resetTransform();
    ctx.clearRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(background,0,0);
    markers = [];
    if (off) return;
    ctx.save();
    ctx.scale(canvas.width/width, canvas.height/height);
    const {left,top,right,bottom} = frame;
    ctx.beginPath();
    ctx.rect(left-3,top-3,right-left+6,bottom-top+6);
    ctx.clip();
    const [sx, sy] = scales, count = +bins.value;
    // Zoom changes only the viewport. In particular, clipping Y should never
    // drop outliers from the mean or median, or move the original bin edges.
    series ??= xyTrend(points, fullX, count, trend.value === "median");
    const line = getComputedStyle(plot).getPropertyValue("--trend");
    ctx.beginPath();
    let prev;
    for (const bin of series.bins){
      if (bin.n < +min.value){ prev = null; continue; }
      const px = sx.pixel(bin.x), py = sy.pixel(bin.y);
      const connected = prev && (series.exact || bin.index === prev.index+1);
      if (connected) ctx.lineTo(px,py);
      else ctx.moveTo(px,py);
      const range = series.exact ? xyFormat(x.value,bin.x) :
        "[" + xyFormat(x.value,fullX.value(bin.index/count)) + ", " +
        xyFormat(x.value,fullX.value((bin.index+1)/count)) + (bin.index === count-1 ? "]" : ")");
      markers.push({px, py, connected, text:label(x) + " " + range + "\n" +
        label(trend) + " · " + label(y) + " " + xyFormat(y.value,bin.y) + "\n" +
        nf(bin.n) + (bin.n === 1 ? " photo" : " photos")});
      prev = bin;
    }
    ctx.lineJoin = "round";
    ctx.strokeStyle = "rgba(22,21,26,.6)";
    ctx.lineWidth = 4;
    ctx.stroke();
    ctx.strokeStyle = line;
    ctx.lineWidth = 2.25;
    ctx.stroke();
    ctx.fillStyle = line;
    for (const {px,py} of markers){
      ctx.beginPath();
      ctx.arc(px,py,markers.length > 100 ? 1.8 : 3.2,0,Math.PI*2);
      ctx.fill();
    }
    ctx.restore();
    const detail = series.exact ? "exact " + label(x) + " values" :
      x.value === "brightness" ? xyNumber(100/count) + "% intervals" : count + " intervals";
    info.textContent = label(trend) + " · " + detail +
      (markers.length ? "" : " · Too few photos. Lower Min photos.");
  }

  function hover(px, py){
    if (px < frame.left-5 || px > frame.right+5 || py < frame.top-5 || py > frame.bottom+5) return;
    // Along a segment show the nearer measured bin, never an interpolated sample.
    let nearest, distance = 36;
    for (let i=0; i<markers.length; i++){
      const b = markers[i], a = b.connected ? markers[i-1] : b;
      const dx = b.px-a.px, dy = b.py-a.py;
      const t = Math.max(0, Math.min(1, ((px-a.px)*dx+(py-a.py)*dy)/(dx*dx+dy*dy || 1)));
      const d = (px-a.px-t*dx)**2 + (py-a.py-t*dy)**2;
      if (d < distance){ distance = d; nearest = t < .5 ? a : b; }
    }
    // At an intersection keep the trend statistics and the point's Z visible.
    const trendText = nearest?.text;
    if (trendText && !z.value) return trendText;
    nearest = undefined;
    distance = trendText ? 9 : 36;
    for (let j=Math.max(0,py-6); j<=Math.min(height-1,py+6); j++){
      for (let i=Math.max(0,px-6); i<=Math.min(width-1,px+6); i++){
        const index = pixels[j*width+i];
        const d = (i-px)**2+(j-py)**2;
        if (index && d < distance){ distance = d; nearest = j*width+i; }
      }
    }
    if (nearest === undefined) return trendText;
    const pair = points[pixels[nearest]-1];
    let text = label(x) + " " + xyFormat(x.value, pair[0]) + "\n" +
      label(y) + " " + xyFormat(y.value, pair[1]);
    if (counts[nearest] > 1) text += "\n" + nf(counts[nearest]) + " photos at this pixel";
    if (directColour){
      text += "\n" + label(z) + " " + (pair[2] ?? "—");
    } else if (colours){
      const n = zCounts[nearest];
      text += "\n" + label(z) + " " + (n ? xyFormat(z.value, zSums[nearest]/n) : "—");
      if (n && counts[nearest] > 1) text += " (mean of " + nf(n) + ")";
    }
    return trendText ? trendText + "\n\n" + text : text;
  }

  function showTip(e){
    if (!pixels) return;
    const text = hover(Math.round(e.offsetX),Math.round(e.offsetY));
    tip.hidden = !text;
    if (!text) return;
    tip.textContent = text;
    tip.style.left = Math.max(6, Math.min(e.clientX+14, innerWidth-tip.offsetWidth-8)) + "px";
    tip.style.top = (e.clientY+tip.offsetHeight+20 < innerHeight ? e.clientY+12 :
      Math.max(4,e.clientY-tip.offsetHeight-12)) + "px";
  }
  const maxZoom = 128;
  function resetView(){
    for (const v of view){ v.zoom = 1; v.start = 0; }
  }
  function updateZoom(){
    for (const {axis,zoom} of view){
      ui(axis+"Factor").textContent = axis + " " + (+zoom.toPrecision(3)) + "×";
      ui(axis+"Out").disabled = zoom === 1;
      ui(axis+"In").disabled = zoom === maxZoom;
    }
    ui("Fit").disabled = view.every(v => v.zoom === 1);
    canvas.classList.toggle("zoomed", !ui("Fit").disabled);
    updateHelp();
  }
  function requestDraw(){
    tip.hidden = true;
    if (!pendingDraw) pendingDraw = requestAnimationFrame(() => {
      pendingDraw = null;
      draw();
    });
  }
  function clampStart(v, start){
    v.start = Math.max(0, Math.min(1-1/v.zoom, start));
  }
  function zoomAt(v, multiplier, fraction){
    const old = v.zoom;
    v.zoom = Math.max(1,Math.min(maxZoom,old * multiplier));
    if (v.zoom < 1+1e-10) v.zoom = 1;
    if (v.zoom === old) return false;
    // Keep the data value under the cursor fixed, including on log axes.
    clampStart(v, v.start + fraction*(1/old - 1/v.zoom));
    requestDraw();
    return true;
  }
  for (const v of view){
    ui(v.axis+"In").onclick = () => zoomAt(v,2,.5);
    ui(v.axis+"Out").onclick = () => zoomAt(v,.5,.5);
  }
  ui("Fit").onclick = () => { resetView(); requestDraw(); };
  canvas.addEventListener("wheel", e => {
    if (!frame || !e.deltaY || e.ctrlKey || e.metaKey || drag) return;
    const {left, right, top, bottom} = frame;
    const dx = (e.offsetX-left)/(right-left), dy = (bottom-e.offsetY)/(bottom-top);
    const factor = e.deltaY < 0 ? 1.25 : .8;
    const zx = dx >= 0 && dx <= 1 && zoomAt(view[0],factor,dx);
    const zy = dy >= 0 && dy <= 1 && zoomAt(view[1],factor,dy);
    if (zx || zy) e.preventDefault();
  }, {passive:false});
  function updateHelp(){
    ui("ZoomHelp").textContent = canvas.classList.contains("selecting")
      ? "Drag a rectangle to open Selection. Esc cancels."
      : ui("Fit").disabled
        ? "Drag to select photos. Scroll over the plot or an axis to zoom."
        : "Drag to pan. Shift-drag or use Select area to select photos.";
  }
  function setSelecting(on){
    selectArea.setAttribute("aria-pressed", String(on));
    canvas.classList.toggle("selecting", on);
    updateHelp();
  }
  selectArea.onclick = () => setSelecting(!canvas.classList.contains("selecting"));

  // Keep the outline separate from the point canvas so dragging a rectangle
  // never repaints the cloud. Only the original data bounds survive a redraw.
  function showArea(left, right, top, bottom){
    left = Math.max(frame.left,left);
    right = Math.min(frame.right,right);
    top = Math.max(frame.top,top);
    bottom = Math.min(frame.bottom,bottom);
    area.hidden = right <= left || bottom <= top;
    Object.assign(area.style, {left:left+"px", top:top+"px",
      width:(right-left)+"px", height:(bottom-top)+"px"});
  }
  function restoreArea(){
    const rect = selectedRect();
    if (!frame || !rect){ area.hidden = true; return; }
    const [sx,sy] = scales;
    showArea(sx.pixel(rect[0]), sx.pixel(rect[1]), sy.pixel(rect[3]), sy.pixel(rect[2]));
  }
  function plotPoint(e){
    const box = canvas.getBoundingClientRect();
    return {
      x:Math.max(frame.left,Math.min(frame.right,e.clientX-box.left)),
      y:Math.max(frame.top,Math.min(frame.bottom,e.clientY-box.top)),
    };
  }
  function dragArea(e){
    const point = plotPoint(e);
    const left = Math.min(drag.x,point.x), right = Math.max(drag.x,point.x);
    const top = Math.min(drag.y,point.y), bottom = Math.max(drag.y,point.y);
    if (right-left < 3 || bottom-top < 3){ restoreArea(); return; }
    tip.hidden = true;
    showArea(left,right,top,bottom);
    const [sx,sy] = scales;
    const fx = p => (p-frame.left)/(frame.right-frame.left);
    const fy = p => (frame.bottom-p)/(frame.bottom-frame.top);
    return [sx.value(fx(left)), sx.value(fx(right)), sy.value(fy(bottom)), sy.value(fy(top))];
  }
  function endDrag(){
    if (!drag) return;
    const id = drag.id;
    drag = null;
    if (canvas.hasPointerCapture(id)) canvas.releasePointerCapture(id);
    canvas.classList.remove("dragging");
    restoreArea();
  }
  canvas.onpointerdown = e => {
    if (!frame || drag || pendingDraw || e.button !== 0 || !e.isPrimary) return;
    showTip(e);
    const selecting = e.shiftKey || canvas.classList.contains("selecting") ||
      (ui("Fit").disabled && e.pointerType !== "touch");
    if (selecting){
      // Starting in the margin must include points sitting on the axis itself.
      drag = {id:e.pointerId, selecting, ...plotPoint(e)};
    } else {
      if (ui("Fit").disabled) return;
      drag = {id:e.pointerId, x:e.clientX, y:e.clientY, frame, start:view.map(v => v.start)};
      canvas.classList.add("dragging");
    }
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = e => {
    if (!drag){ if (!pendingDraw) showTip(e); return; }
    if (drag.id !== e.pointerId) return;
    if (drag.selecting){ dragArea(e); return; }
    const {left,right,top,bottom} = drag.frame;
    clampStart(view[0], drag.start[0] - (e.clientX-drag.x)/((right-left)*view[0].zoom));
    clampStart(view[1], drag.start[1] + (e.clientY-drag.y)/((bottom-top)*view[1].zoom));
    requestDraw();
  };
  canvas.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    const rect = drag.selecting && dragArea(e);
    endDrag();
    if (!rect) return;
    setSelecting(false);
    tip.hidden = true;
    const title = axes.map(([select],i) => label(select) + " " +
      xyFormat(select.value,rect[2*i]) + " – " + xyFormat(select.value,rect[2*i+1])).join(" / ");
    openSelection({rect,title});
    restoreArea();
  };
  canvas.onpointercancel = canvas.onlostpointercapture = e => { if (drag?.id === e.pointerId) endDrag(); };
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || (!drag && !canvas.classList.contains("selecting"))) return;
    endDrag();
    setSelecting(false);
    tip.hidden = true;
  });
  canvas.onpointerleave = e => { if (e.pointerType !== "touch") tip.hidden = true; };
  document.addEventListener("pointerdown", e => {
    if (points && e.target !== canvas) tip.hidden = true;
  });
  new ResizeObserver(() => {
    if (points && (width !== canvas.clientWidth || height !== canvas.clientHeight)) draw();
  }).observe(canvas);

  form.onsubmit = e => e.preventDefault();
  form.onreset = resetView;
  form.onchange = e => {
    if ([xLog,trend,bins].includes(e.target)) series = null;
    if (e.target === x || e.target === y){
      (e.target === x ? xLog : yLog).checked = false;
      reload();
    } else if (e.target === z){
      zLog.checked = false;
      zMin.value = zMax.value = "";
      reload(true);
    } else if (e.target === zLog){
      updateColours();
    } else if (e.target === xLog || e.target === yLog){
      const v = view[e.target === xLog ? 0 : 1];
      v.start = 0;
      v.zoom = 1;
      draw();
    } else {
      min.value = Math.max(1, Math.floor(min.valueAsNumber || 1));
      drawTrend();
    }
  };
  ui("XYSwap").onclick = () => {
    [x.value,y.value] = [y.value,x.value];
    [xLog.checked,yLog.checked] = [yLog.checked,xLog.checked];
    reload();
  };
  return {init, query, clear, render};
}
