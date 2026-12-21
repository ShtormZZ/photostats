/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

function createPlot3D(ui, reload){
  const el = key => ui("3D" + key);
  const canvas = el("Canvas"), ctx = canvas.getContext("2d"), tip = ui("Tip");
  const layer = document.createElement("canvas"), ink = layer.getContext("2d");
  const colour = el("Colour"), form = el("Controls");
  const axes = ["X","Y","Z"].map(name => ({name, select:el(name), log:el(name+"Log")}));
  const logKey = key => key === "iso" || key === "exposure";
  const pole = Math.PI/2;
  const views = {XY:[0,0], XZ:[0,pole], YZ:[-pole,0]};
  let yaw = .62, pitch = .38, zoom = 1, panX = 0, panY = 0;
  let points, coords, colours, frame, drag, lastXY;
  let pixels, depths, hits, ratio;

  function init(options, extra){
    const defaults = ["brightness","sharpness","iso"];
    axes.forEach(({select}, i) => {
      const items = i === 2 ? options.concat(extra.filter(a => a.key !== "color")) : options;
      for (const {key,label} of items){
        const selected = key === defaults[i];
        select.append(new Option(label,key,selected,selected));
      }
    });
  }

  function fromXY(){
    const keys = axes.map(a => ui("XY"+a.name).value);
    const logs = axes.map(a => ui("XY"+a.name+"Log").checked);
    const signature = JSON.stringify([keys,logs]);
    if (signature === lastXY) return;
    lastXY = signature;
    colour.value = keys[2] === "color" ? "color" : "z";
    if (!keys[2] || keys[2] === "color" || keys.slice(0,2).includes(keys[2])){
      keys[2] = ["iso","contrast","brightness"].find(k => !keys.slice(0,2).includes(k));
      logs[2] = logKey(keys[2]);
    }
    axes.forEach(({select,log},i) => {
      select.value = keys[i];
      log.checked = logs[i] && logKey(keys[i]);
    });
  }

  function query(params){
    for (const {name,select,log} of axes){
      for (const o of select.options){
        o.disabled = axes.some(a => a.select !== select && a.select.value === o.value);
      }
      log.parentElement.hidden = !logKey(select.value);
      log.disabled = true;
      params.set(name.toLowerCase(),select.value);
    }
    return params;
  }

  function clear(){
    cancelAnimationFrame(frame);
    frame = drag = points = coords = colours = pixels = depths = hits = null;
    layer.width = canvas.width = 0;
    el("Plot").hidden = el("Tools").hidden = true;
  }

  function render(data){
    const status = ui("Status"), n = data.points.length;
    if (!n){
      status.textContent = data.skipped ? "No complete XYZ triples for these axes · " +
        nf(data.skipped) + " skipped." : "No photos match these filters.";
      return;
    }
    status.textContent = nf(n) + (n === 1 ? " photo" : " photos") + " plotted · " +
      nf(data.skipped) + " missing a coordinate";
    points = data.points;
    coords = new Float32Array(3*n);
    colours = new Uint32Array(n);
    axes.forEach((a,i) => {
      a.key = a.select.value;
      a.label = a.select.selectedOptions[0].textContent;
      a.low = a.high = points[0][i];
      for (const p of points){
        a.low = Math.min(a.low,p[i]);
        a.high = Math.max(a.high,p[i]);
      }
      a.log.disabled = a.low <= 0 || a.low === a.high;
      normalize(a,i);
    });
    el("Plot").hidden = el("Tools").hidden = false;
    paint();
  }

  function normalize(a,i){
    a.scaled = a.log.checked && !a.log.disabled;
    a.scale = xyScale(a.key,a.low,a.high,a.scaled);
    a.constant = a.low === a.high && a.key !== "brightness";
    for (let j = 0; j < points.length; j++){
      coords[3*j+i] = a.constant ? 0 : a.scale.position(points[j][i]) - .5;
    }
  }

  function paint(){
    const z = axes[2], direct = colour.value === "color";
    let missing = 0;
    for (let i = 0; i < points.length; i++){
      if (direct){
        const shade = points[i][3];
        if (!shade) missing++;
        colours[i] = shade ? parseInt(shade.slice(1),16) : 0x928c9e;
      } else {
        const [r,g,b] = xyRGB[Math.round((coords[3*i+2]+.5)*256)];
        colours[i] = (r<<16) | (g<<8) | b;
      }
    }
    const label = direct ? "Dominant colour" : z.label + (z.scaled ? " (log)" : "");
    canvas.setAttribute("aria-label","3D plot of " + axes.map(a => a.label).join(", ") +
      ", coloured by " + label);
    el("Name").textContent = label;
    el("Low").textContent = direct ? (missing ? nf(missing) + " unavailable (grey)" : "") :
      xyFormat(z.key,z.constant ? z.low : z.scale.value(0));
    el("High").hidden = el("Ramp").hidden = direct || z.constant;
    if (!direct && !z.constant){
      el("High").textContent = xyFormat(z.key,z.scale.value(1));
      el("Ramp").style.background = "linear-gradient(to right," +
        xyStops.map(c => "rgb(" + c + ")").join(",") + ")";
    }
    schedule();
  }

  function schedule(){
    if (!points) return;
    tip.hidden = true;
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function draw(){
    frame = null;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    ratio = Math.min(devicePixelRatio,2);
    const width = Math.round(w*ratio), height = Math.round(h*ratio);
    if (!pixels || width !== canvas.width || height !== canvas.height){
      canvas.width = layer.width = width;
      canvas.height = layer.height = height;
      pixels = ink.createImageData(width,height);
      depths = new Float32Array(width*height);
      hits = new Uint32Array(width*height);
    }
    ctx.setTransform(ratio,0,0,ratio,0,0);
    ctx.clearRect(0,0,w,h);
    const cx = w*(.5+panX), cy = h*(.5+panY);
    // Orthographic camera. Each column gives screen x, screen y and depth
    // of one unit along the corresponding data axis.
    const c = Math.cos(yaw), s = Math.sin(yaw), u = Math.cos(pitch), v = Math.sin(pitch);
    const basis = [[c,v*s,u*s],[0,-u,v],[-s,v*c,u*c]];
    const lengths = w > 550 ? [1.5,1,1.2] : [1,1,1];
    const span = j => basis.reduce((sum,b,i) => sum + Math.abs(b[j])*lengths[i],0);
    const size = zoom * Math.min(Math.max(80,w-(w<470 ? 84 : 146))/span(0),(h-104)/span(1));
    const vectors = basis.map((b,i) => b.map(t => t*lengths[i]*size));
    const project = p => [
      cx + vectors.reduce((sum,b,i) => sum + b[0]*p[i],0),
      cy + vectors.reduce((sum,b,i) => sum + b[1]*p[i],0)
    ];
    const ticks = axes.map((a,i) => {
      if (a.constant) return [[0,a.low]];
      const limit = Math.max(2,Math.min(6,Math.floor(Math.hypot(...vectors[i].slice(0,2))/52)));
      if (a.key === "taken" || a.key === "time_of_day"){
        return [0,.5,1].map(t => [t-.5,a.scale.value(t)]);
      }
      const values = a.scale.ticks(limit);
      if (values.length < 2) return [[-.5,a.scale.value(0)],[.5,a.scale.value(1)]];
      return values.map(n => [a.scale.position(n)-.5,n]);
    });
    drawGrid(basis,project,ticks);
    drawPoints(vectors,cx,cy);
    drawLabels(vectors,project,ticks,w,h);
    el("Factor").textContent = Math.round(zoom*100)+"%";
    el("Out").disabled = zoom <= .5;
    el("In").disabled = zoom >= 8;
    for (const [name,[y,p]] of Object.entries(views)){
      el(name).setAttribute("aria-pressed",yaw === y && pitch === p);
    }
  }

  function line(a,b){
    ctx.moveTo(...a);
    ctx.lineTo(...b);
  }

  function drawGrid(basis,project,ticks){
    // Put the grid on the three faces farthest from the camera.
    for (let i = 0; i < 3; i++){
      if (Math.abs(basis[i][2]) < .001) continue;
      const j = (i+1)%3, k = (i+2)%3;
      function face(x,y){
        const p = [];
        p[i] = basis[i][2] > 0 ? -.5 : .5;
        p[j] = x;
        p[k] = y;
        return project(p);
      }
      ctx.beginPath();
      ctx.moveTo(...face(-.5,-.5));
      ctx.lineTo(...face(-.5,.5));
      ctx.lineTo(...face(.5,.5));
      ctx.lineTo(...face(.5,-.5));
      ctx.closePath();
      ctx.fillStyle = ["#211f29","#24232d","#1d1d26"][i];
      ctx.fill();
      ctx.strokeStyle = "#534e60";
      ctx.stroke();
      ctx.beginPath();
      for (const [t] of ticks[j]) line(face(t,-.5),face(t,.5));
      for (const [t] of ticks[k]) line(face(-.5,t),face(.5,t));
      ctx.strokeStyle = "#393745";
      ctx.stroke();
    }
  }

  function drawLabels(vectors,project,ticks,w,h){
    const used = [], compact = w < 470;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    function label(text,x,y,angle,colour,axis){
      const width = ctx.measureText(text).width + 6;
      const dx = (Math.abs(Math.cos(angle))*width + Math.abs(Math.sin(angle))*14)/2;
      const dy = (Math.abs(Math.sin(angle))*width + Math.abs(Math.cos(angle))*14)/2;
      if (x < dx || y < dy || x > w-dx || y > h-dy ||
          used.some(r => r.axis !== axis && Math.abs(x-r.x)<dx+r.dx && Math.abs(y-r.y)<dy+r.dy)) return;
      used.push({x,y,dx,dy,axis});
      ctx.save();
      ctx.translate(x,y);
      ctx.rotate(angle);
      ctx.fillStyle = colour;
      ctx.fillText(text,0,0);
      ctx.restore();
    }
    const marks = [];
    axes.forEach((a,i) => {
      const [x,y] = vectors[i], length = Math.hypot(x,y);
      if (length < 8) return;
      // Choose the outer edge of the box along this axis.
      let nx = -y/length, ny = x/length;
      if (Math.abs(x)<.01 ? nx>0 : ny<0){ nx = -nx; ny = -ny; }
      const p = vectors.map(([vx,vy]) => vx*nx + vy*ny > 0 ? .5 : -.5);
      const at = (t,d) => {
        p[i] = t;
        const [px,py] = project(p);
        return [px+d*nx,py+d*ny];
      };
      ctx.beginPath();
      line(at(-.5,0),at(.5,0));
      for (const [t] of ticks[i]) line(at(t,0),at(t,5));
      ctx.strokeStyle = "#91899f";
      ctx.stroke();
      const angle = x < 0 ? Math.atan2(-y,-x) : Math.atan2(y,x);
      ctx.font = "bold 12px Bahnschrift, sans-serif";
      const full = a.name + " · " + a.label;
      const title = ctx.measureText(full).width < length-6 ? full : a.name;
      label(title,...at(0,compact ? 30 : 36),angle,"#ede8df",i);
      ctx.font = "11px Consolas, monospace";
      let end = -Infinity;
      for (const [t,n] of ticks[i]){
        const text = xyFormat(a.key,n);
        const half = ctx.measureText(text).width/2 + 3;
        if (length*t - half < end) continue;
        marks.push([text,...at(t,14),angle,"#c1bbcc",i]);
        end = length*t + half;
      }
    });
    ctx.font = "11px Consolas, monospace";
    for (const mark of marks) label(...mark);
  }

  function drawPoints(vectors,cx,cy){
    const {width:w,height:h,data} = pixels;
    const [a,b,c] = vectors.map(v => v.map(n => n*ratio));
    cx *= ratio;
    cy *= ratio;
    // Keep the nearest sample at each pixel. This also makes hover lookup
    // independent of catalogue size and avoids sorting every frame.
    depths.fill(-Infinity);
    hits.fill(0);
    data.fill(0);
    const radius = Math.round(ratio*(points.length < 2000 ? 3 : points.length < 20000 ? 2 :
      points.length < 200000 ? 1 : .35));
    const offsets = [];
    for (let dy = -radius; dy <= radius; dy++){
      for (let dx = -radius; dx <= radius; dx++){
        if (dx*dx + dy*dy <= radius*radius) offsets.push(dy*w+dx);
      }
    }
    for (let i = 0, j = 0; i < points.length; i++, j+=3){
      const x = coords[j], y = coords[j+1], z = coords[j+2];
      const px = Math.round(cx+a[0]*x+b[0]*y+c[0]*z);
      const py = Math.round(cy+a[1]*x+b[1]*y+c[1]*z);
      if (px<radius || px>=w-radius || py<radius || py>=h-radius) continue;
      const d = a[2]*x+b[2]*y+c[2]*z, rgb = colours[i];
      for (const offset of offsets){
        const pos = py*w + px + offset;
        if (depths[pos] >= d) continue;
        depths[pos] = d;
        hits[pos] = i+1;
        data[pos*4] = rgb>>>16;
        data[pos*4+1] = (rgb>>>8)&255;
        data[pos*4+2] = rgb&255;
        data[pos*4+3] = 255;
      }
    }
    ink.putImageData(pixels,0,0);
    ctx.drawImage(layer,0,0,w/ratio,h/ratio);
  }

  function inspect(e){
    if (!hits || frame) return;
    const box = canvas.getBoundingClientRect();
    const x = Math.round((e.clientX-box.left)*ratio), y = Math.round((e.clientY-box.top)*ratio);
    const radius = Math.ceil((e.pointerType === "touch" ? 14 : 6)*ratio);
    let nearest = radius*radius+1, index;
    for (let j = Math.max(0,y-radius); j <= Math.min(canvas.height-1,y+radius); j++){
      for (let i = Math.max(0,x-radius); i <= Math.min(canvas.width-1,x+radius); i++){
        const hit = hits[j*canvas.width+i], distance = (x-i)**2 + (y-j)**2;
        if (hit && distance < nearest){ nearest = distance; index = hit-1; }
      }
    }
    tip.hidden = index === undefined;
    if (tip.hidden) return;
    const point = points[index];
    const lines = axes.map((a,i) => a.label + "  " + xyFormat(a.key,point[i]));
    if (colour.value === "color") lines.push("Dominant colour  " + (point[3] || "unavailable"));
    tip.textContent = lines.join("\n");
    tip.style.left = Math.max(6,Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8))+"px";
    tip.style.top = (e.clientY+tip.offsetHeight+20 < innerHeight ? e.clientY+12 :
      Math.max(4,e.clientY-tip.offsetHeight-12))+"px";
  }

  function rotate(y,p){
    yaw = y;
    pitch = Math.max(-pole,Math.min(pole,p));
    schedule();
  }

  function magnify(factor,x = 0,y = 0){
    const next = Math.max(.5,Math.min(8,zoom*factor));
    if (zoom === next) return;
    panX = x + (panX-x)*next/zoom;
    panY = y + (panY-y)*next/zoom;
    zoom = next;
    schedule();
  }

  function home(){
    zoom = 1;
    panX = panY = 0;
    rotate(.62,.38);
  }

  function reset(){
    form.reset();
    lastXY = null;
    home();
  }

  for (const [name,angles] of Object.entries(views)){
    el(name).onclick = () => {
      panX = panY = 0;
      rotate(...angles);
    };
  }
  el("Reset").onclick = home;
  el("In").onclick = () => magnify(1.25);
  el("Out").onclick = () => magnify(.8);
  canvas.addEventListener("wheel",e => {
    if (!points || e.ctrlKey) return;
    e.preventDefault();
    const box = canvas.getBoundingClientRect();
    magnify(e.deltaY < 0 ? 1.15 : 1/1.15,
      (e.clientX-box.left)/box.width-.5,(e.clientY-box.top)/box.height-.5);
  },{passive:false});
  canvas.onkeydown = e => {
    if (!points || e.ctrlKey || e.altKey || e.metaKey) return;
    switch (e.key){
      case "ArrowLeft": rotate(yaw+.1,pitch); break;
      case "ArrowRight": rotate(yaw-.1,pitch); break;
      case "ArrowUp": rotate(yaw,pitch-.1); break;
      case "ArrowDown": rotate(yaw,pitch+.1); break;
      case "+": case "=": magnify(1.25); break;
      case "-": magnify(.8); break;
      case "Home": home(); break;
      default: return;
    }
    e.preventDefault();
  };
  canvas.onpointerdown = e => {
    if (!points || drag || e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    tip.hidden = true;
    drag = {id:e.pointerId,x:e.clientX,y:e.clientY,yaw,pitch,panX,panY,pan:e.shiftKey};
  };
  canvas.onpointermove = e => {
    if (!drag) return inspect(e);
    if (drag.id !== e.pointerId) return;
    const dx = e.clientX-drag.x, dy = e.clientY-drag.y;
    if (!drag.moved && Math.hypot(dx,dy) < 3) return;
    drag.moved = true;
    if (drag.pan){
      panX = drag.panX + dx/canvas.clientWidth;
      panY = drag.panY + dy/canvas.clientHeight;
      schedule();
    } else rotate(drag.yaw-dx*.01,drag.pitch+dy*.01);
  };
  canvas.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    if (!drag.moved) inspect(e);
    drag = null;
  };
  canvas.onlostpointercapture = canvas.onpointercancel = e => {
    if (drag?.id === e.pointerId) drag = null;
  };
  canvas.onpointerleave = e => { if (e.pointerType !== "touch") tip.hidden = true; };
  document.addEventListener("pointerdown",e => {
    if (points && e.target !== canvas) tip.hidden = true;
  });
  form.onsubmit = e => e.preventDefault();
  form.onchange = e => {
    const axis = axes.find(a => a.select === e.target);
    if (axis){
      axis.log.checked = logKey(axis.select.value);
      reload();
    } else if (points){
      const i = axes.findIndex(a => a.log === e.target);
      if (i >= 0) normalize(axes[i],i);
      paint();
    }
  };
  new ResizeObserver(schedule).observe(canvas);
  return {init,fromXY,query,render,clear,reset};
}
