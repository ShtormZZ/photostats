# PhotoArchiveMax — statistics for a personal photo archive
# Copyright (C) 2026 Sergey Inyutin
# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the real Timeline UI with an installed Chromium browser and fake photos.

No browser packages or downloads are required. The local server and browser
profile are temporary. --no-sandbox is available for restricted test hosts.
"""

import argparse
import base64
import io
import json
import os
import secrets
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import raw_pairs
from tools.test_timeline import make_fixture
from flask import Response, jsonify, request
from PIL import Image
from werkzeug.serving import WSGIRequestHandler, make_server


EARLY_SCRIPT = r"""
<script>
window.timelineTestErrors = [];
window.addEventListener("error", e => window.timelineTestErrors.push(e.message));
if (!sessionStorage.getItem("timeline-test-reload")){
  const realFetch = window.fetch.bind(window);
  const schedule = window.setTimeout.bind(window);
  window.fetch = (url, options) => {
    if (url !== "/api/job") return realFetch(url, options);
    window.fetch = realFetch;
    return Promise.resolve(new Response("<p>Scanner unavailable</p>", {status:500}));
  };
  window.setTimeout = (callback, delay, ...args) => {
    if (callback.name !== "pollJob") return schedule(callback, delay, ...args);
    window.firstJobRetry = {callback, delay};
    window.setTimeout = schedule;
    return 0;
  };
}
</script>
"""

SCRIPT = r"""
<script>
(async () => {
  const checks = JSON.parse(sessionStorage.getItem("timeline-test-checks") || "[]");
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const check = (name, ok) => { if (!ok) throw new Error(name); checks.push(name); };
  const wait = async (predicate, name) => {
    for (let i = 0; i < 400; i++){ if (predicate()) return; await delay(20); }
    throw new Error("Timed out: " + name);
  };
  const settled = () => wait(() => photoTimeline.started && !photoTimeline.loading &&
    !photoTimeline.error && !photoTimeline.updating.size && !photoTimeline.layoutFrame && !photoTimeline.resizeTimer &&
    !photoTimeline.days.some(d => d.allLoading), "Timeline settled");
  const thumbsIdle = () => !activeThumbs.size && !thumbCacheReads && !photoTimeline.pendingRatios.size && !measuringThumbQueue.first &&
    !(state.page === "timeline" && (photoTimeline.frame || thumbScrollTimer)) && !nextThumb();
  const change = (id, value) => {
    const input = $(id);
    if (input.type === "checkbox") input.checked = value; else input.value = value;
    input.dispatchEvent(new Event("change", {bubbles:true}));
  };
  const byTime = items => items.slice().sort((a, b) => a.taken.localeCompare(b.taken) || a.id - b.id);
  const captureOrder = items => [items.filter(it => it.mark === "great"),
    items.filter(it => it.mark !== "great" && it.mark !== "bad"),
    items.filter(it => it.mark === "bad")].flatMap(byTime);
  const ids = items => items.map(it => it.id);
  const inCaptureOrder = items => JSON.stringify(ids(items)) === JSON.stringify(ids(captureOrder(items)));
  const portfolioOptions = () => ["portfolioShowBorders", "portfolioShowDates", "portfolioShowBigPics"].map($);
  const sharpnessBadge = id => document.querySelector(
    `#timelineStage .timeline-photo[data-pid="${id}"] .timeline-sharpness`);
  const sharpnessColors = id => [...sharpnessBadge(id).children].map(score => getComputedStyle(score).color).join(" / ");
  const visibleSharpness = (id, ...expected) => {
    const badge = sharpnessBadge(id);
    if (!badge?.getClientRects().length) return false;
    const tile = badge.parentElement.getBoundingClientRect(), box = badge.getBoundingClientRect();
    return box.top >= tile.top && box.top <= tile.top + 5 && box.right <= tile.right &&
      box.right >= tile.right - 5 && [...badge.children].map(score => score.textContent).join() === expected.join();
  };
  const toolbarOnOneLine = () => {
    const controls = document.querySelectorAll(".timeline-view-controls > *, .timeline-filters > :not(.timeline-extra), .timeline-extra > *");
    const boxes = [...controls].filter(el => el.getClientRects().length).map(el => el.getBoundingClientRect());
    return Math.max(...boxes.map(box => box.top)) < Math.min(...boxes.map(box => box.bottom));
  };
  const hoverPreview = $("photoHoverPreview");
  const hoverPointer = (button, type) => button.dispatchEvent(new PointerEvent(type, {pointerType:"mouse"}));
  const hoverPhoto = async button => {
    await wait(() => !photoTimeline.frame && !thumbScrollTimer, "tile settled before hover");
    hoverPointer(button, "pointerenter");
    await wait(() => !hoverPreview.hidden && hoverPreview.querySelector("img")?.naturalWidth, "hover preview loaded");
    return hoverPreview.querySelector("img");
  };
  const previewFits = () => {
    const box = hoverPreview.getBoundingClientRect();
    return box.left >= 0 && box.top >= 0 &&
      box.right <= document.documentElement.clientWidth + 1 && box.bottom <= document.documentElement.clientHeight + 1;
  };
  const previewShowsPhoto = (button, image, photo = photos.get(Number(button.dataset.pid))) => {
    const rect = image.getBoundingClientRect(), tile = button.getBoundingClientRect();
    return image.currentSrc === new URL(thumbnailURL(photo, 800), location.href).href &&
      Math.abs(rect.width / rect.height - image.naturalWidth / image.naturalHeight) < .01 &&
      (rect.width > tile.width || rect.height > tile.height) && previewFits();
  };
  const cardTaken = () => {
    const label = $("detail").querySelector("dl > :first-child"), value = label?.nextElementSibling;
    return label?.textContent === "Taken" && value?.getClientRects().length ? value.textContent : null;
  };
  const revealDay = async day => {
    const index = photoTimeline.days.indexOf(day);
    const top = $("timelineStage").getBoundingClientRect().top + scrollY;
    scrollTo(0, top + photoTimeline.offsets[index]); schedulePhotoTimeline();
    await wait(() => photoTimeline.mounted.has(day.day), "day mounted");
    return photoTimeline.mounted.get(day.day);
  };
  const countSteadyRenderWork = selector => {
    const styles = new Set([...$("timelineStage").querySelectorAll(selector)].map(tile => tile.style));
    const assign = Object.assign, rect = Element.prototype.getBoundingClientRect, load = loadTimelineDays;
    const ended = photoTimeline.ended, work = {styles:0, stage:0, lateReads:0};
    Object.assign = (target, ...sources) => {
      if (styles.has(target)) work.styles++;
      return assign(target, ...sources);
    };
    Element.prototype.getBoundingClientRect = function(){
      if (this.id === "timelineStage") work.stage++;
      if (this.id === "timelineFooter" || this.classList.contains("timeline-photos")) work.lateReads++;
      return rect.call(this);
    };
    loadTimelineDays = () => {};
    photoTimeline.ended = false;
    try {
      renderPhotoTimeline();
      renderPhotoTimeline();
    } finally {
      photoTimeline.ended = ended;
      loadTimelineDays = load;
      Object.assign = assign;
      Element.prototype.getBoundingClientRect = rect;
    }
    return work;
  };
  const finish = result => {
    const output = document.createElement("pre"); output.id = "timelineTestResult";
    output.hidden = true;
    result.width = innerWidth;
    output.textContent = JSON.stringify(result); document.body.appendChild(output);
  };
  try {
    await wait(() => state.page === "timeline" && photoTimeline.days.length, "initial Timeline");
    await settled();
    check("JavaScript started without errors", !window.timelineTestErrors.length);
    if (sessionStorage.getItem("timeline-test-reload")){
      check("Reload resets tags, rating, unrated and limit settings", !photoTimeline.tags.length &&
        photoTimeline.ratingMode === "good" && photoTimeline.includeUnrated &&
        !photoTimeline.limitDaily && !$("timelineLimit").checked &&
        $("timelineRating").value === "good" && $("timelineUnrated").checked);
      check("Reload clears the extra filter and its option", !photoTimeline.extraType && !photoTimeline.extraValue &&
        $("timelineFilter").value === "" && $("timelineFilterSummary").getAttribute("aria-disabled") === "true");
      check("Reload turns all Portfolio display options off", portfolioOptions().every(input => !input.checked));
      check("Reload turns the sharpness overlay off", !$("timelineShowSharpness").checked);
      check("Reload collapses Help", $("timelineHelp").hidden && $("timelineHelpToggle").getAttribute("aria-expanded") === "false");
      check("No horizontal overflow", document.documentElement.scrollWidth <= innerWidth + 1);
      const savedOrder = photoTimeline.order;
      const flowTiles = () => [...$("timelineStage").querySelectorAll(".timeline-photo")];
      const visibleFlow = () => flowTiles().filter(button => !button.inert);
      const wheel = deltaY => $("timelineStage").dispatchEvent(new WheelEvent("wheel", {deltaY,cancelable:true}));
      change("timelineView", "flow");
      await wait(() => visibleFlow().length && visibleFlow()[0].classList.contains("in"), "Flow thumbnails");
      check("Flow starts at the oldest day with all ratings and no sort control",
        $("flowOrder").value === "time" && $("timelineRating").value === "all" && $("timelineUnrated").checked &&
        !$("timelineOrder").getClientRects().length && photoTimeline.days[0].day === "2019-01-01" &&
        visibleFlow()[0].dataset.pid === "3001" && !$("portfolioShowBigPics").getClientRects().length);
      check("Flow starts at the existing density with five choices beside Speed",
        $("flowDensity").getClientRects().length && $("flowDensity").value === "1" &&
        [...$("flowDensity").options].map(option => Number(option.value)).join() === "0.9,1,1.1,1.2,1.3");
      check("Flow layers use effective ratings", ["bad","1","2","3",null,"4","5","great"]
        .every((mark, i) => flowLayer({mark}) === [0,0,0,0,1,1,2,2][i]) &&
        flowLayer({rating:5}) === 2 && flowLayer({rating:5,mark:"bad"}) === 0);
      const portrait = visibleFlow()[0], decoded = portrait.querySelector("img");
      check("Flow keeps a thin black border inside each photo's bounds", visibleFlow().every(button => {
        const style = getComputedStyle(button);
        return style.border === "1px solid rgb(0, 0, 0)" && style.boxSizing === "border-box";
      }));
      check("Flow uses the decoded orientation when catalogue dimensions are missing",
        decoded.naturalHeight > decoded.naturalWidth && Math.abs(portrait.offsetWidth / portrait.offsetHeight - .75) < .02);
      check("Flow prioritises portrait orientation over the Portfolio square crop",
        flowPhotoShape({id:3001, width:1600, height:1200, sharp_center_l:"very sharp", sharp_edge_l:"soft"}) ===
        portfolioTileSizes.portrait);
      check("Flow requests the primary photo for foreground tiles, including high-density displays",
        new URL(portrait.thumbJob.url, location.href).searchParams.get("s") === "1400" &&
        flowThumbnailSize({mark:"5"}, 620, 2) === 2100 && flowThumbnailSize({mark:"great"}, 620, 3) === 2800);
      const trajectories = [];
      for (let i = 0; i < 400; i++){
        const photo = {id:100000 + i, mark:["bad","4","5","great",null][i%5], width:[3,4,8][i%3], height:4};
        trajectories.push(placeFlowPhoto(photo, 1920, 950, trajectories, 25.2));
      }
      check("Flow varies size within 20% and preserves Portfolio shapes", trajectories.every(tile => {
        const shape = portfolioPhotoShape(tile.photo);
        const factor = Math.max(tile.w, tile.h) / [140,224,520][tile.layer];
        return factor >= .8 && factor <= 1.2 && Math.abs(tile.w/tile.h - shape.width/shape.height) < .001;
      }));
      check("Flow varies each shot's speed within 10% of its layer", [0,1,2].every(layer => {
        const shots = trajectories.filter(tile => tile.layer === layer), base = [.8,1,1.22][layer];
        // A crowded track can reject the faster trajectories to avoid collisions.
        // Check the available speed range on an empty track and the bounds on both.
        const free = shots.map(tile => placeFlowPhoto(tile.photo, 1920, 950, [], 25.2).speed / base);
        const speeds = free.concat(shots.map(tile => tile.speed / base));
        return Math.min(...speeds) >= .9 - 1e-8 && Math.max(...speeds) <= 1.1 + 1e-8 &&
          Math.max(...free) - Math.min(...free) > .1;
      }));
      // Check the whole shared path, including brief passes between animation frames.
      const foregroundClear = tiles => {
        const paired = new Set();
        for (const [index, a] of tiles.entries()){
          for (const b of tiles.slice(index + 1)){
            if (b.start >= a.end) break;
            if (Math.max(a.layer, b.layer) !== 2 || a.layer === 1 || b.layer === 1) continue;
            const dy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
            if (dy <= 0) continue;
            const end = Math.min(a.end, b.end);
            const separation = time => (b.start - time) * b.speed - (a.start - time) * a.speed;
            // The newer photo enters from the right. If it passes the older
            // one, their left edges coincide somewhere along the way.
            const dx = Math.min(separation(b.start), separation(end));
            const overlap = Math.min(a.w - dx, a.w, b.w);
            if (overlap <= 0) continue;
            if (a.layer === 0 || b.layer === 0 || paired.has(a) || paired.has(b)) return false;
            if (overlap * dy > .10001 * Math.min(a.w * a.h, b.w * b.h)) return false;
            paired.add(a); paired.add(b);
          }
        }
        return true;
      };
      check("Small Flow photos never pass behind large ones, in either entry order", foregroundClear(trajectories));
      const foreground = [];
      for (let i = 0; i < 100; i++){
        const photo = {id:101000 + i, mark:i%2 ? "5" : "great", width:i%3 ? 4 : 3, height:4};
        foreground.push(placeFlowPhoto(photo, 1920, 950, foreground, 25.2));
      }
      check("Even a run of 5 and 5+ photos only overlaps in pairs by at most 10%", foregroundClear(foreground));
      check("Flow limits occlusion even when faster photos pass slower ones", trajectories.every((tile, index) => {
        if (index && tile.start <= trajectories[index-1].start) return false;
        const nearby = trajectories.filter(other => other !== tile && other.end > tile.start && other.start < tile.end &&
          (other.layer > tile.layer || other.layer === tile.layer && other.start > tile.start));
        for (let step = 0; step <= 20; step++){
          const time = tile.start + (tile.end - tile.start) * step / 20;
          const x = (tile.start - time) * tile.speed;
          let covered = 0;
          for (const other of nearby){
            if (other.start >= time || other.end <= time) continue;
            const ox = (other.start - time) * other.speed;
            covered += Math.max(0, Math.min(x + tile.w, ox + other.w) - Math.max(x, ox)) *
              Math.max(0, Math.min(tile.y + tile.h, other.y + other.h) - Math.max(tile.y, other.y));
          }
          if (covered > .40001 * tile.w * tile.h) return false;
        }
        return true;
      }));
      const tile = visibleFlow().at(-1), startX = tile.getBoundingClientRect().left;
      await wait(() => tile.getBoundingClientRect().left < startX, "Flow moves left");
      $("flowPlay").click();
      const pausedX = tile.getBoundingClientRect().left;
      await delay(80);
      check("Pause stops Flow", pausedX === tile.getBoundingClientRect().left);
      wheel(15);
      await wait(() => tile.getBoundingClientRect().left < pausedX, "Flow forward");
      wheel(-15);
      await wait(() => Math.abs(tile.getBoundingClientRect().left - pausedX) < .1, "Flow back");
      check("Flow hides ratings and sharpness", !tile.querySelector(".timeline-badge").getClientRects().length &&
        !tile.querySelector(".timeline-sharpness")?.getClientRects().length);
      $("flowPlay").click();
      tile.click();
      await wait(() => state.shown?.id === Number(tile.dataset.pid), "open Flow card");
      const cardX = tile.getBoundingClientRect().left;
      await delay(80);
      check("Flow holds its place while inspecting a photo", cardX === tile.getBoundingClientRect().left);
      closeDetail();
      await wait(() => tile.getBoundingClientRect().left < cardX, "resume Flow");
      $("flowPlay").click();
      const centreX = button => {
        const box = button.getBoundingClientRect();
        return box.left + box.width / 2;
      };
      const middle = $("timelineStage").clientWidth / 2;
      const epoch = photoTimeline.epoch;
      for (const factor of [1.3, 1.2, 1.1, .9, 1]){
        const central = visibleFlow().sort((a,b) => Math.abs(centreX(a) - middle) - Math.abs(centreX(b) - middle))[0];
        const oldX = centreX(central), oldWidth = central.getBoundingClientRect().width;
        const scale = Math.sqrt(Number($("flowDensity").value) / factor);
        change("flowDensity", String(factor));
        await new Promise(requestAnimationFrame);
        check("Density " + factor + " keeps the central photo, pause, speed and selection",
          central.isConnected && Math.abs(centreX(central) - oldX) < 1 &&
          Math.abs(central.getBoundingClientRect().width - oldWidth * scale) < 1 &&
          $("flowPlay").textContent === "Play" && $("flowSpeed").value === "1" && photoTimeline.epoch === epoch);
      }
      $("flowPlay").click();
      change("timelineLimit", true);
      await wait(() => visibleFlow().length && photoTimeline.days[0]?.items.length === 15, "Flow highlights");
      check("Flow uses the daily limit and chronological order", photoTimeline.days.every(day =>
        !day.expanded && day.items.length <= 15 && JSON.stringify(ids(day.items)) === JSON.stringify(ids(byTime(day.items)))));
      const highlights = photoTimeline.days.flatMap(day => ids(day.items)).sort();
      const sample = highlights.slice(0, 5);
      for (let pass = 0; pass < 12; pass++){
        const last = sample.at(-1);
        shuffleFlow(sample, last);
        if (sample[0] === last || sample.slice().sort().join() !== highlights.slice(0, 5).join())
          throw new Error("Repeated or missing photo at a shuffle boundary");
      }
      check("Each random pass contains every selected ID once and avoids a boundary repeat", sample.length === 5);
      change("flowOrder", "random");
      await wait(() => visibleFlow().length && !photoTimeline.loading, "shuffled Flow highlights");
      visibleFlow()[0].click();
      await wait(() => state.shown, "random Flow card");
      check("Random shuffles the full filtered selection across days after the daily limit",
        ids(state.deck).sort().join() === highlights.join() && ids(state.deck).join() !== ids(byTime(state.deck)).join() &&
        new Set(state.deck.map(photoDay)).size > 1 && state.shown.id === state.deck[0].id);
      const second = state.deck[1].id;
      step(1);
      check("Flow card arrows follow the shuffled order", state.shown.id === second);
      closeDetail();
      change("timelineLimit", false);
      await wait(() => visibleFlow().length && !photoTimeline.loading, "random Flow batch");
      visibleFlow()[0].click();
      check("Random loads a bounded batch of distinct photos", state.deck.length === 64 && new Set(ids(state.deck)).size === 64);
      closeDetail();
      selectTimelineTag("missingflowtag", true);
      await wait(() => photoTimeline.ended && !$("timelineRefresh").disabled, "empty random Flow selection");
      check("Random honours empty filters", !flowTiles().length && $("timelineStatus").textContent.includes("No dated photos"));
      selectTimelineTag("missingflowtag", false);
      await postJSON("/api/tags/2003?tag=singleflow");
      selectTimelineTag("singleflow", true);
      await wait(() => visibleFlow().length === 1 && visibleFlow()[0].dataset.pid === "2003", "one-photo random Flow");
      const firstPass = visibleFlow()[0];
      await wait(() => {
        if (firstPass.isConnected) wheel(100000);
        return !firstPass.isConnected && visibleFlow().length === 1;
      }, "second random pass");
      visibleFlow()[0].click();
      check("A short shuffled selection opens the current pass without old duplicates", ids(state.deck).join() === "2003");
      closeDetail();
      change("flowOrder", "time");
      await wait(() => visibleFlow().length === 1 && visibleFlow()[0].dataset.pid === "2003", "one-photo Flow");
      const single = visibleFlow()[0];
      wheel(100000);
      await wait(() => !single.isConnected && visibleFlow().some(button => button.dataset.pid === "2003"), "Flow wraps");
      check("A single photo loops without duplicate visible copies", visibleFlow().length === 1);
      selectTimelineTag("singleflow", false);
      change("timelineView", "portfolio");
      await settled();
      check("Leaving Flow restores the shared rating and date order", $("timelineRating").value === "good" &&
        photoTimeline.order === savedOrder && $("timelineOrder").getClientRects().length &&
        !$("flowPlay").getClientRects().length && !$("flowDensity").getClientRects().length && !$("flowOrder").getClientRects().length &&
        !$("timelineStage").querySelector(".timeline-photo[style*='translate3d']"));
      return finish({ok:true, checks, errors:window.timelineTestErrors});
    }
    check("Limit defaults off and days automatically expand", !photoTimeline.limitDaily &&
      photoTimeline.days.every(day => day.expanded));
    check("Show all is hidden without a daily limit", [...document.querySelectorAll(".timeline-toggle-all")].every(b => b.hidden));
    check("No horizontal overflow", document.documentElement.scrollWidth <= innerWidth + 1);
    check("Sharpness starts hidden", !$("timelineShowSharpness").checked && !sharpnessBadge(2003)?.getClientRects().length);
    change("timelineShowSharpness", true);
    const measured = sharpnessBadge(2003);
    check("Timeline stacks centre and edge scores coloured by sharpness band in the upper right", visibleSharpness(2003, "43.25", "18") &&
      measured.firstElementChild.getBoundingClientRect().top < measured.lastElementChild.getBoundingClientRect().top &&
      sharpnessColors(2003) === "rgb(193, 223, 119) / rgb(255, 179, 115)");
    check("Timeline shows an available zero score and skips unmeasured photos",
      visibleSharpness(2002, "0") && sharpnessColors(2002) === "rgb(255, 133, 133)" &&
      !!$("timelineStage").querySelector(".timeline-photo[data-pid]:not(:has(.timeline-sharpness))"));
    change("timelineShowSharpness", false);
    check("Turning sharpness off hides scores on mounted tiles", !sharpnessBadge(2003).getClientRects().length);
    const toolbar = document.querySelector(".timeline-controls"), help = $("timelineHelp"), helpButton = $("timelineHelpToggle");
    check("Filters sit to the right of the view controls",
      !!$("timelineFilter").closest(".timeline-filters") &&
      Math.abs($("timelineRefresh").getBoundingClientRect().right - toolbar.getBoundingClientRect().right) < 1);
    check("The toolbar stays within the scrollbar gutter", toolbar.getBoundingClientRect().right <= document.documentElement.clientWidth + 1);
    if (innerWidth >= 1440) check("The wide Timeline toolbar fits on one line", toolbarOnOneLine());
    if (innerWidth <= 360) check("Timeline controls wrap on a narrow screen", !toolbarOnOneLine());
    check("Help starts collapsed", help.hidden && !help.getClientRects().length && helpButton.getAttribute("aria-expanded") === "false");
    helpButton.click();
    check("Help expands below the controls with Timeline instructions", helpButton.getAttribute("aria-expanded") === "true" &&
      help.getBoundingClientRect().top >= toolbar.getBoundingClientRect().bottom &&
      !!help.querySelector(".timeline-help-timeline").getClientRects().length);
    helpButton.click();
    check("Help can be collapsed again", help.hidden && helpButton.getAttribute("aria-expanded") === "false");

    check("Initial scanner failure leaves Timeline usable and schedules a retry",
      !$("job").hidden && $("job").textContent.includes("Scanner status unavailable") &&
      window.firstJobRetry?.delay === 15000 && photoTimeline.days.length > 0);
    await window.firstJobRetry.callback();
    check("Scanner polling recovers after the failed initial request", $("job").hidden);

    const fetchAPI = window.fetch.bind(window);
    const htmlError = () => new Response("<p>Server error</p>", {status:500, headers:{"Content-Type":"text/html"}});
    const failures = new Map([["/api/stats", htmlError]]);
    window.fetch = (url, options) => {
      const failure = failures.get(new URL(url, location.origin).pathname);
      return failure ? Promise.resolve().then(() => failure(options)) : fetchAPI(url, options);
    };
    $("pageStats").click();
    await wait(() => !$("statsLoadStatus").hidden, "initial Statistics error");
    check("Initial HTML error replaces the Statistics loading state",
      $("tally").textContent === "Statistics unavailable" && $("statsError").textContent.includes("HTTP 500") &&
      !$("statsError").textContent.includes("Previous") && !$("statsError").querySelector("p"));
    check("Statistics error and Retry fit the viewport", $("statsLoadStatus").scrollWidth <= $("statsLoadStatus").clientWidth);
    failures.delete("/api/stats");
    $("statsRetry").click();
    await wait(() => state.statsLoaded && $("statsLoadStatus").hidden && !ctl.selection, "Statistics retry");

    const [centreMin, centreMax] = $("sharpCenter").querySelectorAll('input[type="range"]');
    const [, edgeMax] = $("sharpEdge").querySelectorAll('input[type="range"]');
    const setRangeInput = (input, value) => {
      input.value = value;
      input.dispatchEvent(new Event("input", {bubbles:true}));
    };
    const commitRange = input => input.dispatchEvent(new Event("change", {bubbles:true}));
    const csvFilters = () => new URL($("pathsCsv").href).searchParams;
    check("Statistics shows the full sharpness ranges even when some bands have no photos",
      !$("sharpCard").hidden && centreMin.value === "0" && centreMax.value === "4" && edgeMax.value === "4" &&
      centreMin.getAttribute("aria-valuetext") === "very soft" &&
      centreMax.getAttribute("aria-valuetext") === "very sharp");
    setRangeInput(centreMin, 2);
    setRangeInput(centreMax, 3);
    check("Dragging a Statistics slider previews the range without changing the selection",
      centreMin.getAttribute("aria-valuetext") === "medium" && !picked("sharp_center").length);
    commitRange(centreMax);
    await wait(() => state.statsLoaded && !ctl.selection, "centre sharpness filter");
    check("Statistics applies every band in a selected range to the list and export",
      picked("sharp_center").join() === "23-37,37-55" &&
      ids(listItems).sort((a, b) => a - b).join() === "27,2003" &&
      csvFilters().getAll("sharp_center").join() === "23-37,37-55" &&
      $("chips").textContent.includes("medium–sharp"));
    setRangeInput(edgeMax, 0);
    commitRange(edgeMax);
    await wait(() => state.statsLoaded && !ctl.selection, "combined sharpness filters");
    check("Centre and edge sharpness ranges combine",
      ids(listItems).join() === "27" && csvFilters().get("sharp_edge") === "0-12");
    [...$("chips").querySelectorAll(".chip")].find(chip => chip.textContent.startsWith("Sharpness, centre"))
      .querySelector("button").click();
    await wait(() => state.statsLoaded && !ctl.selection, "removed centre sharpness filter");
    check("Removing a sharpness chip resets only its own sliders",
      centreMin.value === "0" && centreMax.value === "4" && edgeMax.value === "0" &&
      !picked("sharp_center").length && picked("sharp_edge").length === 1);
    $("chips").querySelector(".clear-all").click();
    await wait(() => state.statsLoaded && !ctl.selection, "cleared sharpness filters");
    check("Clearing Statistics filters restores both full ranges",
      edgeMax.value === "4" && !picked("sharp_center").length && !picked("sharp_edge").length);

    const tallyBeforeFailure = $("tally").textContent;
    const loadedBeforeFailure = state.loadedAt;
    state.jobNow = 100;
    failures.set("/api/stats", () => new Response("{broken", {headers:{"Content-Type":"application/json"}}));
    failures.set("/api/geo", () => new Response("<p>Unexpected page</p>", {headers:{"Content-Type":"text/html"}}));
    failures.set("/api/random", () => { throw new TypeError("Network unavailable"); });
    failures.set("/api/timeline", htmlError);
    failures.set("/api/folders", htmlError);
    $("viewFolders").click();
    toggleFilter("camera", "Camera 00");
    await wait(() => ["statsError", "geoBodyError", "stripError", "tlCameraError", "listError"]
      .every(id => $(id).textContent), "failed Statistics panels");
    check("Malformed JSON marks Statistics as stale and preserves the last successful load time",
      $("statsError").textContent.includes("Invalid JSON") &&
      $("statsError").textContent.includes("Previous statistics") &&
      $("tally").textContent === tallyBeforeFailure && state.loadedAt === loadedBeforeFailure);
    check("Selection, map, random photos and camera timeline show their own load errors",
      $("listError").textContent.includes("folder list") && $("geoBodyError").textContent.includes("Expected JSON") &&
      $("stripError").textContent.includes("random photos") && $("tlCameraError").textContent.includes("HTTP 500") &&
      !$("tlCameraError").textContent.includes("Previous"));
    failures.clear();
    $("statsRetry").click();
    await wait(() => state.statsLoaded && ["statsError", "geoBodyError", "stripError", "tlCameraError", "listError"]
      .every(id => !$(id).textContent), "Statistics panels recover");
    check("Retry reloads the active filter and clears its errors",
      picked("camera")[0] === "Camera 00" && $("tlCameraNote").textContent === "Camera 00" && state.loadedAt === 100);

    const geoSlider = $("geoBody").querySelector("input");
    const geoGroupHead = $("g-geo").querySelector(".group-head");
    const geoFetch = window.fetch, geoRequests = [];
    let deliverOldGeo, oldGeoSignal;
    window.fetch = (url, options) => {
      const request = new URL(url, location.origin);
      if (request.pathname === "/api/geo"){
        const level = Number(request.searchParams.get("level"));
        geoRequests.push(level);
        if (level === 5){
          oldGeoSignal = options.signal;
          return new Promise(resolve => {
            deliverOldGeo = () => resolve(Response.json({withGeo:0, level}));
          });
        }
      }
      return geoFetch(url, options);
    };
    geoSlider.focus({preventScroll:true});
    [2, 3].forEach(level => setRangeInput(geoSlider, level));
    await delay(65);
    [6, 7, 8].forEach(level => setRangeInput(geoSlider, level));
    check("The Places slider updates immediately and waits before fetching", geoSlider.value === "8" && !geoRequests.length);
    await wait(() => geoRequests.length && !ctl.geo, "debounced Places request");
    check("Five slider inputs fetch only the final level and keep keyboard focus",
      geoRequests.join() === "8" && document.activeElement === geoSlider &&
      $("geoBody").querySelector(".geo-count").textContent === "2 places");

    setRangeInput(geoSlider, 5);
    await wait(() => deliverOldGeo, "held Places response");
    setRangeInput(geoSlider, 6);
    deliverOldGeo();
    await wait(() => !ctl.geo, "aborted Places response");
    check("A late response cannot reset the Places slider while the next level waits",
      oldGeoSignal.aborted && geoSlider.isConnected && geoSlider.value === "6");
    await wait(() => geoRequests.at(-1) === 6 && !ctl.geo, "latest Places response");

    setRangeInput(geoSlider, 9);
    geoGroupHead.click();
    await delay(260);
    check("Closing Where stops the pending slider request", geoRequests.join() === "8,5,6");
    geoGroupHead.click();
    await wait(() => geoRequests.at(-1) === 9 && !ctl.geo, "Places after reopening Where");

    setRangeInput(geoSlider, 10);
    $("pageTasks").click();
    await delay(260);
    check("Leaving Statistics stops the pending slider request", geoRequests.join() === "8,5,6,9");
    $("pageStats").click();
    await wait(() => geoRequests.at(-1) === 10 && !ctl.geo, "Places after returning to Statistics");
    check("Returning to Statistics applies the last level once", geoRequests.join() === "8,5,6,9,10");
    window.fetch = geoFetch;

    const mapFits = [], mapMarkers = [];
    window.L = {
      map: () => ({fitBounds: bounds => mapFits.push(bounds), invalidateSize(){}, remove(){}}),
      tileLayer: () => ({addTo(){}}),
      layerGroup: () => ({addTo(){ return this; }, clearLayers(){ mapMarkers.length = 0; }}),
      divIcon: options => options,
      marker: (_coordinates, {icon}) => {
        const marker = {selected: icon.html.includes('class="geo-dot sel"')};
        return {
          addTo(){ mapMarkers.push(marker); return this; },
          bindTooltip(){ return this; },
          on(_event, handler){ marker.click = handler; return this; }
        };
      }
    };
    const placeRows = () => [...$("geoBody").querySelectorAll(".rows > .row")];
    const placesSettled = () => state.statsLoaded && !ctl.geo && !ctl.selection;
    const selectedPlaceBounds = () => {
      const [south, west, north, east] = picked("geo")[0].split(",").map(Number);
      return JSON.stringify([[south, west], [north, east]]);
    };
    $("geoBody").querySelector(".geo-warn button").click();
    await wait(() => $("geoMap") && mapMarkers.length === 2, "opened Places map");
    const initialFits = mapFits.length;
    placeRows()[0].click();
    await wait(placesSettled, "selected place from the list");
    check("Choosing a place highlights its marker and brings it into view",
      placeRows()[0].classList.contains("on") && mapMarkers[0].selected && !mapMarkers[1].selected &&
      mapFits.length === initialFits + 1 && JSON.stringify(mapFits.at(-1)) === selectedPlaceBounds() &&
      $("tally").querySelector("b")?.textContent === "1");
    await loadGeo();
    check("Redrawing the chosen place preserves the current map view",
      mapMarkers[0].selected && mapFits.length === initialFits + 1);

    mapMarkers[1].click();
    await wait(placesSettled, "selected place from the map");
    check("Choosing another marker updates both the Places list and the map view",
      placeRows()[1].classList.contains("on") && !mapMarkers[0].selected && mapMarkers[1].selected &&
      mapFits.length === initialFits + 2 && JSON.stringify(mapFits.at(-1)) === selectedPlaceBounds());
    placeRows()[1].click();
    await wait(placesSettled, "cleared place");
    check("Clearing the place removes the marker highlight without refitting the map",
      !picked("geo").length && !mapMarkers.some(marker => marker.selected) && mapFits.length === initialFits + 2);
    $("geoBody").querySelector(".geo-bar button").click();
    await wait(() => !ctl.geo && !$("geoMap"), "closed Places map");
    delete window.L;

    const folderPaths = () => [...$("list").querySelectorAll(".fpath")].map(path => path.title).join(",");
    await wait(() => !ctl.selection && folderPaths(), "folder selection");
    const folderHead = $("folderListHead");
    const selectionHeader = $("selectionHeader"), selectionPanel = selectionHeader.parentElement;
    const selectionExtras = $("selectionExtras"), stripToggle = $("stripToggle");
    const hits = el => {
      const {left, top, width, height} = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(left + width / 2, top + height / 2));
    };
    const pinnedSelection = (mode, legend) => {
      const header = selectionHeader.getBoundingClientRect(), panel = selectionPanel.getBoundingClientRect();
      const topbar = document.querySelector(".topbar").getBoundingClientRect();
      let legendTop = header.bottom;
      if (legend){
        const extras = selectionExtras.getBoundingClientRect();
        check(mode + " keeps the export row and Random photos below the pinned controls",
          Math.abs(extras.top - header.bottom) <= 1 && hits($("pathsCsv")) && hits($("reshuffle")) &&
          hits($("strip").querySelector(".cell")));
        legendTop = extras.bottom;
      }
      check(mode + " keeps the Selection controls above the scrolled results",
        Math.abs(header.top - Math.max(panel.top, topbar.bottom)) <= 1 &&
        ["viewFiles", "viewFolders", "viewPhotos", "sortBy", "sortDir"].every(id => hits($(id))) &&
        (!legend || Math.abs(legend.getBoundingClientRect().top - legendTop) <= 1 && hits(legend)));
    };
    const checkRandomPhotosToggle = async (mode, legend) => {
      const stripCell = $("strip").querySelector(".cell");
      const extrasBottom = () => selectionExtras.getBoundingClientRect().bottom;
      const legendAtExtras = () => Math.abs(legend.getBoundingClientRect().top - extrasBottom()) <= 1;
      const expandedBottom = extrasBottom();
      check(mode + " places hide directly before others",
        stripToggle.nextElementSibling === $("reshuffle") && stripToggle.textContent === "hide" &&
        stripToggle.getAttribute("aria-expanded") === "true");
      stripToggle.click();
      await wait(() => legendAtExtras() && extrasBottom() < expandedBottom, mode + " collapsed Random photos");
      check(mode + " collapses Random photos and keeps show and the headings in view",
        !stripCell.getClientRects().length && stripToggle.textContent === "show" &&
        stripToggle.getAttribute("aria-expanded") === "false" && $("reshuffle").disabled &&
        hits(stripToggle) && hits(legend));
      stripToggle.click();
      await wait(() => legendAtExtras() && Math.abs(extrasBottom() - expandedBottom) <= 1, mode + " expanded Random photos");
      check(mode + " restores the same random photos and enables others",
        hits(stripCell) && stripToggle.textContent === "hide" &&
        stripToggle.getAttribute("aria-expanded") === "true" && !$("reshuffle").disabled);
    };
    const scrollSelection = async index => {
      const row = $("list").children[index], top = row.getBoundingClientRect().top;
      row.scrollIntoView({block:"start"});
      await wait(() => row.getBoundingClientRect().top < top - 100, "scrolled Selection");
    };
    const resetSelectionScroll = () => { selectionPanel.scrollTop = 0; window.scrollTo(0, 0); };
    check("Folders show headings that match the folder rows",
      $("fileListHead").hidden && !folderHead.hidden &&
      [...folderHead.children].map(cell => cell.textContent).join(",") === "Folder path,Date range,Photos" &&
      getComputedStyle(folderHead).gridTemplateColumns ===
        getComputedStyle($("list").querySelector(".frow")).gridTemplateColumns);
    check("Folders default to the highest photo count",
      [...$("sortBy").options].map(option => option.value).join(",") === "count,folder,first,last" &&
      $("sortBy").value === "count" && $("sortDir").textContent === "↓" && folderPaths() === "bulk,fixture");
    change("sortBy", "folder");
    await wait(() => !ctl.selection && folderPaths() === "fixture,bulk", "folders by path descending");
    $("sortDir").click();
    await wait(() => !ctl.selection && folderPaths() === "bulk,fixture", "folders by path ascending");
    const folders = Array.from({length:80}, (_, i) => ({folder:"archive/folder-" + i, n:i + 1}));
    renderFolders({items:folders, total:folders.length});
    await scrollSelection(40);
    pinnedSelection("Folders", folderHead);
    await checkRandomPhotosToggle("Folders", folderHead);
    resetSelectionScroll();
    await loadFolders();
    $("viewFiles").click();
    await wait(() => !ctl.selection && listItems.length, "files after folder sorting");
    check("Returning to Files restores its headings and photo sort",
      !$("fileListHead").hidden && folderHead.hidden &&
      $("sortBy").value === "taken" && $("sortDir").textContent === "↑");
    await scrollSelection(30);
    pinnedSelection("Files", $("fileListHead"));
    await checkRandomPhotosToggle("Files", $("fileListHead"));
    resetSelectionScroll();
    change("sortBy", "name");
    $("sortDir").click();
    stripToggle.click();
    $("viewFolders").click();
    await wait(() => !ctl.selection && folderPaths(), "returning to sorted folders");
    check("File sorting leaves the folder sort and direction intact",
      $("sortBy").value === "folder" && $("sortDir").textContent === "↑" && folderPaths() === "bulk,fixture");
    check("Files and Folders share the Random photos visibility setting",
      !stripToggle.hidden && stripToggle.textContent === "show" && $("stripContent").hidden);
    stripToggle.click();
    $("viewFiles").click();
    check("File sorting can be restored independently of folder sorting",
      $("sortBy").value === "name" && $("sortDir").textContent === "↓");

    const selectionLimit = state.limit, selectionFilters = state.filters;
    const randomTile = $("strip").querySelector(".cell").getBoundingClientRect();
    state.limit = 50;
    const expectedGallery = await fetch("/api/photos?" + params({limit:120})).then(r => r.json());
    const galleryTiles = () => [...$("list").querySelectorAll(".timeline-photo")];
    const galleryIds = () => galleryTiles().map(tile => Number(tile.dataset.pid));
    const galleryFetch = window.fetch;
    let deliverGalleryPage, galleryPageRequests = 0;
    window.fetch = (url, options) => {
      const request = new URL(url, location.origin);
      if (request.pathname === "/api/photos" && Number(request.searchParams.get("offset")) > 0){
        galleryPageRequests++;
        return new Promise(resolve => {
          deliverGalleryPage = () => resolve(galleryFetch(url, options));
        });
      }
      return galleryFetch(url, options);
    };
    $("viewPhotos").click();
    await wait(() => galleryTiles().length === state.limit, "first gallery page");
    const [firstTile, secondTile] = galleryTiles().map(tile => tile.getBoundingClientRect());
    check("Photos and Random photos use the same thumbnail dimensions",
      randomTile.width > 0 && Math.abs(firstTile.width - randomTile.width) < 1 &&
      Math.abs(firstTile.height - randomTile.height) < 1);
    check("Photos fill the grid from left to right in the current selection order",
      $("fileListHead").hidden && folderHead.hidden && $("selectionStrip").hidden &&
      $("viewPhotos").getAttribute("aria-pressed") === "true" && $("sortBy").value === "name" &&
      firstTile.top === secondTile.top && firstTile.left < secondTile.left &&
      galleryTiles().some(tile => tile.getBoundingClientRect().top > firstTile.top) &&
      galleryIds().join() === ids(expectedGallery.items.slice(0, state.limit)).join());
    $("sheetFoot").firstElementChild.scrollIntoView({block:"end"});
    await wait(() => deliverGalleryPage, "scrolling loads the next gallery page");
    pinnedSelection("Photos");
    galleryTiles().at(-1).click();
    step(1);
    deliverGalleryPage();
    await wait(() => state.shown?.id === expectedGallery.items[state.limit].id &&
      galleryTiles().length === expectedGallery.total, "photo card and gallery continue across the same page boundary");
    check("The gallery shows all matching photos in order and shares a pending page with the card",
      galleryPageRequests === 1 && !$("sheetFoot").childElementCount &&
      galleryIds().join() === ids(expectedGallery.items).join() && state.deck === listItems);
    window.fetch = galleryFetch;
    const cardTile = galleryTiles()[state.limit], cardPhoto = state.shown, savedComment = cardPhoto.comment;
    check("Photos use the Timeline badge for RAW, ratings, tags and comments",
      galleryTiles().some(tile => !tile.querySelector(".raw-badge").hidden) &&
      galleryTiles().every((tile, i) => {
        const photo = listItems[i];
        return tile.querySelector(".raw-badge").hidden === !photo.has_raw &&
          tile.querySelector(".timeline-badge").textContent === ratingBadgeText(effRating(photo)) &&
          tile.querySelector(".timeline-tags-badge").hidden === !tagsOf(photo).length &&
          tile.querySelector(".timeline-comment-badge").hidden === !photo.comment;
      }));
    await saveComment(cardPhoto, "Gallery comment");
    check("Editing the open photo updates the comment indicator on its gallery tile",
      !cardTile.querySelector(".timeline-comment-badge").hidden && cardTile.dataset.photoTooltip.includes("Gallery comment"));
    await saveComment(cardPhoto, savedComment || "");
    closeDetail();

    state.filters = {};
    change("sortBy", "sharpness");
    const gallerySharpness = () => $("list").querySelector('[data-pid="2003"] .timeline-sharpness');
    await wait(() => !ctl.selection && gallerySharpness(), "sorted gallery sharpness");
    const sharpBadge = gallerySharpness();
    const bounds = sharpBadge.getBoundingClientRect(), tileBounds = sharpBadge.parentElement.getBoundingClientRect();
    check("Sharpness sorts show the same coloured centre and edge readings in the top right as Timeline",
      [...sharpBadge.children].map(score => score.textContent).join() === "43.25,18" &&
      [...sharpBadge.children].map(score => getComputedStyle(score).color).join(" / ") ===
        "rgb(193, 223, 119) / rgb(255, 179, 115)" &&
      bounds.top >= tileBounds.top && bounds.top <= tileBounds.top + 5 &&
      bounds.right <= tileBounds.right && bounds.right >= tileBounds.right - 5);
    change("sortBy", "taken");
    await wait(() => !ctl.selection && gallerySharpness(), "gallery sorted by capture date");
    check("Other gallery sorts hide the sharpness overlay", !gallerySharpness().getClientRects().length);
    state.limit = selectionLimit;
    state.filters = selectionFilters;
    $("sortDir").click();

    let deliverObsoleteError, supersededSignal;
    failures.set("/api/stats", options => new Promise(resolve => {
      supersededSignal = options.signal;
      deliverObsoleteError = () => resolve(htmlError());
    }));
    const obsoleteStats = load();
    await wait(() => deliverObsoleteError, "superseded Statistics request held");
    failures.clear();
    state.filters = {};
    setView("files", false);
    await load();
    deliverObsoleteError();
    await obsoleteStats;
    check("A cancelled filter request cannot replace newer Statistics with an error",
      supersededSignal.aborted && state.statsLoaded && $("statsLoadStatus").hidden);

    await wait(() => !ctl.selection && listItems.length, "photo list for failed edits");
    const edit = listItems[0], previousEdits = [edit.mark, edit.tags, edit.comment];
    openDetail(edit, listItems);
    const mark = edit.mark === "bad" ? "great" : "bad";
    failures.set("/api/mark/" + edit.id, () => Response.json({ok:true, mark, error:"Rating rejected"}, {status:400}));
    failures.set("/api/tags/" + edit.id, htmlError);
    failures.set("/api/comment/" + edit.id, () => { throw new TypeError("Network unavailable"); });
    const toastContains = text => $("toast").classList.contains("on") && $("toast").textContent.includes(text);
    setMark(edit, mark);
    await wait(() => toastContains("Rating rejected") && !$("detail").querySelector(".rate.busy"), "failed rating");
    saveTags(edit, ["test"]);
    await wait(() => toastContains("Could not save the tags") && !$("detail").querySelector(".tagctl.busy"), "failed tags");
    const comment = $("detail").querySelector(".notebox textarea");
    comment.value = "Draft to keep";
    comment.dispatchEvent(new FocusEvent("blur"));
    await wait(() => toastContains("Could not save the comment") && !$("detail").querySelector(".notebox.busy"), "failed comment");
    check("Failed writes leave photo metadata intact, release busy controls and keep the comment draft",
      [edit.mark, edit.tags, edit.comment].every((value, i) => value === previousEdits[i]) && comment.value === "Draft to keep");
    failures.set("/api/open/" + edit.id, () => Response.json({ok:false,error:"File unavailable"}, {status:404}));
    $("detail").querySelector('.acts [data-a="open"]').click();
    await wait(() => toastContains("File unavailable"), "failed file action");
    check("Photo card shows a structured error from a failed file action", toastContains("Could not open the file"));
    window.fetch = fetchAPI;
    comment.dispatchEvent(new FocusEvent("blur"));
    await wait(() => edit.comment === "Draft to keep" && !photoIsSaving(edit, "comment"), "retry comment save");
    check("A failed comment can be retried from the same draft", comment.value === edit.comment);
    await saveComment(edit, previousEdits[2] || "");
    closeDetail();

    const shared = listItems.find(it => it.rating && !it.mark);
    const oldTags = tagsOf(shared), oldComment = shared.comment;
    const ratingCount = rating => state.ratingItems.find(row => row.k === rating)?.v || 0;
    const exif = String(shared.rating), exifCount = ratingCount(exif), greatCount = ratingCount("great");
    const sharedMarkURL = "/api/mark/" + shared.id;
    let heldMark, markRequests = [];
    window.fetch = (url, options) => {
      if (url.startsWith("/api/random?")) return Promise.resolve(Response.json({items:[shared]}));
      if (url.startsWith(sharedMarkURL + "?")){
        markRequests.push(new URL(url, location.origin).searchParams.get("value"));
        if (markRequests.length === 1) return new Promise(resolve => { heldMark = () => resolve(fetchAPI(url, options)); });
      }
      return fetchAPI(url, options);
    };
    await loadStrip();
    check("List and random responses share one photo record", stripItems[0] === shared && photos.get(shared.id) === shared);
    const sharedRow = photoNodes(".c-tags", shared.id)[0].closest(".lrow");
    const stripThumb = $("strip").querySelector(".cell");
    const stripPreview = await hoverPhoto(stripThumb);
    check("Selection strip thumbnails show a larger photo in its original aspect ratio",
      previewShowsPhoto(stripThumb, stripPreview, shared) &&
      $("photoHoverInfo").textContent.startsWith(shared.filename + "\nTaken: "));
    stripThumb.closest(".right").dispatchEvent(new Event("scroll"));
    check("Scrolling Selection dismisses the preview", hoverPreview.hidden && !hoverPreview.querySelector("img"));
    const filename = sharedRow.querySelector(".nm");
    const filenamePreview = await hoverPhoto(filename);
    check("Hovering the filename previews the photo without expanding the row",
      previewShowsPhoto(filename, filenamePreview, shared) && !sharedRow.classList.contains("open"));
    sharedRow.click();
    check("Clicking the filename still expands the row and dismisses the preview", sharedRow.classList.contains("open") && hoverPreview.hidden);
    const expandedThumb = sharedRow.nextElementSibling.querySelector(".pic");
    const expandedHoverImage = await hoverPhoto(expandedThumb);
    check("Expanded Selection thumbnails use the same larger preview", previewShowsPhoto(expandedThumb, expandedHoverImage, shared));
    expandedThumb.click();
    check("Clicking an expanded thumbnail opens the card and dismisses the preview", state.shown === shared && hoverPreview.hidden);
    closeDetail();
    sharedRow.click();
    $("strip").querySelector(".rate .great").click();
    await wait(() => heldMark, "rating write held");
    sharedRow.click(); sharedRow.nextElementSibling.querySelector(".pic").click();
    check("Opening the list card during a rating save shows the same photo and busy state",
      state.shown === shared && !!$("detail").querySelector(".rate.busy"));
    $("detail").querySelector(".rate .great").click();
    check("A second rating action while the first is pending sends no write", markRequests.length === 1);
    heldMark();
    await wait(() => shared.mark === "great" && !photoIsSaving(shared, "mark"), "shared rating saved");
    check("Rating from the strip updates the list card and counts exactly once",
      !!$("detail").querySelector(".rate .great.on") && ratingCount(exif) === exifCount - 1 && ratingCount("great") === greatCount + 1);

    const obsoletePhoto = {...shared};
    let releaseStaleStrip;
    const trackedFetch = window.fetch;
    window.fetch = (url, options) => url.startsWith("/api/random?")
      ? new Promise(resolve => { releaseStaleStrip = () => resolve(Response.json({items:[obsoletePhoto]})); })
      : trackedFetch(url, options);
    const staleStrip = loadStrip();
    await wait(() => releaseStaleStrip, "old strip snapshot held");
    $("detail").querySelector(".rate .great").click();
    await wait(() => !shared.mark && !photoIsSaving(shared, "mark"), "shared rating cleared");
    check("Repeating the rating from the list clears the manual mark and restores EXIF counts",
      markRequests.join("/") === "great/" && effRating(shared) === exif &&
      ratingCount(exif) === exifCount && ratingCount("great") === greatCount);
    await saveTags(shared, ["sharedqa"]);
    const cardTagInput = $("detail").querySelector(".tagctl input");
    cardTagInput.value = "Sea_Side-1";
    cardTagInput.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
    await wait(() => !photoIsSaving(shared, "tags") && tagsOf(shared).includes("sea_side-1"), "card tag with separators");
    const fiveTags = ["aa", "bb", "cc", "d".repeat(24), "e".repeat(24)];
    await saveTags(shared, fiveTags.slice(0, 4));
    const cardTags = () => $("detail").querySelector(".tagctl");
    check("Card and expanded row count the four saved tags", TAG_MAX === 5 && TAG_LEN === 24 &&
      cardTags().querySelector(".tag-count").textContent === "4/5" &&
      sharedRow.nextElementSibling.querySelector(".tag-count").textContent === "4/5");
    const fifthInput = cardTags().querySelector("input");
    fifthInput.value = fiveTags[4];
    fifthInput.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
    await wait(() => !photoIsSaving(shared, "tags") && tagsOf(shared).length === 5, "fifth card tag");
    check("All five tags wrap in the card and the input closes at capacity",
      cardTags().querySelector(".tag-count").textContent === "5/5" && !cardTags().querySelector("input") &&
      cardTags().querySelectorAll(".tg").length === 5 && cardTags().scrollWidth <= cardTags().clientWidth + 1);
    const tagCell = sharedRow.querySelector(".c-tags");
    check("The complete list is available on hover", tagCell.title === fiveTags.join(" "));
    if (innerWidth > 760){
      tagCell.style.width = "85px";
      await wait(() => tagCell.querySelector(".tag-more")?.textContent === "+2", "two hidden tags");
      check("Compact tags show complete names and count only hidden tags", tagCell.firstElementChild.textContent === "aa bb cc");
      tagCell.style.width = "600px";
      await wait(() => tagCell.textContent === tagCell.title, "all tags fit on resize");
      tagCell.style.width = "";
    }
    cardTags().querySelector(".tg button").click();
    await wait(() => !photoIsSaving(shared, "tags") && cardTags().querySelector("input"), "free fifth slot");
    await saveTags(shared, ["sharedqa"]);
    await saveComment(shared, "Shared   comment");
    releaseStaleStrip(); await staleStrip;
    check("An older photo response preserves the saved rating, tags and comment",
      stripItems[0] === shared && !shared.mark && shared.tags === "sharedqa" && shared.comment === "Shared comment" &&
      $("strip").querySelector(".note").title === shared.comment && photoNodes(".c-tags", shared.id)[0].textContent === shared.tags);
    closeDetail(); $("strip").querySelector(".cell").click();
    check("Reopening the card from the strip shows saved tags and the normalized comment",
      state.shown === shared && $("detail").querySelector(".tagctl .tg").textContent.includes("sharedqa") &&
      $("detail").querySelector(".notebox textarea").value === shared.comment);

    let releaseStats, countReads = 0;
    window.fetch = (url, options) => {
      const response = fetchAPI(url, options);
      if (!url.startsWith("/api/stats?") || ++countReads !== 1) return response;
      return response.then(snapshot => new Promise(resolve => { releaseStats = () => resolve(snapshot); }));
    };
    toggleFilter("camera", shared.camera);
    await wait(() => releaseStats && !ctl.selection, "old filtered statistics held");
    await setMark(shared, "great");
    releaseStats();
    await wait(() => state.statsLoaded && countReads === 2 && !ctl["photo-counts"], "filtered counts refreshed");
    const filteredCounts = (await fetchAPI("/api/stats?" + params()).then(r => r.json())).charts;
    check("A stale statistics response rereads rating and tag counts for the new filter",
      JSON.stringify(state.ratingItems) === JSON.stringify(filteredCounts.rating) &&
      JSON.stringify(state.tagItems) === JSON.stringify(filteredCounts.tags) && state.shown === shared);
    window.fetch = fetchAPI;
    await setMark(shared, "great");
    closeDetail();

    const sharedPanel = document.querySelector(".right");
    $("pageIndepth").click();
    await wait(() => $("depthX").options.length > 1, "In-depth options");
    check("In-depth opens without a selected axis, measure or Selection",
      !$("depthX").value && !$("depthY").value && !$("depthValue").value &&
      $("depthResults").hidden && !sharedPanel.getClientRects().length);
    const depthOption = (key, name) => [...$("depthFilters").querySelectorAll("input")]
      .find(box => box.name === key && box.value === name);
    const depthChoices = key => [...$("depthFilters").querySelectorAll('input[name="' + key + '"]')]
      .filter(box => !box.parentElement.hidden).map(box => box.value);
    check("Clear is visible and disabled with default filters",
      $("depthClear").getClientRects().length && $("depthClear").disabled && $("depthClear").textContent === "Clear");
    depthOption("year", "2019").click();
    check("Year narrows all three equipment menus before choosing any axes",
      depthChoices("brand").join() === "Brand A" && depthChoices("camera").join() === "Camera 00" &&
      depthChoices("lens").join() === "Lens 00" && depthChoices("year").length === 2);
    depthOption("year", "2020").click();
    check("Adding a year expands equipment choices", depthChoices("brand").includes("Brand B"));
    depthOption("brand", "Brand B").click();
    check("Brand narrows cameras and lenses without losing the explicit year selection",
      depthChoices("camera").join() === "Camera 01" && depthChoices("lens").includes("Lens 01") &&
      !depthChoices("lens").includes("Lens 02") && depthChoices("brand").includes("Brand A") &&
      depthOption("year", "2019").checked &&
      depthOption("year", "2019").parentElement.classList.contains("depth-unmatched"));
    depthOption("brand", "Brand B").closest("details").querySelector("button").click();
    check("Clearing a brand restores all choices for both years",
      depthChoices("camera").includes("Camera 02") &&
      !depthOption("year", "2019").parentElement.classList.contains("depth-unmatched"));
    $("depthClear").click();
    depthOption("camera", "Camera 01").click();
    check("Model narrows the year, brand and lens menus and leaves other models selectable",
      depthChoices("year").join() === "2020" && depthChoices("brand").join() === "Brand B" &&
      !depthChoices("lens").includes("Lens 02") && depthChoices("camera").includes("Camera 02"));
    depthOption("camera", "Camera 02").click();
    check("Multi-select combines compatible equipment", depthChoices("lens").includes("Lens 02") &&
      depthChoices("lens").includes("Lens 01") && depthChoices("brand").includes("Brand A"));
    depthOption("year", "2020").click();
    depthOption("brand", "Brand B").click();
    depthOption("lens", "Lens 01").click();
    check("Clear is available with all four filters active", !$("depthClear").disabled &&
      new Set(new FormData($("depthFilters")).keys()).size === 4);
    $("depthClear").click();
    check("Clear restores all four lists including unavailable choices",
      $("depthClear").disabled && !$("depthFilters").querySelector("input:checked, input:disabled, label[hidden]") &&
      [...$("depthFilters").querySelectorAll("summary span")].every(span => span.textContent === "All"));
    change("depthX", "year");
    change("depthY", "iso");
    change("depthValue", "goodRated");
    const heatCell = () => $("depthScroll").querySelector("tbody button");
    await wait(heatCell, "whole catalogue heatmap");
    check("The first year has 24 good, 8 bad and 8 unrated photos, independently of Statistics",
      $("depthScroll").querySelector("thead th:nth-child(2)").textContent === "2019" &&
      $("depthScroll").querySelector("tfoot td").textContent === "75.0%" &&
      document.documentElement.scrollWidth <= innerWidth);
    change("depthValue", "good");
    check("Share of all photos includes unrated photos",
      $("depthScroll").querySelector("tfoot td").textContent === "60.0%");
    change("depthYExact", true);
    await wait(() => heatCell() && !ctl.indepth, "exact ISO");
    $("depthSwap").click();
    await wait(() => heatCell() && !ctl.indepth, "swapped heatmap");
    check("Swapping axes carries over exact grouping",
      $("depthXExact").checked && !$("depthYExact").checked && $("depthX").value === "iso");
    const heatHeading = index => $("depthScroll").querySelectorAll("thead button")[index];
    const firstHeatRow = () => $("depthScroll").querySelector("tbody th").textContent;
    let heatRequests = 0;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/indepth/")) heatRequests++;
      return fetchAPI(url, options);
    };
    const heatFooter = $("depthScroll").querySelector("tfoot").textContent;
    heatHeading(1).click();
    check("Sorting an ISO column puts the populated row above a missing cell",
      firstHeatRow() === "2020" && heatHeading(1).parentElement.getAttribute("aria-sort") === "descending");
    heatHeading(1).click();
    check("Ascending order still places missing cells last",
      firstHeatRow() === "2020" && heatHeading(1).parentElement.getAttribute("aria-sort") === "ascending");
    heatHeading(1).click();
    check("A third click restores year order and preserves the footer",
      firstHeatRow() === "2019" && $("depthScroll").querySelector("tfoot").textContent === heatFooter);
    heatHeading(0).click();
    check("Row labels can be reversed", firstHeatRow() === "2020");
    change("depthValue", "count");
    heatHeading(3).click();
    check("Totals sort numerically even with thousands separators",
      firstHeatRow() === "2020" && heatHeading(3).parentElement.getAttribute("aria-sort") === "descending");
    change("depthValue", "good");
    check("Changing measure updates the order without a server request", firstHeatRow() === "2019" && !heatRequests);
    heatHeading(2).click();
    check("A missing ISO value is itself a sortable column", firstHeatRow() === "2019" && !heatRequests);
    window.fetch = fetchAPI;
    heatCell().click();
    await wait(() => listItems.length && !ctl.selection && !ctl.random, "heatmap Selection");
    check("Selection below the heatmap shows the 40 photos without ISO in 2019",
      state.listTotal === 40 && listItems.every(it => it.taken.startsWith("2019")) &&
      sharedPanel.getBoundingClientRect().top >= $("depthScroll").getBoundingClientRect().bottom &&
      $("pathsCsv").href.includes("cell="));
    heatHeading(1).click();
    check("Sorting retains the selected cell and its original photos", firstHeatRow() === "2020" &&
      $("depthScroll").querySelector('tbody button[aria-pressed=true]').closest("tr").querySelector("th").textContent === "2019" &&
      state.listTotal === 40 && !ctl.selection);
    heatHeading(0).click();
    change("depthValue", "sharpness");
    check("Unmeasured cell is distinct from a coloured reading",
      heatCell().textContent === "—" && [...$("depthScroll").querySelectorAll("tbody button")]
        .some(button => button.style.backgroundColor));
    const depthCamera = depthOption("camera", "Camera 01").closest("details");
    depthCamera.querySelector("summary").click();
    const depthSearch = depthCamera.querySelector("input[type=search]");
    depthSearch.value = "camera 0";
    depthSearch.dispatchEvent(new Event("input"));
    check("Equipment search narrows choices and fits the viewport",
      depthCamera.open && depthOption("camera", "Camera 10").parentElement.hidden &&
      !depthOption("camera", "Camera 01").parentElement.hidden &&
      document.documentElement.scrollWidth <= innerWidth);
    depthOption("camera", "Camera 01").click();
    depthOption("camera", "Camera 02").click();
    depthOption("year", "2020").click();
    change("depthValue", "count");
    await wait(() => heatCell() && !ctl.indepth, "filtered heatmap");
    check("Multi-select applies both models and the year and closes the previous Selection",
      !sharedPanel.getClientRects().length && depthCamera.querySelector("summary span").textContent === "2 selected" &&
      $("depthScroll").querySelector("tbody th").textContent === "2020" &&
      $("depthScroll").querySelectorAll("tbody tr").length === 1);
    const expectedHeatCount = Number(heatCell().textContent);
    heatCell().click();
    await wait(() => listItems.length && !ctl.selection && !ctl.random, "filtered heatmap Selection");
    check("Cell count and CSV filters match filtered photos", state.listTotal === expectedHeatCount &&
      new Set(listItems.map(it => it.camera)).size === 2 &&
      listItems.every(it => ["Camera 01","Camera 02"].includes(it.camera)) &&
      new URL($("pathsCsv").href).searchParams.getAll("camera").length === 2);
    $("depthXY").click();
    await wait(() => !ctl.indepth, "filtered XY plot");
    check("XY preserves filters, closes Selection and explains missing image measurements",
      !$("depthXYControls").hidden && $("depthResults").hidden && !sharedPanel.getClientRects().length &&
      $("depthPlot").hidden && $("depthStatus").textContent.includes("Analyse images") &&
      depthOption("year", "2020").checked && depthOption("camera", "Camera 02").checked);
    $("depthClear").click();
    const plotReady = () => !$("depthPlot").hidden && !ctl.indepth;
    await wait(plotReady, "brightness and sharpness plot");
    const xyCanvas = $("depthCanvas");
    check("XY defaults to brightness and sharpness with an adjustable mean trend",
      $("depthXYX").value === "brightness" && $("depthXYY").value === "sharpness" &&
      $("depthXYX").options.length === 11 && $("depthTrend").value === "mean" &&
      $("depthStatus").textContent.startsWith("3 photos") && $("depthTrendInfo").textContent.includes("Too few") &&
      xyCanvas.width && document.documentElement.scrollWidth <= innerWidth);
    const testScale = xyScale("brightness",0,1,false);
    const testPairs = [[0,0],[.29,10],[.29,20],[.29,90],[1,1]];
    const means = xyTrend(testPairs, testScale, 100, false).bins;
    const medians = xyTrend(testPairs, testScale, 100, true).bins;
    check("Trend includes both endpoints and respects decimal boundaries, duplicates and median",
      means.map(b => b.index).join() === "0,29,99" && means[1].n === 3 && means[1].y === 40 &&
      medians[1].y === 20 && xyTrend([[.4,2],[.4,4]], testScale, 100, true).bins[0].y === 3);
    heatRequests = 0;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/indepth/")) heatRequests++;
      return fetchAPI(url, options);
    };
    change("depthMinXY", 1);
    change("depthTrend", "median");
    change("depthBins", "500");
    check("Trend settings are local and produce a visible series",
      !heatRequests && $("depthTrendInfo").textContent === "Median · 0.2% intervals");
    const xyPixels = xyCanvas.getContext("2d").getImageData(0,0,xyCanvas.width,xyCanvas.height).data;
    const dot = xyPixels.findIndex((v,i) => i%4 === 0 && v === 255 && xyPixels[i+1] === 183 && xyPixels[i+2] === 68)/4;
    const xyRect = xyCanvas.getBoundingClientRect();
    xyCanvas.dispatchEvent(new PointerEvent("pointermove", {
      clientX:xyRect.left + dot%xyCanvas.width, clientY:xyRect.top + Math.floor(dot/xyCanvas.width)}));
    check("Hover reports the actual bin and sample size", dot >= 0 && !$("depthTip").hidden &&
      $("depthTip").textContent.includes("Median") && $("depthTip").textContent.includes("photo"));
    change("depthTrend", "off");
    check("Points alone hide the trend and discard its tooltip", $("depthTip").hidden &&
      $("depthTrendInfo").hidden && $("depthBins").disabled && !heatRequests);
    const zoomFactor = axis => $("depth"+axis+"Factor").textContent;
    const xyWheel = (px,py) => {
      const box = xyCanvas.getBoundingClientRect();
      xyCanvas.dispatchEvent(new WheelEvent("wheel", {clientX:box.left+px, clientY:box.top+py, deltaY:-100}));
    };
    $("depthXIn").click();
    await wait(() => zoomFactor("X") === "X 2×", "independent horizontal zoom");
    check("X zoom keeps the Y scale and stays local", zoomFactor("Y") === "Y 1×" &&
      !$("depthFit").disabled && !heatRequests);
    xyWheel(10,xyCanvas.clientHeight/2);
    await wait(() => zoomFactor("Y") === "Y 1.25×", "wheel on Y scale");
    check("Wheel on one axis only magnifies that axis", zoomFactor("X") === "X 2×" && !heatRequests);
    $("depthFit").click();
    await wait(() => $("depthFit").disabled, "reset zoom");
    xyWheel(xyCanvas.clientWidth/2,xyCanvas.clientHeight/2);
    await wait(() => zoomFactor("X") === "X 1.25×" && zoomFactor("Y") === "Y 1.25×", "wheel inside plot");
    check("Zoom does not change trend settings or fetch photos", $("depthTrend").value === "off" &&
      $("depthBins").value === "500" && !heatRequests);
    const scaleWindow = xyScale("brightness",0,1,false,.25,2);
    const logWindow = xyScale("iso",100,10000,true,.5,2);
    check("Zoom maps the selected linear and logarithmic ranges onto the full canvas",
      scaleWindow.position(.25) === 0 && scaleWindow.position(.75) === 1 &&
      logWindow.position(1000) === 0 && logWindow.position(10000) === 1 &&
      logWindow.ticks(8).every(t => t >= 1000 && t <= 10000));
    window.fetch = fetchAPI;
    change("depthXYZ","focal");
    await wait(plotReady, "Z colour");
    check("Z keeps zoom and shows a colour scale in the original units",
      !$("depthZLegend").hidden && $("depthXYZ").options.length === 15 &&
      $("depthZLow").textContent === "28.99 mm" && $("depthZHigh").textContent === "35.9 mm" &&
      zoomFactor("X") === "X 1.25×" && document.documentElement.scrollWidth <= innerWidth);
    $("depthFit").click();
    await wait(() => $("depthFit").disabled, "full XY range with Z");
    const xyzBox = xyCanvas.getBoundingClientRect();
    xyCanvas.dispatchEvent(new PointerEvent("pointermove", {
      clientX:xyzBox.left + 48 + .4231*(xyzBox.width-72), clientY:xyzBox.top+40}));
    check("Coincident photos report their mean Z", !$("depthTip").hidden &&
      $("depthTip").textContent.includes("28.995 mm (mean of 2)"));
    change("depthTrend","median");
    xyCanvas.dispatchEvent(new PointerEvent("pointermove", {
      clientX:xyzBox.left + 48 + .4231*(xyzBox.width-72), clientY:xyzBox.top+40}));
    check("The trend keeps its full sample and does not obscure point colour details",
      $("depthTip").textContent.includes("3 photos") && $("depthTip").textContent.includes("28.995 mm"));
    change("depthXYZ","exposure");
    await wait(plotReady, "unmeasured colour");
    check("Missing Z values keep all plotted photos", $("depthZMissing").textContent === "3 missing Z" &&
      $("depthZRamp").hidden && $("depthZRange").hidden && $("depthStatus").textContent.startsWith("3 photos"));
    // Synthetic events do not register a physical pointer for setPointerCapture.
    const xyDrag = (from, to, {shiftKey=false, cancel=false}={}) => {
      const box = xyCanvas.getBoundingClientRect();
      const event = (type, [u,v]) => xyCanvas.dispatchEvent(new PointerEvent(type, {
        pointerId:71, pointerType:"mouse", button:0, isPrimary:true, shiftKey,
        clientX:box.left+48+u*(box.width-72), clientY:box.top+40+v*(box.height-94)}));
      xyCanvas.setPointerCapture = () => {};
      try {
        event("pointerdown",from);
        event("pointermove",to);
        if (cancel) document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape"}));
        event("pointerup",to);
      } finally { delete xyCanvas.setPointerCapture; }
    };
    const areaReady = () => !$("depthChosen").hidden && !ctl.selection && !ctl.random;
    xyDrag([.6,.4],[.3,-.03]);
    await wait(areaReady, "reverse XY drag");
    const areaURL = new URL($("pathsCsv").href);
    check("Rectangle opens Selection with overlapping points on the edge and missing Z",
      !$("depthArea").hidden && state.listTotal === 2 && listItems.every(p => [25,26].includes(p.id)) &&
      areaURL.searchParams.has("xy_rect") && !areaURL.searchParams.has("cell") &&
      sharedPanel.getClientRects().length && $("depthCellName").textContent.includes("Brightness"));
    const areaCSV = await fetchAPI(areaURL).then(r => r.text());
    check("Path export covers exactly the two selected photos",
      areaCSV.trim().split(/\r?\n/).length === 3 && listItems.every(p => areaCSV.includes(p.path)));
    let colourRequests = 0;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/indepth/xy?")){
        colourRequests++;
        if (new URL(url,location.href).searchParams.get("z") === "iso"){
          return Promise.resolve(Response.json({points:[[.4231,55,100],[.4231,55,800],[.4231,23,32000]], skipped:0}));
        }
      }
      return fetchAPI(url, options);
    };
    change("depthXYZ","iso");
    await wait(plotReady, "ISO colour outlier");
    check("Z defaults to the full range including the outlier",
      !$("depthZRange").hidden && $("depthZMin").placeholder === "100" && $("depthZHigh").textContent === "32000");
    change("depthTrend","off");
    const colourSample = y => [...xyCanvas.getContext("2d").getImageData(
      Math.round(48+.4231*(xyCanvas.width-72)),y,1,1).data];
    const originalColour = colourSample(40);
    change("depthZMax","3200");
    check("A manual Z maximum spreads the other colours without filtering photos",
      $("depthZLow").textContent === "100" && $("depthZHigh").textContent === "3200" &&
      colourSample(40).join() !== originalColour.join() && $("depthStatus").textContent.startsWith("3 photos") &&
      !$("depthArea").hidden && $("pathsCsv").href === areaURL.href);
    const isoBox = xyCanvas.getBoundingClientRect();
    xyCanvas.dispatchEvent(new PointerEvent("pointermove", {
      clientX:isoBox.left+48+.4231*(isoBox.width-72), clientY:isoBox.bottom-54}));
    check("Clipped points retain their original ISO in the tooltip",
      $("depthTip").textContent.includes("ISO 32000") && colourSample(xyCanvas.height-54)[0] > 240);
    change("depthZMin","500");
    change("depthXYZLog",true);
    check("Manual limits also work on logarithmic colour scales",
      $("depthZName").textContent.includes("(log)") && $("depthZLow").textContent === "500" &&
      $("depthZHigh").textContent === "3200");
    change("depthZMin","0");
    check("Invalid logarithmic limits keep the last valid colours",
      !$("depthZError").hidden && $("depthZLow").textContent === "500");
    change("depthZMin","3500");
    check("Reversed limits show a warning", !$("depthZError").hidden && $("depthZHigh").textContent === "3200");
    $("depthZAuto").click();
    check("Auto restores both limits locally without reloading the plot",
      $("depthZError").hidden && !$("depthZMin").value && !$("depthZMax").value &&
      $("depthZLow").textContent === "100" && $("depthZHigh").textContent === "32000" && colourRequests === 1);
    change("depthZMax","1600");
    window.fetch = fetchAPI;
    change("depthXYZ","brightness");
    await wait(plotReady, "brightness colour range");
    check("Changing Z clears the old limits and displays percentages",
      !$("depthZMax").value && $("depthZUnit").textContent === "%" && $("depthZLow").textContent === "42.31%");
    change("depthZMax","80");
    check("Brightness limits use percent units", $("depthZHigh").textContent === "80%" &&
      document.documentElement.scrollWidth <= innerWidth);
    change("depthXYZ","time_of_day");
    await wait(plotReady, "time of day colours");
    check("Time of day uses the camera clock and second precision", $("depthZMin").type === "time" &&
      $("depthZLow").textContent === "00:59:22" && $("depthZHigh").textContent === "12:00:00");
    change("depthZMin","01:00");
    change("depthZMax","06:30:45");
    check("Time limits work independently of the dates", $("depthZLow").textContent === "01:00:00" &&
      $("depthZHigh").textContent === "06:30:45" && !$("depthArea").hidden);
    change("depthXYZ","taken");
    await wait(plotReady, "chronological colours");
    check("Capture date and time keeps the recorded wall clock and resets Z limits",
      $("depthZMin").type === "datetime-local" && !$("depthZMin").value &&
      $("depthZLow").textContent === "2020-01-03 00:59:22");
    change("depthZMax","2020-01-03T08:30:15");
    check("Chronological limits do not change Selection", $("depthZHigh").textContent === "2020-01-03 08:30:15" &&
      $("pathsCsv").href === areaURL.href && document.documentElement.scrollWidth <= innerWidth);
    change("depthXYZ","color");
    await wait(plotReady, "dominant colour");
    check("Dominant colour uses the original opaque RGB without a numeric scale",
      $("depthZRange").hidden && $("depthZRamp").hidden && $("depthXYZLog").parentElement.hidden &&
      colourSample(xyCanvas.height-54).join() === "131,97,71,255" && $("pathsCsv").href === areaURL.href);
    const swatchBox = xyCanvas.getBoundingClientRect();
    xyCanvas.dispatchEvent(new PointerEvent("pointermove", {
      clientX:swatchBox.left+48+.4231*(swatchBox.width-72), clientY:swatchBox.top+40}));
    check("Overlapping points show one real swatch and its matching tooltip",
      $("depthTip").textContent.includes("2 photos at this pixel") &&
      [["131,97,71,255","#836147"], ["104,118,91,255","#68765b"]].some(([rgba,hex]) =>
        colourSample(40).join() === rgba && $("depthTip").textContent.includes(hex)));
    change("depthXYZ","");
    await wait(plotReady, "colour off");
    check("Turning off Z restores density display and preserves Selection",
      $("depthZLegend").hidden && !$("depthPhotoKey").hidden && !$("depthArea").hidden &&
      $("pathsCsv").href === areaURL.href);
    $("depthXIn").click();
    await wait(() => zoomFactor("X") === "X 2×", "zoom with Selection");
    xyDrag([.15,.5],[.55,.9], {shiftKey:true, cancel:true});
    check("Cancelling a replacement keeps the original rectangle",
      !$("depthArea").hidden && $("pathsCsv").href === areaURL.href);
    $("depthSelectArea").click();
    xyDrag([.25,.7],[.55,1.02]);
    await wait(areaReady, "zoomed XY Selection");
    check("Select area uses zoomed coordinates", state.listTotal === 1 && listItems[0].id === 27 &&
      $("depthSelectArea").getAttribute("aria-pressed") === "false");
    $("depthClose").click();
    check("Closing Selection removes the outline but keeps zoom",
      $("depthArea").hidden && !sharedPanel.getClientRects().length && zoomFactor("X") === "X 2×");
    xyDrag([.25,-.01],[.55,.3], {shiftKey:true});
    await wait(areaReady, "Shift-drag Selection");
    check("Shift-drag selects without moving the zoomed plot", state.listTotal === 2);
    change("depthXYX", "iso");
    await wait(plotReady, "constant ISO");
    check("Changing XY axes clears Selection", $("depthArea").hidden && $("depthChosen").hidden);
    change("depthXYXLog", true);
    xyDrag([.35,.8],[.65,1.02]);
    await wait(areaReady, "log XY Selection");
    const logRect = JSON.parse(new URL($("pathsCsv").href).searchParams.get("xy_rect"));
    check("Logarithmic Selection uses original ISO values",
      state.listTotal === 1 && listItems[0].id === 27 && logRect[0] < 400 && logRect[1] > 400);
    change("depthTrend", "mean");
    $("depthXYSwap").click();
    await wait(plotReady, "swapped XY axes");
    check("Swapping keeps log scale with ISO", $("depthXYY").value === "iso" &&
      $("depthXYYLog").checked && $("depthXYX").value === "sharpness");
    depthOption("year", "2020").click();
    $("depthHeatmap").click();
    await wait(() => heatCell() && !ctl.indepth, "return to filtered heatmap");
    check("Switching modes during an XY request restores heatmap axes and shared filters",
      $("depthPlot").hidden && $("depthXYControls").hidden && $("depthX").value === "iso" &&
      $("depthY").value === "year" && depthOption("year", "2020").checked);
    $("depthClear").click();
    await wait(() => heatCell() && !ctl.indepth, "clear heatmap filters");
    check("Clear preserves axes, grouping and metric", $("depthClear").disabled && $("depthClear").getClientRects().length &&
      $("depthXExact").checked && $("depthValue").value === "count" && heatCell().textContent === "40");
    change("depthY", "lens");
    await wait(() => heatCell() && !ctl.indepth, "paged heatmap");
    const lensPageNext = () => $("depthPages").querySelector('[aria-label="Next Y values"]');
    const firstLens = firstHeatRow();
    lensPageNext().click();
    const lastLens = $("depthScroll").querySelector("tbody tr:last-child th").textContent;
    heatHeading(1).click();
    check("Sorting ranks every row across Y pages and returns to the first page",
      firstHeatRow() === lastLens && !lensPageNext().disabled && firstLens !== lastLens);
    heatHeading(1).click();
    heatHeading(1).click();
    check("Clearing the column sort restores the original first page", firstHeatRow() === firstLens);
    depthOption("lens", "Lens 00").click();
    $("depthReset").click();
    check("Reset clears filters, heatmap and Selection", !$("depthFilters").querySelector(":checked") &&
      $("depthResults").hidden && !sharedPanel.getClientRects().length);
    $("depthXY").click();
    await wait(plotReady, "XY reset");
    check("Reset restores XY defaults", $("depthXYX").value === "brightness" &&
      $("depthXYY").value === "sharpness" && $("depthMinXY").value === "10");
    change("depthXYZ","focal");
    await wait(plotReady, "XY with focal length");
    const cloud = $("depth3DCanvas");
    const cloudReady = () => !$("depth3DPlot").hidden && cloud.width && !ctl.indepth;
    $("depth3D").click();
    await wait(cloudReady, "3D plot");
    check("3D inherits XYZ and keeps time axes separate from dominant colour",
      $("depthPlot").hidden && $("depth3DX").value === "brightness" &&
      $("depth3DY").value === "sharpness" && $("depth3DZ").value === "focal" &&
      $("depth3DZ").options.length === 13 && $("depth3DZ").querySelector('[value="brightness"]').disabled &&
      $("depthStatus").textContent.startsWith("3 photos") && document.documentElement.scrollWidth <= innerWidth);
    heatRequests = 0;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/indepth/")) heatRequests++;
      return fetchAPI(url, options);
    };
    const originalCloud = cloud.toDataURL();
    const cloudBox = cloud.getBoundingClientRect();
    const cloudPointer = (type,x,y) => cloud.dispatchEvent(new PointerEvent(type,{
      pointerId:72, pointerType:"mouse", button:0, clientX:cloudBox.left+x, clientY:cloudBox.top+y}));
    cloud.setPointerCapture = () => {};
    try {
      cloudPointer("pointerdown",60,80);
      cloudPointer("pointermove",120,110);
      cloudPointer("pointerup",120,110);
    } finally { delete cloud.setPointerCapture; }
    await new Promise(requestAnimationFrame);
    check("Dragging rotates the 3D projection", cloud.toDataURL() !== originalCloud);
    $("depth3DIn").click();
    $("depth3DXZ").click();
    await wait(() => $("depth3DFactor").textContent === "125%", "3D zoom");
    check("3D preset preserves zoom", $("depth3DXZ").getAttribute("aria-pressed") === "true");
    $("depth3DReset").click();
    await new Promise(requestAnimationFrame);
    check("Reset view restores the original 3D projection", cloud.toDataURL() === originalCloud);
    change("depth3DColour","color");
    await new Promise(requestAnimationFrame);
    const cloudPixels = cloud.getContext("2d").getImageData(0,0,cloud.width,cloud.height).data;
    const cloudDot = cloudPixels.findIndex((v,i) =>
      i%4 === 0 && v === 131 && cloudPixels[i+1] === 97 && cloudPixels[i+2] === 71)/4;
    cloudPointer("pointermove",cloudDot%cloud.width,Math.floor(cloudDot/cloud.width));
    check("3D view and colour changes are local and hover shows XYZ and the actual swatch",
      !heatRequests && cloudDot >= 0 && !$("depthTip").hidden && $("depth3DRamp").hidden &&
      ["42.31%", "Sharpness", "mm", "#836147"].every(s => $("depthTip").textContent.includes(s)));
    window.fetch = fetchAPI;
    change("depth3DZ","exposure");
    await wait(() => !ctl.indepth, "missing 3D data");
    check("3D requires all three values", $("depth3DPlot").hidden && $("depth3DTools").hidden &&
      $("depthStatus").textContent.includes("No complete XYZ"));
    change("depth3DZ","taken");
    await wait(cloudReady, "3D capture time");
    depthOption("year", "2020").click();
    await wait(() => !ctl.indepth, "filtered 3D plot");
    check("Filtering 3D keeps axes and colours", depthOption("year","2020").checked &&
      $("depth3DZ").value === "taken" && $("depth3DColour").value === "color");
    $("depthReset").click();
    await wait(cloudReady, "reset 3D plot");
    check("Reset restores the 3D defaults", $("depth3DZ").value === "iso" &&
      $("depth3DColour").value === "z" && $("depthClear").disabled);
    $("depthHeatmap").click();
    $("pageTasks").click();
    await wait(() => $("ratingChoices").childElementCount && !$("downloadPaths").matches('[aria-disabled="true"]') &&
      !ctl.selection && listItems.length, "Tasks Selection");
    const filtersBox = $("tasks").querySelector(".tasks-toolbar").getBoundingClientRect();
    const taskBox = $("tasks").querySelector(".task-actions").getBoundingClientRect();
    const tasksSelection = sharedPanel.getBoundingClientRect();
    check("Tasks uses the Statistics Selection with filters above the task actions",
      sharedPanel === document.querySelector(".right") && $("statisticsPanel").hidden && !$("tasks").hidden &&
      Math.abs(taskBox.top - filtersBox.bottom) < 1 &&
      (innerWidth > 1000 ? Math.abs(filtersBox.height - taskBox.height) < 1 &&
        taskBox.right <= tasksSelection.left && filtersBox.top === tasksSelection.top : tasksSelection.top >= taskBox.bottom) &&
      $("sortDir").textContent === "↓" && !new URLSearchParams(listPhotoQuery).has("camera"));
    const taskFilterLabels = ["ratingFilter", "tagsFilter", "timeType", "extraType", "centreFilter", "edgeFilter",
      "focusFilter", "colorFilter", "colorCenterFilter", "contrastFilter"]
      .map(id => ($(id).querySelector("summary") || $(id)).getBoundingClientRect());
    const selectedFilter = id => $(id).querySelector(".filter-selected");
    check("Tasks filter rows stack vertically and hide empty selections",
      taskFilterLabels.every((box, i) => i === 0 || box.top >= taskFilterLabels[i - 1].bottom) &&
      [...$("taskFilters").querySelectorAll(".filter-selected")].every(value => value.hidden));
    const taskRatings = [...$("ratingChoices").querySelectorAll('input[value="great"],input[value="5"]')];
    taskRatings.forEach(input => input.click());
    check("Tasks shows the names of multiple selected ratings",
      taskRatings.length === 2 && !selectedFilter("ratingFilter").hidden &&
      selectedFilter("ratingFilter").textContent === taskRatings.map(input => input.parentElement.textContent).join(", "));
    taskRatings.forEach(input => input.click());
    $("tagsFilter").open = true;
    $("taskUntagged").click();
    await wait(() => !ctl.selection && listItems.length && listItems.every(it => !it.tags), "untagged photos");
    check("Tasks filters photos without tags", selectedFilter("tagsFilter").textContent === "No tags" &&
      new URL($("downloadPaths").href).searchParams.get("tag") === NONE);
    $("resetFilters").click();
    check("Time and Extra filters have separate choices", !$("taskUntagged").checked &&
      [...$("timeType").options].map(option => option.value).join() === ",year,month,hour" &&
      !$("extraType").querySelector('[value="year"]') &&
      ["iso", "exposure", "focal", "focal35"].every(key => $("extraType").querySelector('[value="' + key + '"]')));
    const chooseTaskOption = async (group, field, label) => {
      change(group + "Type", field);
      $(group + "Filter").open = true;
      const option = () => [...$(group + "Choices").children].find(item => item.textContent.startsWith(label));
      await wait(option, "Tasks option " + field);
      option().click();
    };
    $("colorChoices").querySelector('input[value="red"]').click();
    $("colorCenterChoices").querySelector('input[value="blue"]').click();
    $("focusChoices").querySelector('input[value="centre sharper"]').click();
    await chooseTaskOption("time", "month", "January");
    await chooseTaskOption("extra", "iso", "ISO 250");
    await wait(() => !ctl.selection && listItems.length === 1 && listItems[0].id === 2003, "combined Tasks filters");
    const combined = new URL($("downloadPaths").href).searchParams;
    check("Both colour filters, Focus, time and ISO are used together in Tasks",
      combined.get("color") === "red" && combined.get("color_center") === "blue" &&
      combined.get("focus") === "centre sharper" && combined.get("time_value") === "1" &&
      combined.get("extra_value") === "250-500" && selectedFilter("timeFilter").textContent === "January");
    await chooseTaskOption("extra", "exposure", "1/125");
    check("Changing the Extra filter preserves the time selection",
      tasksPage.params().get("time_type") === "month" && tasksPage.params().get("extra_value") === "0.008-0.0167");
    $("resetFilters").click();
    check("Reset clears both option filters and colour and focus selections", !tasksPage.params().size &&
      $("timeFilter").hidden && $("extraFilter").hidden && !$("taskFilters").querySelector("input:checked"));
    const [taskCentreMin, taskCentreMax] = $("centreFilter").querySelectorAll('input[type="range"]');
    const [taskEdgeMin, taskEdgeMax] = $("edgeFilter").querySelectorAll('input[type="range"]');
    check("Both Tasks sharpness scales run from 0 to 100",
      [taskCentreMin, taskCentreMax, taskEdgeMin, taskEdgeMax].every(input => input.min === "0" && input.max === "100") &&
      taskCentreMax.value === "100" && taskEdgeMax.value === "100");
    setRangeInput(taskCentreMin, 42);
    setRangeInput(taskCentreMax, 44);
    setRangeInput(taskEdgeMin, 17);
    setRangeInput(taskEdgeMax, 18);
    await wait(() => !ctl.selection && listItems.length === 1 && listItems[0].id === 2003,
      "numeric Tasks sharpness filters");
    const sharpnessQuery = new URL($("downloadPaths").href).searchParams;
    check("Tasks filters by numeric bounds and shows their sharpness labels",
      selectedFilter("centreFilter").textContent === "42 · sharp – 44 · sharp" &&
      selectedFilter("edgeFilter").textContent === "17 · soft – 18 · soft" &&
      taskCentreMin.getAttribute("aria-valuetext") === "42 · sharp" &&
      ["sharp_center_min", "sharp_center_max", "sharp_edge_min", "sharp_edge_max"]
        .map(key => sharpnessQuery.get(key)).join(",") === "42,44,17,18");
    $("resetFilters").click();
    check("Reset restores the full Tasks sharpness scales",
      [taskCentreMin, taskEdgeMin].every(input => input.value === "0") &&
      [taskCentreMax, taskEdgeMax].every(input => input.value === "100") &&
      selectedFilter("centreFilter").hidden && selectedFilter("edgeFilter").hidden &&
      !tasksPage.params().size);
    $("tagsFilter").open = true;
    const baseTag = () => $("tagChoices").querySelector('input[value="base"]');
    await wait(baseTag, "Tasks tag options");
    baseTag().click();
    await wait(() => !ctl.selection && listItems.length === 40 && stripItems.length &&
      stripItems.every(photo => tagsOf(photo).includes("base")), "filtered Tasks Selection");
    const tagSelection = selectedFilter("tagsFilter"), tagLabel = $("tagsFilter").querySelector("summary > span");
    check("Tasks shows the selected tag beside its label or below it on narrow screens",
      !tagSelection.hidden && tagSelection.textContent === "base" &&
      (innerWidth <= 460 ? tagSelection.offsetTop > tagLabel.offsetTop :
        tagSelection.getBoundingClientRect().left > tagLabel.getBoundingClientRect().left));
    check("Task filters update the file rows and both path exports",
      listItems.every(photo => tagsOf(photo).includes("base")) &&
      [$("pathsCsv"), $("downloadPaths")].every(link => {
        const url = new URL(link.href);
        return url.pathname === "/api/tasks/export/paths" && url.searchParams.get("tag") === "base";
      }));
    change("extraType", "camera");
    $("extraFilter").open = true;
    const taskCamera = () => [...$("extraChoices").querySelectorAll("button")]
      .find(choice => choice.textContent.startsWith("Camera 00"));
    await wait(taskCamera, "Tasks camera options");
    taskCamera().click();
    check("Tasks shows the selected extra filter value",
      !selectedFilter("extraFilter").hidden && selectedFilter("extraFilter").textContent === "Camera 00");
    change("extraType", "");
    await wait(() => !ctl.selection && listItems.length === 40, "cleared Tasks extra filter");
    $("viewFolders").click();
    await wait(() => !ctl.selection && $("list").querySelector(".frow"), "Tasks folders");
    $("list").querySelector(".frow").click();
    await wait(() => !ctl.selection && !$("downloadPaths").matches('[aria-disabled="true"]') &&
      $("list").querySelector(".frow.on"), "Task folder filter");
    $("includeRaw").click();
    const downloadQuery = new URL($("downloadPaths").href).searchParams;
    check("Task export includes the folder selection and optional paired RAW files",
      downloadQuery.get("tag") === "base" && downloadQuery.get("folder") === "bulk" &&
      downloadQuery.get("include_raw") === "1");
    $("viewPhotos").click();
    await wait(() => !ctl.selection && $("list").querySelector(".timeline-photo"), "Tasks photos");
    $("list").querySelector(".timeline-photo").click();
    check("Tasks opens the shared photo card from the filtered gallery",
      state.shown?.folder === "bulk" && $("detail").querySelector(".notebox textarea") &&
      $("detail").querySelector(".path").textContent === state.shown.path);
    closeDetail();
    const chooseTaskTag = async tag => {
      $("taskTagMenu").open = true;
      const option = () => [...$("taskTagChoices").children].find(item => item.textContent === tag);
      await wait(option, "existing task tag " + tag);
      option().click();
      await wait(() => !$("runTagTask").disabled, "tag task preview");
    };
    change("taskType", "add");
    check("Tag tasks hide export controls and require a tag", $("downloadPaths").hidden &&
      $("includeRaw").parentElement.hidden && $("runTagTask").disabled);
    await chooseTaskTag("kids");
    check("Tag task counts the whole filtered folder", $("taskTagPreview").textContent.includes("40 of 40"));
    $("runTagTask").click();
    await wait(() => !$("undoTagTask").hidden && !ctl.selection && listItems.length === 40 &&
      listItems.every(it => it.tags === "base,kids"), "added task tags");
    check("Add tags reports actual changes", $("taskTagMessage").textContent.includes("40 photos"));
    $("undoTagTask").click();
    await wait(() => $("undoTagTask").hidden && !ctl.selection && listItems.length === 40 &&
      listItems.every(it => it.tags === "base"), "undone task tags");
    const typeTaskTag = value => {
      $("taskTagSearch").value = value;
      $("taskTagSearch").dispatchEvent(new Event("input", {bubbles:true}));
    };
    $("taskTagMenu").open = true;
    typeTaskTag("two words");
    check("Add tags validates new names", $("useTaskTag").disabled && $("taskTagRule").textContent);
    typeTaskTag("ЛЕТО_МОРЕ-2026");
    $("taskTagSearch").dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
    await wait(() => !$("runTagTask").disabled, "new task tag preview");
    check("Entering a new tag previews it before saving", selectedFilter("taskTagMenu").textContent === "лето_море-2026" &&
      listItems.every(it => it.tags === "base"));
    $("taskTagMenu").open = true;
    typeTaskTag("Лето_Море-2026");
    check("Editing the tag disables the previous preview", $("runTagTask").disabled && !$("useTaskTag").disabled);
    $("useTaskTag").click();
    await wait(() => !$("runTagTask").disabled, "new task tag chosen with button");
    $("runTagTask").click();
    await wait(() => !$("undoTagTask").hidden && !ctl.selection && listItems.length === 40 &&
      listItems.every(it => it.tags === "base,лето_море-2026"), "created new task tag");
    change("taskType", "remove");
    check("Remove tags only accepts existing tags", $("useTaskTag").hidden);
    await chooseTaskTag("лето_море-2026");
    $("undoTagTask").click();
    await wait(() => $("undoTagTask").hidden && !ctl.selection && listItems.length === 40 &&
      listItems.every(it => it.tags === "base"), "undone new task tag");
    await chooseTaskTag("base");
    $("runTagTask").click();
    await wait(() => !$("undoTagTask").hidden && !ctl.selection && !listItems.length, "removed filter tag");
    check("Undo stays available when the selection empties", $("taskTagMessage").textContent.includes("Removed") &&
      $("taskTagMessage").textContent.includes("40 photos") && !$("undoTagTask").disabled);
    $("undoTagTask").click();
    await wait(() => $("undoTagTask").hidden && !ctl.selection && listItems.length === 40 &&
      listItems.every(it => it.tags === "base"), "restored filter tag");
    change("taskType", "export");
    check("Export returns with its RAW preference", !$("downloadPaths").hidden && $("includeRaw").checked &&
      $("taskTagControls").hidden && $("taskTagMessage").textContent.includes("Undone"));
    $("resetFilters").click();
    check("Reset hides every selected value in Tasks",
      [...$("taskFilters").querySelectorAll(".filter-selected")].every(value => value.hidden) &&
      $("taskFolderFilter").hidden && !tasksPage.params().size);
    $("pageStats").click();
    await wait(() => !ctl.selection && listItems.length && !ctl.random, "Statistics Selection restored");
    check("Statistics restores its own filters and Selection controls after Tasks",
      $("tasks").hidden && !$("statisticsPanel").hidden && $("sortDir").textContent === "↑" &&
      !new URLSearchParams(listPhotoQuery).has("tag") &&
      new URLSearchParams(listPhotoQuery).get("camera") === shared.camera);
    state.filters = {}; await load();
    await wait(() => !ctl.selection && !ctl.random, "unfiltered Statistics restored");
    $("pageTimeline").click();
    await settled();
    const sharedDay = photoTimeline.days.find(day => day.day === shared.taken.slice(0, 10));
    const sharedPath = shared.path;
    await openTimelinePhoto(sharedDay, shared.id);
    check("Timeline details use the Statistics record and keep path and annotations",
      state.shown === shared && shared.path === sharedPath && shared.comment === "Shared comment" && shared.tags === "sharedqa");
    await saveTags(shared, oldTags);
    await saveComment(shared, oldComment || "");
    await settled(); closeDetail();

    const selection = await fetch("/api/photos?limit=30").then(r => r.json());
    check("Selection returns JPGs with RAW companions and no paired RAW rows",
      selection.items.some(it => it.has_raw) && selection.items.every(it => it.ext === "jpg"));
    renderStrip(selection.items); renderList(selection, false);
    check("Selection strip and list show RAW badges only for paired JPGs",
      [...$("strip").querySelectorAll(".raw-badge")].every((badge, i) => badge.hidden === !selection.items[i].has_raw) &&
      [...$("list").querySelectorAll(".raw-badge")].every((badge, i) => badge.hidden === !selection.items[i].has_raw));
    const pairedSelection = selection.items.find(it => it.has_raw);
    openDetail(pairedSelection, selection.items);
    check("Photo card shows a RAW badge", !$("detail").querySelector("h3 .raw-badge").hidden);
    const rawPaths = () => [...$("detail").querySelectorAll(".raw-path")].map(node => node.textContent);
    check("Selection card shows companion paths and a reveal button per RAW",
      pairedSelection.raw_files.length > 0 &&
      JSON.stringify(rawPaths()) === JSON.stringify(pairedSelection.raw_files.map(file => file.path)) &&
      $("detail").querySelectorAll(".raw-reveal").length === pairedSelection.raw_files.length &&
      $("detail").querySelector(".raw-reveal").textContent === "Show RAW in Explorer");
    const rawFetch = window.fetch.bind(window);
    let rawRequest;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/reveal-raw/")){
        rawRequest = {url:String(url), method:options?.method};
        return Promise.resolve(new Response(JSON.stringify({ok:true}), {headers:{"Content-Type":"application/json"}}));
      }
      return rawFetch(url, options);
    };
    $("detail").querySelector(".raw-reveal").click();
    await wait(() => rawRequest, "RAW reveal request"); window.fetch = rawFetch;
    check("Show RAW in Explorer sends the JPEG and RAW IDs",
      rawRequest.url === "/api/reveal-raw/" + pairedSelection.id + "/" + pairedSelection.raw_files[0].id &&
      rawRequest.method === "POST");
    const filesAllowed = state.files;
    state.files = false; openDetail(pairedSelection, selection.items);
    check("Network mode keeps RAW paths and hides file actions", rawPaths().length > 0 &&
      !$("detail").querySelector(".raw-reveal"));
    state.files = filesAllowed;
    const unpairedSelection = selection.items.find(it => !it.has_raw);
    openDetail(unpairedSelection, selection.items);
    check("Cards without RAW omit both the path block and reveal button", !$("detail").querySelector(".raw-files"));
    openDetail({...pairedSelection, id:-1, raw_files:[{...pairedSelection.raw_files[0],
      path:"C:/Archive/Съёмка & <b>literal</b>/" + "long-path-".repeat(20) + ".nef"}]}, selection.items);
    const rawPath = $("detail").querySelector(".raw-path");
    check("RAW paths render as plain text and wrap inside the card", rawPath.textContent.includes("<b>literal</b>") &&
      !rawPath.querySelector("b") && rawPath.scrollWidth <= rawPath.clientWidth + 1);
    closeDetail();
    const pairedRow = [...$("list").querySelectorAll(".lrow")][selection.items.indexOf(pairedSelection)];
    pairedRow.click();
    check("Expanded Selection information also shows RAW paths and actions", pairedRow.nextElementSibling.querySelectorAll(".raw-path").length ===
      pairedSelection.raw_files.length && pairedRow.nextElementSibling.querySelector(".raw-reveal"));
    const expandedPreview = pairedRow.nextElementSibling.querySelector(".pic");
    const wasQueued = thumbQueue.has(expandedPreview);
    pairedRow.click();
    check("Collapsing an expanded Statistics row releases its pending preview",
      wasQueued && !expandedPreview.isConnected && !thumbQueue.has(expandedPreview));
    pairedRow.click();
    const beforeFolders = pairedRow.nextElementSibling.querySelector(".pic");
    renderFolders({items:[]});
    check("Replacing the photo list with folders releases its pending preview",
      !beforeFolders.isConnected && !thumbQueue.has(beforeFolders));
    const beforeDuplicateFilters = state.filters;
    state.filters = {...state.filters, folder:["folder-with-source"]};
    renderList({items:[{...pairedSelection, dup_n:2}], total:1}, false);
    $("list").querySelector(".lrow").click();
    const duplicateControl = $("list").querySelector(".duplicate-group");
    const duplicateFetch = window.fetch;
    let duplicateQuery, duplicateRouteReady = false;
    window.fetch = (url, options) => {
      const request = new URL(url, location.origin);
      if (request.pathname === "/api/photos/" + pairedSelection.id + "/duplicates"){
        duplicateQuery = request.searchParams;
        if (!duplicateRouteReady) return Promise.resolve(Response.json({error:"Not found"}, {status:404}));
        return Promise.resolve(Response.json({total:2, items:[pairedSelection, unpairedSelection]}));
      }
      return duplicateFetch.call(window, url, options);
    };
    try {
      duplicateControl.querySelector(".duplicate-group-toggle").click();
      await wait(() => duplicateControl.querySelector('[role="status"]').textContent.includes("Restart the PhotoArchiveMax server"),
        "duplicate group explains how to recover from an older server");
      check("A missing duplicate route asks to restart the server", !duplicateControl.querySelector(".duplicate-group-toggle").disabled);
      duplicateRouteReady = true;
      duplicateControl.querySelector(".duplicate-group-toggle").click();
      await wait(() => duplicateControl.querySelectorAll(".duplicate-paths button").length === 2, "duplicate paths");
      const links = [...duplicateControl.querySelectorAll(".duplicate-paths button")];
      check("An expanded row can show a duplicate group across folders",
        !duplicateQuery.has("folder") &&
        links[0].textContent === pairedSelection.path + " (this file)" &&
        links[1].textContent === unpairedSelection.path && state.filters.folder[0] === "folder-with-source");
      links[1].click();
      check("A file in the duplicate group opens in the photo card",
        state.shown.id === unpairedSelection.id && state.deck.length === 2);
      closeDetail();
    } finally {
      window.fetch = duplicateFetch;
      state.filters = beforeDuplicateFilters;
    }
    renderList(selection, false);

    change("timelineUnrated", false); await settled();
    check("Rated-only also expands automatically without a limit", photoTimeline.days.every(day => day.expanded));
    change("timelineLimit", true); await settled();
    const large = photoTimeline.days.find(day => day.total > 15);
    check("Rated-only starts with fifteen highlights", large && !large.expanded && large.items.length === 15 &&
      large.items.every(it => it.mark || it.rating));
    const rawHighlights = await fetch(timelineURL({day:large.day})).then(r => r.json());
    check("Client sorts highlights from unordered server records", inCaptureOrder(large.items) &&
      !inCaptureOrder(rawHighlights.days[0].items) &&
      JSON.stringify(ids(large.items).sort((a,b) => a-b)) ===
      JSON.stringify(ids(rawHighlights.days[0].items).sort((a,b) => a-b)));
    let row = await revealDay(large);
    const previewPhoto = large.items[0];
    const previewButton = [...row.photoNodes.values()].find(button => button.dataset.pid === String(previewPhoto.id));
    const previewInfo = previewButton.dataset.photoTooltip;
    check("Highlight tooltip has shooting metadata and only present annotation rows",
      previewInfo.split("\n").length === 4 + Number(!!previewPhoto.has_raw) + Number(!!previewPhoto.lens) + Number(tagsOf(previewPhoto).length > 0) + Number(!!previewPhoto.comment) &&
      previewInfo.split("\n").includes("Taken: " + previewPhoto.taken) &&
      previewInfo.includes("Camera model: ") && previewInfo.includes("\nLens: ") === !!previewPhoto.lens &&
      previewInfo.includes("Focal length: ") && previewInfo.includes(" · Aperture: ") &&
      previewInfo.includes(" · ISO: ") && previewInfo.includes(" · Shutter speed: ") &&
      previewInfo.includes("\nTags: ") === (tagsOf(previewPhoto).length > 0) &&
      previewInfo.includes("\nComment: ") === !!previewPhoto.comment);
    check("Timeline badges and tooltips report RAW companions", [...row.photoNodes.values()].every(button => {
      const photo = large.items.find(it => String(it.id) === button.dataset.pid);
      return button.querySelector(".raw-badge").hidden === !photo.has_raw &&
        button.dataset.photoTooltip.includes("RAW file available") === !!photo.has_raw;
    }));
    check("Rated-only offers Show all", !row.querySelector(".timeline-toggle-all").hidden);
    row.querySelector(".timeline-toggle-all").click(); await settled();
    if (large.allItems.length <= 15){
      scrollBy(0, (photoTimeline.tile + 6) * 16); schedulePhotoTimeline();
      await wait(() => large.allItems.length > 15 && !large.allLoading, "expanded next page");
    }
    check("Show all retains rating filters", large.expanded && large.allItems.length > 15 &&
      large.allItems.every(it => ["great", "5", "4"].includes(effRating(it))));
    check("Full days are chronological before showing thumbnails", large.allNext === null &&
      large.allItems.length === large.total && inCaptureOrder(large.allItems));
    check("Equal capture times use stable photo ID order", large.allItems.some((it, i, items) =>
      i && it.taken === items[i - 1].taken && it.id > items[i - 1].id));
    row = await revealDay(large);
    await settled();
    const expandedWork = countSteadyRenderWork(".timeline-photo");
    check("Steady expanded Timeline skips repeated tile styles and late geometry reads",
      expandedWork.styles === 0 && expandedWork.stage === 2 && expandedWork.lateReads === 0);
    const stageRect = $("timelineStage").getBoundingClientRect();
    const gridTop = stageRect.top + photoTimeline.offsets[photoTimeline.dayIndices.get(large.day)] + TIMELINE_DAY_PADDING;
    check("Timeline model positions match the expanded photo grid and footer",
      Math.abs(row.querySelector(".timeline-photos").getBoundingClientRect().top - gridTop) < .05 &&
      Math.abs($("timelineFooter").getBoundingClientRect().top - stageRect.top - photoTimeline.offsets.at(-1)) < .05);
    const here = scrollY, increasing = nodes => nodes.every((node, i) => !i || +nodes[i - 1].dataset.index < +node.dataset.index);
    scrollTo(0, here + 8 * (photoTimeline.tile + 6)); renderPhotoTimeline();
    const forward = [...row.querySelector(".timeline-photos").children];
    scrollTo(0, here); renderPhotoTimeline();
    const back = [...row.querySelector(".timeline-photos").children];
    check("Reversing Timeline scrolling restores the same DOM index order",
      increasing(forward) && increasing(back) && back.length > 0 &&
      back.every(button => row.photoNodes.get(+button.dataset.index) === button));
    const firstVisible = row.querySelector(".timeline-photo[data-pid]");
    firstVisible.click(); await wait(() => state.timelineDay === large, "chronological photo card");
    check("The photo card shows the full capture timestamp as its first metadata item", cardTaken() === state.shown.taken);
    const current = state.deck.findIndex(it => it.id === state.shown.id);
    const following = state.deck[current + 1];
    if (following){
      $("detail").querySelector(".nav.next").click();
      await wait(() => state.shown.id === following.id, "chronological next photo");
    }
    check("Card navigation follows displayed capture order and updates the timestamp",
      inCaptureOrder(state.deck) && cardTaken() === state.shown.taken);
    closeDetail();
    const pairedTimeline = large.allItems.find(it => it.has_raw);
    await openTimelinePhoto(large, pairedTimeline.id);
    check("Timeline cards show RAW paths and actions", state.shown.raw_files.length > 0 &&
      JSON.stringify(rawPaths()) === JSON.stringify(state.shown.raw_files.map(file => file.path)) &&
      $("detail").querySelectorAll(".raw-reveal").length === state.shown.raw_files.length);
    closeDetail();

    change("timelineRating", "all"); change("timelineUnrated", true); await settled();
    const paused = photoTimeline.days.find(day => day.day === "2020-01-03");
    row = await revealDay(paused);
    const metadataFetch = window.fetch.bind(window);
    let holdBatch = true, releaseBatch;
    window.fetch = (url, options) => {
      const request = new URL(url, location.origin);
      if (holdBatch && request.pathname === "/api/timeline/day" && +request.searchParams.get("offset") > 0){
        holdBatch = false;
        return metadataFetch(url, options).then(r => r.text()).then(text => new Promise(resolve => {
          releaseBatch = () => resolve(new Response(text, {headers:{"Content-Type":"application/json"}}));
        }));
      }
      return metadataFetch(url, options);
    };
    row.querySelector(".timeline-toggle-all").click();
    await wait(() => releaseBatch, "second metadata batch held");
    renderPhotoTimeline(); row = photoTimeline.mounted.get(paused.day);
    check("Partial full-day metadata is not shown in a misleading order", paused.allItems.length < paused.total &&
      !row.querySelector(".timeline-photo[data-pid]") && row.querySelector(".progress").textContent.includes("500/"));
    const pausedLoad = paused.allTask;
    row.querySelector(".timeline-toggle-all").click();
    releaseBatch(); await pausedLoad; await settled(); window.fetch = metadataFetch;
    check("Collapsing pauses metadata loading and restores sorted highlights", !paused.expanded &&
      paused.allNext !== null && inCaptureOrder(paused.items));
    row = await revealDay(paused); row.querySelector(".timeline-toggle-all").click();
    await settled();
    check("Expanding resumes the cursor and sorts the whole day", paused.allNext === null &&
      paused.allItems.length === paused.total && new Set(ids(paused.allItems)).size === paused.total &&
      inCaptureOrder(paused.allItems));
    const greats = paused.allItems.filter(it => it.mark === "great");
    const bads = paused.allItems.filter(it => it.mark === "bad");
    const ordinary = paused.allItems.filter(it => it.mark !== "great" && it.mark !== "bad");
    check("Every 5+ photo leads the day even if taken later", greats.length > 0 &&
      JSON.stringify(ids(paused.allItems.slice(0, greats.length))) === JSON.stringify(ids(byTime(greats))) &&
      greats.some(great => ordinary.some(other => great.taken > other.taken)));
    check("Every bad photo follows unrated even if taken earlier", bads.length > 0 &&
      JSON.stringify(ids(paused.allItems.slice(-bads.length))) === JSON.stringify(ids(byTime(bads))) &&
      bads.some(bad => ordinary.some(other => !other.mark && !other.rating && bad.taken < other.taken)));
    check("Other ratings and unrated share chronological order", inCaptureOrder(ordinary) &&
      JSON.stringify(ids(ordinary)) === JSON.stringify(ids(byTime(ordinary))));

    const unrated = ordinary.find(it => !it.mark && !it.rating);
    row = await revealDay(paused);
    await openTimelinePhoto(paused, unrated.id);
    await wait(() => state.timelineDay === paused && state.shown.id === unrated.id, "unrated card for ordering edit");
    $("detail").querySelector(".rate .great").click();
    await wait(() => state.shown.mark === "great" && !photoTimeline.updating.size, "promote photo to 5+");
    // The refreshed highlights can arrive before the full-day metadata prefetch.
    await settled();
    check("Rating edit moves a photo into the leading time-sorted group", inCaptureOrder(paused.allItems) &&
      paused.allItems.slice(0, greats.length + 1).some(it => it.id === unrated.id) && inCaptureOrder(state.deck));
    $("detail").querySelector(".rate .bad").click();
    await wait(() => state.shown.mark === "bad" && !photoTimeline.updating.size, "move photo to bad");
    await settled();
    check("Rating edit moves a photo into the trailing time-sorted group", inCaptureOrder(paused.allItems) &&
      paused.allItems.slice(-(bads.length + 1)).some(it => it.id === unrated.id) && inCaptureOrder(state.deck));
    $("detail").querySelector(".rate .bad").click();
    await wait(() => !state.shown.mark && !photoTimeline.updating.size, "restore unrated photo");
    await settled();
    closeDetail();

    const annotated = paused.allItems.find(it => it.mark === "great" && it.camera && it.lens && it.focal && it.fnumber);
    const originalTags = tagsOf(annotated), originalComment = annotated.comment || "";
    row = await revealDay(paused);
    await openTimelinePhoto(paused, annotated.id);
    await wait(() => state.shown.id === annotated.id && state.timelineDay === paused, "annotation card");
    const card = state.shown;
    const thumb = () => [...photoTimeline.mounted.get(paused.day).photoNodes.values()]
      .find(button => button.dataset.pid === String(card.id));
    const info = () => thumb().dataset.photoTooltip;
    const writeTags = async list => {
      saveTags(card, list);
      await wait(() => JSON.stringify(tagsOf(card)) === JSON.stringify(list) && !photoTimeline.updating.size, "tags saved");
      await settled(); await revealDay(paused);
    };
    const writeComment = async text => {
      saveComment(card, text);
      await wait(() => (card.comment || "") === text && (text
        ? info().endsWith("Comment: " + text) : !info().includes("\nComment: ")), "comment saved");
    };
    const lines = info().split("\n").filter(line => line !== "RAW file available");
    check("Tooltip shows real metadata values with settings on one line", lines[0] === card.filename && lines[1] === "Taken: " + card.taken &&
      lines[2] === "Camera model: " + card.camera && lines[3] === "Lens: " + card.lens &&
      lines[4] === "Focal length: " + card.focal + " mm · Aperture: f/" + card.fnumber +
        " · ISO: 400 · Shutter speed: 1/125");
    await writeTags([]); await writeComment("");
    check("Both annotation badges are hidden without tags or comment", thumb().querySelector(".timeline-tags-badge").hidden &&
      thumb().querySelector(".timeline-comment-badge").hidden && thumb().querySelector(".timeline-annotations").hidden &&
      !info().includes("\nTags: ") && !info().includes("\nComment: ") &&
      info().split("\n").length === 5 + Number(!!card.has_raw));
    await writeTags(["kids"]);
    check("Tags alone show only the tag badge and update the tooltip", !thumb().querySelector(".timeline-tags-badge").hidden &&
      thumb().querySelector(".timeline-comment-badge").hidden &&
      info().endsWith("\nTags: kids") && !info().includes("\nComment: "));
    const indicator = thumb().querySelector(".timeline-tags-badge").getBoundingClientRect();
    const ratingBadge = thumb().querySelector(".timeline-badge").getBoundingClientRect();
    const tile = thumb().getBoundingClientRect();
    check("Tag badge is at bottom right opposite the rating", indicator.right <= tile.right &&
      indicator.left > ratingBadge.right && Math.abs(indicator.bottom - ratingBadge.bottom) <= 1);
    await writeTags([]);
    await writeComment('Note <b> & "quoted"');
    check("Comment alone shows only the comment badge and remains plain text", !thumb().querySelector(".timeline-comment-badge").hidden &&
      thumb().querySelector(".timeline-tags-badge").hidden &&
      info().endsWith('Comment: Note <b> & "quoted"') && !info().includes("\nTags: ") && !thumb().querySelector("b"));
    await writeTags(["kids"]);
    check("Tags and comment show two distinct badges", thumb().querySelectorAll(".timeline-annotation:not([hidden])").length === 2 &&
      thumb().querySelector(".timeline-tags-badge").innerHTML !== thumb().querySelector(".timeline-comment-badge").innerHTML &&
      info().includes('\nTags: kids\nComment: Note <b> & "quoted"'));
    const tagBox = thumb().querySelector(".timeline-tags-badge").getBoundingClientRect();
    const commentBox = thumb().querySelector(".timeline-comment-badge").getBoundingClientRect();
    check("Both badges fit side by side without covering the rating", tagBox.right < commentBox.left &&
      tagBox.left > thumb().querySelector(".timeline-badge").getBoundingClientRect().right &&
      commentBox.right <= thumb().getBoundingClientRect().right && Math.abs(tagBox.bottom - commentBox.bottom) <= 1);
    const smallest = createTimelinePhoto(paused, {...card, mark:"5"});
    smallest.style.width = "96px"; smallest.style.height = "96px"; document.body.appendChild(smallest);
    check("Both icons fit next to five stars on a small thumbnail",
      smallest.querySelector(".timeline-tags-badge").getBoundingClientRect().left >=
      smallest.querySelector(".timeline-badge").getBoundingClientRect().right);
    smallest.remove();
    await writeComment(originalComment); await writeTags(originalTags);
    closeDetail();
    row = await revealDay(paused);
    const hoverTile = [...row.photoNodes.values()].find(button => Number(button.dataset.pid) % 3 === 1);
    hoverPointer(hoverTile, "pointerenter");
    hoverPointer(hoverTile, "pointerleave");
    await delay(300);
    check("Passing over a Timeline tile does not open a preview", hoverPreview.hidden && !hoverPreview.querySelector("img"));
    let hoverRequests = 0;
    const hoverFetch = window.fetch;
    window.fetch = (url, options) => {
      if (String(url).startsWith("/api/timeline")) hoverRequests++;
      return hoverFetch.call(window, url, options);
    };
    const hoverURL = thumbnailURL(photos.get(Number(hoverTile.dataset.pid)), 800);
    const loadHoverImage = loadThumbnail;
    let finishHoverImage;
    loadThumbnail = (image, url, done) => {
      if (url === hoverURL) finishHoverImage = () => loadHoverImage(image, url, done);
      else loadHoverImage(image, url, done);
    };
    try {
      await wait(() => !photoTimeline.frame && !thumbScrollTimer, "tile settled before hover");
      hoverPointer(hoverTile, "pointerenter");
      await wait(() => finishHoverImage, "hover photo requested");
      check("The hover preview stays hidden while the photo is loading",
        hoverPreview.hidden && !hoverPreview.getClientRects().length);
      finishHoverImage();
      await wait(() => !hoverPreview.hidden && hoverPreview.querySelector("img")?.naturalWidth, "hover preview loaded");
      const portrait = hoverPreview.querySelector("img");
      check("Timeline hover shows the current metadata and a larger uncropped portrait",
        !hoverTile.title && $("photoHoverInfo").textContent === hoverTile.dataset.photoTooltip &&
        portrait.naturalHeight > portrait.naturalWidth && previewShowsPhoto(hoverTile, portrait));
    } finally {
      loadThumbnail = loadHoverImage;
      window.fetch = hoverFetch;
    }
    check("Hover needs no additional Timeline metadata request", hoverRequests === 0);
    document.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
    check("Escape dismisses the hover preview", hoverPreview.hidden && !hoverPreview.querySelector("img"));
    change("timelineRating", "good"); change("timelineUnrated", false); await settled();

    $("timelineTags").open = true;
    await wait(() => $("timelineTagOptions").querySelector('input[value="kids"]'), "tag options");
    const tagMenu = document.querySelector(".timeline-tag-menu").getBoundingClientRect();
    check("Open tag menu fits the viewport", document.documentElement.scrollWidth <= innerWidth + 1 &&
      tagMenu.left >= 0 && tagMenu.right <= document.documentElement.clientWidth + 1);
    $("timelineTagOptions").querySelector('input[value="kids"]').click(); await settled();
    $("timelineTagOptions").querySelector('input[value="море"]').click(); await settled();
    check("Tags select any and render removable chips below the controls", photoTimeline.tags.length === 2 &&
      $("timelineTagChips").children.length === 2 && new URL(timelineURL(), location.origin).searchParams.getAll("tag").length === 2 &&
      $("timelineTagChips").getBoundingClientRect().top >= toolbar.getBoundingClientRect().bottom);
    $("timelineTagSearch").value = "мор"; $("timelineTagSearch").dispatchEvent(new Event("input"));
    await wait(() => $("timelineTagOptions").children.length === 1 &&
      $("timelineTagOptions").querySelector('input[value="море"]'), "tag search");
    check("Tag search retains checked selection", document.querySelector("#timelineTagOptions input").checked);
    $("timelineTagsClear").click(); await settled();
    check("Clear tags restores unfiltered tags", !photoTimeline.tags.length && !$("timelineTagChips").children.length);
    $("timelineTags").open = false;

    // The presentation limit must be applied after every rating/unrated/tag
    // combination, with Show all exposing exactly the paged, filtered result.
    for (const mode of ["all", "good", "great"]){
      for (const unrated of [false, true]){
        for (const selected of [["kids"], ["kids", "море"]]){
          change("timelineRating", mode); change("timelineUnrated", unrated);
          $("timelineTagsClear").click();
          selected.forEach(tag => selectTimelineTag(tag, true));
          await settled();
          const chosen = photoTimeline.days.find(day => day.day === "2020-01-03");
          const highlights = ids(chosen.items);
          const description = mode + "/unrated=" + unrated + "/tags=" + selected.length;
          check("Fifteen after filters: " + description, photoTimeline.limitDaily &&
            !chosen.expanded && chosen.items.length === 15 && photoTimeline.days.every(day => day.items.length <= 15));
          let target = await revealDay(chosen);
          check("Show all is offered after filters: " + description,
            !target.querySelector(".timeline-toggle-all").hidden);
          target.querySelector(".timeline-toggle-all").click();
          while (chosen.allNext !== null){ await loadAllTimelineDay(chosen); }
          await settled();
          const expected = [];
          let offset = 0;
          while (true){
            const query = new URLSearchParams({day:chosen.day, rating_mode:mode,
              unrated:unrated ? "1" : "0", seed:photoTimeline.seed, limit:137, offset});
            selected.forEach(tag => query.append("tag", tag));
            const page = await fetch("/api/timeline/day?" + query).then(r => r.json());
            expected.push(...page.items);
            if (page.next === null) break;
            offset = page.next;
          }
          check("Show all contains every filtered photo exactly once: " + description,
            JSON.stringify(ids(chosen.allItems)) === JSON.stringify(ids(captureOrder(expected))) &&
            chosen.total === expected.length && chosen.expanded);
          target = await revealDay(chosen);
          target.querySelector(".timeline-toggle-all").click(); await settled();
          check("Collapse restores the same filtered fifteen: " + description,
            !chosen.expanded && inCaptureOrder(chosen.items) && JSON.stringify(ids(chosen.items)) === JSON.stringify(highlights));
          const small = photoTimeline.days.find(day => day.total <= 15);
          if (small){
            target = await revealDay(small);
            check("No Show all for fifteen or fewer matches: " + description,
              target.querySelector(".timeline-toggle-all").hidden);
          }
          change("timelineLimit", false); await settled();
          check("Limit off preserves filters and shows all automatically: " + description,
            photoTimeline.days.every(day => day.expanded) &&
            photoTimeline.days.find(day => day.day === chosen.day).total === expected.length &&
            photoTimeline.ratingMode === mode && photoTimeline.includeUnrated === unrated &&
            JSON.stringify(photoTimeline.tags) === JSON.stringify(selected));
          change("timelineLimit", true); await settled();
        }
      }
    }
    $("timelineTagsClear").click(); await settled();
    change("timelineUnrated", false); await settled();

    change("timelineRating", "all"); await settled();
    const allDay = photoTimeline.days.find(day => day.day === "2020-01-02");
    check("Good to bad includes a bad-only day", allDay?.items[0]?.mark === "bad");
    change("timelineRating", "great"); await settled();
    check("5+ mode excludes other ratings", photoTimeline.days.every(day => day.items.every(it => it.mark === "great")));
    change("timelineUnrated", true); await settled();
    check("Unrated is independent of 5+ mode", photoTimeline.days.some(day => day.day === "2020-01-04"));

    const field = async value => {
      change("timelineFilter", value);
      await wait(() => !timelineOptions.loading && timelineOptions.items.length, "extra options for " + value);
    };
    const searchOptions = async (query, expected) => {
      $("timelineOptionSearch").value = query;
      $("timelineOptionSearch").dispatchEvent(new Event("input"));
      await wait(() => !timelineOptions.loading && timelineOptions.items.length === 1 &&
        timelineOptions.items[0].k === expected, "option search " + query);
    };
    const chooseOption = async value => {
      const button = [...$("timelineOptionList").querySelectorAll("button")].find(b => b.dataset.value === value);
      check("Option exists: " + value, !!button);
      button.click(); await settled();
      check("One option is applied: " + value, photoTimeline.extraValue === value &&
        timelineParams().getAll("extra_value").length === 1);
    };
    await field("camera");
    check("Long option lists load thirty at a time", timelineOptions.items.length === 30 && timelineOptions.next === 30);
    const optionMenu = document.querySelector(".timeline-extra-menu").getBoundingClientRect();
    check("Option popup fits narrow and wide viewports", document.documentElement.scrollWidth <= innerWidth + 1 &&
      optionMenu.left >= 0 && optionMenu.right <= document.documentElement.clientWidth + 1 &&
      optionMenu.top >= $("timelineFilterSummary").getBoundingClientRect().bottom - 1);
    $("timelineOptionMore").click();
    await wait(() => !timelineOptions.loading && timelineOptions.items.length === 60, "more camera options");
    check("More options have no duplicates", new Set(timelineOptions.items.map(item => item.k)).size === 60);
    await searchOptions("Camera 02", "Camera 02");
    $("timelineOptionSearch").dispatchEvent(new KeyboardEvent("keydown", {key:"ArrowDown", bubbles:true}));
    check("Option list supports keyboard focus", document.activeElement.getAttribute("role") === "option");
    await chooseOption("Camera 02");
    check("Selected option stays visible", $("timelineFilterSummary").textContent === "Camera 02");
    const cameraDay = photoTimeline.days[0];
    let cameraRow = await revealDay(cameraDay);
    cameraRow.querySelector(".timeline-photo").click();
    await wait(() => state.timelineDay === cameraDay, "filtered camera card");
    check("Card obeys the selected camera", state.shown.camera === "Camera 02" && matchesTimelinePhoto(state.shown));
    closeDetail();
    await field("lens");
    check("Changing field clears the old option", !photoTimeline.extraValue && timelineParams().get("extra_value") === null);
    await searchOptions("юпитер", "Юпитер ' %_! 50 mm");
    await chooseOption("Юпитер ' %_! 50 mm");
    await field("year"); await chooseOption("2020");
    const yearDay = photoTimeline.days.find(day => day.total > 15);
    check("Fifteen is applied after the extra filter", !yearDay.expanded && yearDay.items.length === 15);
    const yearRow = await revealDay(yearDay);
    yearRow.querySelector(".timeline-toggle-all").click();
    while (yearDay.allNext !== null) await loadAllTimelineDay(yearDay);
    check("Show all retains the extra option", yearDay.allItems.length === yearDay.total && timelineParams().get("extra_value") === "2020");
    await field("focal");
    await searchOptions("36-50", "36-51"); await chooseOption("36-51");
    const equivalentPhotos = photoTimeline.days.flatMap(day => day.items);
    check("Focal filter and client matching use 35mm equivalents", equivalentPhotos.length > 0 &&
      equivalentPhotos.every(it => it.focal35 >= 36 && it.focal35 < 51 && matchesTimelinePhoto(it)));
    check("Equivalent ranges include photos outside the actual focal range", equivalentPhotos.some(it =>
      it.focal === null || it.focal < 36 || it.focal >= 51));
    await field("focal"); await chooseOption(NONE);
    const missingEquivalentPhotos = photoTimeline.days.flatMap(day => day.items);
    check("Missing equivalents stay unspecified in server and client filters", missingEquivalentPhotos.length > 0 &&
      missingEquivalentPhotos.every(it => it.focal35 === null && matchesTimelinePhoto(it)) &&
      missingEquivalentPhotos.some(it => it.focal !== null));
    await field("aperture");
    await searchOptions("2.8", "2.1-3.0"); await chooseOption("2.1-3.0");
    check("Aperture and focal use separate range selections", photoTimeline.extraType === "aperture" &&
      photoTimeline.extraValue === "2.1-3.0");
    $("timelineFilterOptions").open = true;
    await wait(() => !timelineOptions.loading && timelineOptions.items.length, "reopen aperture options");
    $("timelineOptionClear").click(); await settled();
    check("Clear option keeps the chosen filter type", !photoTimeline.extraValue && photoTimeline.extraType === "aperture");
    $("timelineOptionSearch").value = "not present";
    $("timelineOptionSearch").dispatchEvent(new Event("input"));
    await wait(() => $("timelineOptionStatus").textContent === "No matching options.", "empty option search");
    check("Empty search results do not add a filter", !photoTimeline.extraValue);

    const optionsFetch = window.fetch.bind(window);
    let holdOptions = true, releaseOptions;
    window.fetch = (url, options) => {
      if (holdOptions && String(url).startsWith("/api/timeline/options")){
        holdOptions = false;
        return optionsFetch(url, options).then(r => r.text()).then(text => new Promise(resolve => {
          releaseOptions = () => resolve(new Response(text, {headers:{"Content-Type":"application/json"}}));
        }));
      }
      return optionsFetch(url, options);
    };
    change("timelineFilter", "camera");
    await wait(() => releaseOptions, "old option request held");
    await field("lens"); releaseOptions(); await delay(100); window.fetch = optionsFetch;
    check("Old options cannot overwrite another field", photoTimeline.extraType === "lens" &&
      timelineOptions.items.every(item => item.k === NONE || item.l.startsWith("Lens") || item.l.startsWith("Юпитер")));
    change("timelineFilter", ""); await settled();
    check("No extra filter clears both values", !photoTimeline.extraType && !photoTimeline.extraValue &&
      !timelineParams().has("extra_type") && !timelineParams().has("extra_value"));

    // Deliver an obsolete response even after AbortController cancellation.
    const realFetch = window.fetch.bind(window);
    let hold = true, release;
    window.fetch = (url, options) => {
      if (hold && String(url).startsWith("/api/timeline/photos")){
        hold = false;
        return realFetch(url, options).then(r => r.text()).then(text => new Promise(resolve => {
          release = () => resolve(new Response(text, {headers:{"Content-Type":"application/json"}}));
        }));
      }
      return realFetch(url, options);
    };
    change("timelineRating", "all");
    await wait(() => release, "held response");
    change("timelineUnrated", false); change("timelineRating", "great"); await settled();
    release(); await delay(100); window.fetch = realFetch;
    check("Old filter response cannot replace the new selection", photoTimeline.ratingMode === "great" &&
      !photoTimeline.includeUnrated && photoTimeline.days.every(day => day.items.every(it => it.mark === "great")));

    selectTimelineTag("other", true); await settled();
    let day = photoTimeline.days[0]; row = await revealDay(day);
    row.querySelector(".timeline-photo").click(); await wait(() => state.timelineDay === day, "photo card");
    $("detail").querySelector(".rate .bad").click();
    await wait(() => !photoTimeline.days.length && !state.timelineDay, "rating removes day");
    check("Rating edit removes nonmatching photo and day", !$("veil").classList.contains("on"));
    change("timelineRating", "all"); await settled();
    day = photoTimeline.days[0]; row = await revealDay(day);
    row.querySelector(".timeline-photo").click(); await wait(() => state.timelineDay === day, "bad photo card");
    $("detail").querySelector(".tagctl .tg button").click();
    await wait(() => !photoTimeline.days.length && !state.timelineDay, "tag removes day");
    check("Tag edit removes a nonmatching photo", !$("veil").classList.contains("on"));

    $("timelineTagsClear").click(); change("timelineRating", "good");
    change("timelineUnrated", false); change("timelineLimit", true); await settled();
    const bulkDay = photoTimeline.days.find(day => day.day === "2019-01-01");
    row = await revealDay(bulkDay);
    row.querySelector(".timeline-add-tags").click();
    await wait(() => timelineBulk.preview, "bulk day preview");
    check("Bulk dialog counts filtered photos and includes hidden highlights", $("timelineBulk").open &&
      timelineBulk.preview.matched === 24 && timelineBulk.preview.total === 40 &&
      $("timelineBulkScope").textContent.includes("9 photos hidden") && !$("timelineBulkWarning").hidden &&
      $("timelineBulkWarning").textContent.includes("16 photos") && $("timelineBulkOK").disabled);
    const dialogRect = $("timelineBulk").getBoundingClientRect();
    check("Tag dialog fits the viewport", dialogRect.left >= 0 && dialogRect.right <= innerWidth &&
      dialogRect.top >= 0 && dialogRect.bottom <= innerHeight && $("timelineBulk").scrollWidth <= $("timelineBulk").clientWidth);
    $("timelineBulkSearch").value = "bad tag";
    $("timelineBulkSearch").dispatchEvent(new Event("input")); $("timelineBulkAdd").click();
    check("Invalid bulk tags are explained", !timelineBulk.selected.length && $("timelineBulkStatus").textContent.includes("underscores (_) or hyphens (-)"));
    addTimelineBulkTag("Cancel_Test-1"); await wait(() => timelineBulk.preview, "cancel preview");
    check("Timeline accepts both tag separators", timelineBulk.selected[0] === "cancel_test-1");
    $("timelineBulkCancel").click();
    const bulkRecords = async () => (await fetch("/api/timeline/day?day=2019-01-01&rating_mode=all&unrated=1&limit=500").then(r => r.json())).items;
    check("Cancel leaves the whole day unchanged", !$("timelineBulk").open &&
      (await bulkRecords()).every(it => it.tags === "base"));
    row.querySelector(".timeline-add-tags").click();
    await wait(() => timelineBulk.preview && $("timelineBulkSuggestions").querySelector("button"), "bulk suggestions");
    $("timelineBulkSearch").value = "BASE";
    $("timelineBulkSearch").dispatchEvent(new Event("input"));
    await wait(() => $("timelineBulkSuggestions").querySelector("button")?.textContent.startsWith("base"), "search existing bulk tag");
    $("timelineBulkSuggestions").querySelector("button").click();
    await wait(() => timelineBulk.preview && timelineBulk.selected[0] === "base", "existing bulk tag");
    $("timelineBulkSearch").value = "NewBulk";
    $("timelineBulkSearch").dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true, cancelable:true}));
    await wait(() => timelineBulk.preview && !$("timelineBulkOK").disabled, "new bulk tag ready");
    check("Bulk selection combines existing and new normalized tags", timelineBulk.selected.join(",") === "base,newbulk" && !photoTimeline.tags.length);
    await fetch("/api/comment/3001", {method:"POST", body:new URLSearchParams({text:"Concurrent edit"})});
    $("timelineBulkOK").click();
    await wait(() => !timelineBulk.busy && $("timelineBulkStatus").textContent.includes("archive changed"), "bulk revision conflict");
    check("Concurrent edits require reviewing refreshed counts", $("timelineBulk").open && !$("timelineBulkOK").disabled &&
      (await bulkRecords()).every(it => it.tags === "base"));
    $("timelineBulkOK").click();
    await wait(() => !$("timelineBulk").open && !photoTimeline.updating.size, "bulk save"); await settled();
    const taggedBulk = await bulkRecords();
    check("Bulk save adds tags to all filtered photos beyond fifteen and preserves excluded photos", taggedBulk.every(it =>
      it.mark === "great" ? it.tags === "base,newbulk" : it.tags === "base") && taggedBulk.filter(it => it.tags.includes("newbulk")).length === 24);
    check("Bulk save invalidates Statistics and keeps Timeline filters", !state.statsLoaded && photoTimeline.ratingMode === "good" &&
      !photoTimeline.includeUnrated && photoTimeline.limitDaily && !photoTimeline.tags.length);
    const updatedBulk = photoTimeline.days.find(day => day.day === bulkDay.day);
    row = await revealDay(updatedBulk);
    check("Bulk save refreshes thumbnail tags and badges", [...row.photoNodes.values()].every(button =>
      button.dataset.photoTooltip.includes("Tags: base, newbulk") && !button.querySelector(".timeline-tags-badge").hidden));
    row.querySelector(".timeline-toggle-all").click();
    await wait(() => updatedBulk.allNext === null && !updatedBulk.allLoading, "tagged day expanded");
    check("Show all contains all bulk-tagged matches", updatedBulk.allItems.length === 24 &&
      updatedBulk.allItems.every(it => tagsOf(it).includes("newbulk")));
    change("timelineLimit", false); await settled();
    row = await revealDay(photoTimeline.days.find(day => day.day === bulkDay.day));
    row.querySelector(".timeline-add-tags").click(); await wait(() => timelineBulk.preview, "unlimited bulk preview");
    check("Unlimited bulk preview uses the same matches without a display-limit note", timelineBulk.preview.matched === 24 &&
      !$("timelineBulkScope").textContent.includes("hidden by"));
    addTimelineBulkTag("second"); await wait(() => timelineBulk.preview && !$("timelineBulkOK").disabled, "second bulk tag");
    $("timelineBulkOK").click(); await wait(() => !$("timelineBulk").open && !photoTimeline.updating.size, "unlimited bulk save"); await settled();
    row = await revealDay(photoTimeline.days.find(day => day.day === bulkDay.day));
    row.querySelector(".timeline-add-tags").click(); await wait(() => timelineBulk.preview, "capacity preview");
    addTimelineBulkTag("third"); addTimelineBulkTag("fourth");
    await wait(() => timelineBulk.preview, "five total tags");
    check("Timeline permits five total tags and shows the count being added", !timelineBulk.preview.conflicts &&
      !$("timelineBulkOK").disabled && $("timelineBulkCount").textContent === "2/5");
    addTimelineBulkTag("fifth"); await wait(() => timelineBulk.preview, "capacity checked");
    check("Bulk tag capacity conflict blocks the entire operation", timelineBulk.preview.conflicts === 24 &&
      $("timelineBulkOK").disabled && $("timelineBulkStatus").textContent.includes("No photos will be changed"));
    $("timelineBulkCancel").click();
    change("timelineRating", "all"); change("timelineUnrated", true); await settled();
    row = await revealDay(photoTimeline.days.find(day => day.day === bulkDay.day));
    row.querySelector(".timeline-add-tags").click(); await wait(() => timelineBulk.preview, "whole day bulk preview");
    check("Whole-day tagging hides the filter warning", timelineBulk.preview.matched === 40 && $("timelineBulkWarning").hidden);
    $("timelineBulkCancel").click();

    // Removal offers only tags from the complete filtered day, and can remove
    // the current filter tag and other tags together without losing targets.
    await fetch("/api/tags/3001?tag=base&tag=newbulk&tag=unique", {method:"POST"});
    await fetch("/api/tags/3002?tag=base&tag=newbulk&tag=different", {method:"POST"});
    change("timelineRating", "good"); change("timelineUnrated", false); change("timelineLimit", true);
    selectTimelineTag("base", true); await settled();
    let removalDay = photoTimeline.days.find(day => day.day === bulkDay.day);
    row = await revealDay(removalDay);
    row.querySelector(".timeline-remove-tags").click(); await wait(() => timelineBulk.preview, "removal preview");
    check("Remove tags lists every tag in the filtered day with counts", timelineBulk.mode === "remove" &&
      $("timelineBulkTitle").textContent.startsWith("Remove tags") && $("timelineBulkAdd").hidden &&
      timelineBulk.available.length === 5 && $("timelineBulkSuggestions").querySelectorAll("input[type=checkbox]").length === 5 &&
      timelineBulk.available.find(item => item.tag === "second").n === 22 &&
      !timelineBulk.available.some(item => ["kids", "море"].includes(item.tag)));
    check("Removal warns about excluded photos and counts hidden matches", !$("timelineBulkWarning").hidden &&
      $("timelineBulkWarning").textContent.includes("16 photos") &&
      $("timelineBulkScope").textContent.includes("9 photos hidden") && $("timelineBulkOK").disabled);
    check("Date controls fit within their day", [...photoTimeline.mounted.values()].every(section =>
      section.querySelector(".timeline-date").getBoundingClientRect().height <= section.getBoundingClientRect().height));
    const removeCheck = tag => [...$("timelineBulkSuggestions").querySelectorAll("input")].find(input => input.value === tag);
    const removeChoose = async tag => {
      removeCheck(tag).focus();
      removeCheck(tag).click(); await wait(() => timelineBulk.preview, "removal selection " + tag);
    };
    $("timelineBulkSearch").value = "UNIQUE"; $("timelineBulkSearch").dispatchEvent(new Event("input"));
    check("Removal tag search filters the day list", $("timelineBulkSuggestions").querySelectorAll("input").length === 1 && !!removeCheck("unique"));
    await removeChoose("unique");
    check("Removal keeps keyboard focus after updating counts", document.activeElement === removeCheck("unique"));
    $("timelineBulkSearch").value = ""; $("timelineBulkSearch").dispatchEvent(new Event("input"));
    check("Removal search preserves checked tags", removeCheck("unique").checked && !$("timelineBulkOK").disabled);
    $("timelineBulkCancel").click();
    check("Cancelling removal preserves tags", (await bulkRecords()).find(it => it.id === 3001).tags.includes("unique"));
    row.querySelector(".timeline-remove-tags").click(); await wait(() => timelineBulk.preview, "removal reopen");
    await removeChoose("base"); await removeChoose("newbulk"); await removeChoose("unique"); await removeChoose("different");
    check("Removal supports more than three selected tags", timelineBulk.selected.length === 4 &&
      !$("timelineBulkSearch").disabled && !$("timelineBulkOK").disabled && timelineBulk.preview.changed === 24);
    await fetch("/api/comment/3001", {method:"POST", body:new URLSearchParams({text:"Concurrent removal edit"})});
    $("timelineBulkOK").click();
    await wait(() => !timelineBulk.busy && $("timelineBulkStatus").textContent.includes("archive changed"), "removal revision conflict");
    check("Removal refreshes the tag list after a concurrent edit", $("timelineBulk").open &&
      timelineBulk.available.length === 5 && (await bulkRecords()).filter(it => it.mark === "great").every(it => tagsOf(it).includes("base")));
    const cachedBulk = listItems.find(it => it.id === 3001);
    let releaseBulkRead, bulkReads = 0;
    window.fetch = (url, options) => {
      const response = fetchAPI(url, options);
      if (!url.startsWith("/api/photos?") || ++bulkReads !== 1) return response;
      return response.then(snapshot => new Promise(resolve => { releaseBulkRead = () => resolve(snapshot); }));
    };
    const obsoleteBulkRead = loadPhotos(0);
    await wait(() => releaseBulkRead, "list snapshot held before removal");
    $("timelineBulkOK").click();
    await wait(() => !$("timelineBulk").open && !photoTimeline.updating.size, "filtered removal saved"); await settled();
    const removedBulk = await bulkRecords();
    check("Removal includes hidden photos, preserves excluded photos and keeps other tags", removedBulk.every(it =>
      it.mark === "great" ? (it.id <= 3002 ? !it.tags : it.tags === "second") : it.tags === "base"));
    check("Removing the filter tag updates Timeline membership without clearing filters", photoTimeline.tags.join(",") === "base" &&
      !photoTimeline.days.some(day => day.day === bulkDay.day) && !state.statsLoaded);
    check("Bulk removal clears tags in the cached list even when the photo leaves Timeline",
      cachedBulk === photos.get(3001) && cachedBulk.tags === null && photoNodes(".c-tags", 3001)[0].textContent === "");
    releaseBulkRead(); await obsoleteBulkRead;
    check("A list request spanning bulk removal rereads the data and preserves the cached tag change",
      bulkReads === 2 && listItems.find(it => it.id === 3001) === cachedBulk && cachedBulk.tags === null);
    window.fetch = fetchAPI;
    $("timelineTagsClear").click(); change("timelineLimit", false); await settled();
    removalDay = photoTimeline.days.find(day => day.day === bulkDay.day); row = await revealDay(removalDay);
    row.querySelector(".timeline-remove-tags").click(); await wait(() => timelineBulk.preview, "unlimited removal preview");
    check("Unlimited removal lists tags only on matching photos", timelineBulk.available.length === 1 &&
      timelineBulk.available[0].tag === "second" && timelineBulk.available[0].n === 22 && !$("timelineBulkScope").textContent.includes("hidden by"));
    await removeChoose("second"); $("timelineBulkOK").click();
    await wait(() => !$("timelineBulk").open && !photoTimeline.updating.size, "unlimited removal saved"); await settled();
    removalDay = photoTimeline.days.find(day => day.day === bulkDay.day); row = await revealDay(removalDay);
    check("Removal refreshes badges and tooltips on matching photos", [...row.photoNodes.values()].every(button =>
      button.querySelector(".timeline-tags-badge").hidden && !button.dataset.photoTooltip.includes("\nTags:")));
    row.querySelector(".timeline-remove-tags").click(); await wait(() => timelineBulk.preview, "empty removal list");
    check("Untagged matches show an empty state and cannot submit", !timelineBulk.available.length &&
      $("timelineBulkStatus").textContent === "No tags on matching photos." && $("timelineBulkOK").disabled);
    $("timelineBulkCancel").click();

    change("timelineRating", "all"); change("timelineUnrated", true); await settled();
    const portfolioDay = photoTimeline.days.find(day => day.day === "2020-01-03");
    row = await revealDay(portfolioDay);
    await wait(thumbsIdle, "Timeline thumbnail queue idle before switching views");
    const timelineTileWidth = row.querySelector(".timeline-photo[data-pid]").getBoundingClientRect().width;
    check("The Portfolio toggles are hidden in Timeline", portfolioOptions().every(input => !input.getClientRects().length));
    change("timelineShowSharpness", true);
    change("timelineView", "portfolio"); await settled();
    if (innerWidth >= 1920) check("The wide Portfolio toolbar fits on one line", toolbarOnOneLine());
    helpButton.click();
    check("Help shows Portfolio instructions in Portfolio", helpButton.getAttribute("aria-expanded") === "true" &&
      !!help.querySelector(".portfolio-option").getClientRects().length &&
      !help.querySelector(".timeline-help-timeline").getClientRects().length);
    helpButton.click();
    row = await revealDay(portfolioDay);
    const defaultPortfolio = photoTimeline.portfolioStream;
    check("Portfolio starts with all display options unchecked and only ordinary photos visible",
      portfolioOptions().every(input => input.getClientRects().length && !input.checked) &&
      ["Show day borders", "Show dates", "Show big pics"].every((label, i) =>
        portfolioOptions()[i].labels[0].textContent.trim() === label) &&
      defaultPortfolio.cells.every(cell => cell.width === 1 && cell.height === 1) &&
      !defaultPortfolio.entries.some(entry => entry.portfolioDate) && !$("portfolioOutlines") && !$("portfolioFillers") &&
      !!row.querySelector(".timeline-badge:not([hidden])"));
    check("Ordinary Portfolio tiles use the same sharpness palette as Timeline",
      $("timelineShowSharpness").checked && visibleSharpness(26, "55", "12") && visibleSharpness(27, "23", "0") &&
      sharpnessColors(26) === "rgb(130, 221, 156) / rgb(255, 179, 115)" &&
      sharpnessColors(27) === "rgb(245, 215, 107) / rgb(255, 133, 133)");
    const defaultThumb = row.querySelector(".timeline-photo[data-pid]");
    check("The default Portfolio grid shows the capture timestamp in the tooltip",
      defaultThumb.dataset.photoTooltip.split("\n").includes("Taken: " + photos.get(Number(defaultThumb.dataset.pid)).taken));
    const compactHoverTile = [...row.photoNodes.values()].find(button => Number(button.dataset.pid) % 3 === 2);
    const landscape = await hoverPhoto(compactHoverTile);
    check("Compact Portfolio hover shows the full landscape and existing text",
      landscape.naturalWidth > landscape.naturalHeight && previewShowsPhoto(compactHoverTile, landscape) &&
      $("photoHoverInfo").textContent === compactHoverTile.dataset.photoTooltip);
    hoverPointer(compactHoverTile, "pointerleave");
    check("Moving away closes the Portfolio preview", hoverPreview.hidden && !hoverPreview.querySelector("img"));
    for (const input of portfolioOptions()) change(input.id, true);
    await settled();
    row = await revealDay(portfolioDay);
    await wait(() => thumbsIdle() && !photoTimeline.layoutFrame, "Portfolio thumbnails finished loading");
    const portfolioThumbnails = [...$("timelineStage").querySelectorAll(".timeline-photo[data-pid]")];
    check("Portfolio loads its thumbnails when switching views with an idle queue", portfolioThumbnails.length > 0 &&
      portfolioThumbnails.every(button => button.querySelector(".thumb-image")?.naturalWidth &&
        getComputedStyle(button.querySelector(".noimg")).display === "none"));
    const ordinaryHoverTile = portfolioThumbnails.find(button => button.thumbJob.size === 200);
    const largeHoverTile = portfolioThumbnails.find(button => button.thumbJob.size === 800);
    check("Large Portfolio tiles retain the text-only tooltip",
      !!largeHoverTile?.title && largeHoverTile.title === largeHoverTile.dataset.photoTooltip);
    const ordinaryPreview = await hoverPhoto(ordinaryHoverTile);
    check("Ordinary Portfolio tiles still show a larger preview alongside large tiles", previewShowsPhoto(ordinaryHoverTile, ordinaryPreview));
    hoverPointer(ordinaryHoverTile, "pointerleave");
    const inPortfolioOrder = items => JSON.stringify(ids(items)) === JSON.stringify(ids(byTime(items)));
    const spanOverlap = (a, sizeA, b, sizeB) => Math.min(a + sizeA, b + sizeB) - Math.max(a, b);
    const tileNeighbors = (a, b, gap) =>
      ((Math.abs(a.left + a.width + gap - b.left) < .01 || Math.abs(b.left + b.width + gap - a.left) < .01) &&
        spanOverlap(a.top, a.height, b.top, b.height) > .001) ||
      ((Math.abs(a.top + a.height + gap - b.top) < .01 || Math.abs(b.top + b.height + gap - a.top) < .01) &&
        spanOverlap(a.left, a.width, b.left, b.width) > .001);
    const connectedTiles = (boxes, gap, allowCorners = false) => {
      if (!boxes.length) return true;
      const axisTouches = (startA, endA, startB, endB) =>
        Math.abs(startA - endB - gap) < .01 || Math.abs(startB - endA - gap) < .01;
      const cornerNeighbors = (a, b) => axisTouches(a.left, a.left + a.width, b.left, b.left + b.width) &&
        axisTouches(a.top, a.top + a.height, b.top, b.top + b.height);
      const reached = new Set([boxes[0]]);
      for (const box of reached){
        for (const other of boxes){
          if (!reached.has(other) && (tileNeighbors(box, other, gap) || (allowCorners && cornerNeighbors(box, other))))
            reached.add(other);
        }
      }
      return reached.size === boxes.length;
    };
    const mosaicHasConnectedDays = (layout, entries, showDates = true) => {
      let previous;
      for (let start = 0; start < entries.length;){
        const first = layout.boxes[start], day = entries[start].portfolioDay;
        if (!!entries[start].portfolioDate !== showDates || !first || (previous && (first.top < previous.top - .01 ||
            (Math.abs(first.top - previous.top) < .01 && first.left <= previous.left)))) return false;
        let end = start + 1;
        while (entries[end]?.portfolioDay === day) end++;
        const tiles = layout.boxes.slice(start, end);
        const ordinary = tiles.filter(tile => tile.width <= layout.base + .01);
        if (!connectedTiles(tiles, layout.gap, !showDates) || (showDates && tiles[1] && !tileNeighbors(first, tiles[1], layout.gap)) ||
            !ordinary.every((b, i) => !i || b.top > ordinary[i-1].top ||
              (b.top === ordinary[i-1].top && b.left > ordinary[i-1].left))) return false;
        previous = first; start = end;
      }
      return true;
    };
    check("Portfolio switches in place and retains filters", photoTimeline.view === "portfolio" &&
      photoTimeline.mounted.has(portfolioDay.day) && photoTimeline.ratingMode === "all" && photoTimeline.includeUnrated);
    const firstGreat = portfolioDay.allItems.findIndex(it => effRating(it) === "great");
    check("Portfolio puts 5+ between earlier and later ordinary photos in capture order",
      inPortfolioOrder(portfolioDay.allItems) && firstGreat > 0 &&
      portfolioDay.allItems.slice(0, firstGreat).some(it => !portfolioFeatured(it) && it.taken < portfolioDay.allItems[firstGreat].taken) &&
      portfolioDay.allItems.slice(firstGreat + 1).some(it => !portfolioFeatured(it) && it.taken > portfolioDay.allItems[firstGreat].taken));
    check("Portfolio uses date tiles without day headers or actions", $("timelineStage").clientWidth >= innerWidth - 40 &&
      row.querySelector(".portfolio-date-tile") && !$("timelineStage").querySelector(".timeline-date,.timeline-actions,button.tool"));
    const ratedDays = Array.from({length:5}, (_, i) => {
      const day = {day:"2020-01-0" + (5 - i)};
      return [{portfolioDate:day.day, portfolioDay:day}, ...Array.from({length:i + 2}, (_, j) => ({
        portfolioDay:day, mark:j === 0 ? "great" : "5", width:j % 2 ? 4000 : 6000, height:j % 2 ? 6000 : 4000}))];
    }).flat();
    check("Multiple days with mostly large images each form a connected region", [109, 360, 1280, 3840].every(width =>
      mosaicHasConnectedDays(portfolioMosaic(ratedDays, width), ratedDays)));
    const markerlessDays = ratedDays.filter(entry => !entry.portfolioDate);
    check("Portfolio packs markerless days as separate connected regions across widths", [109, 360, 1280, 3840].every(width =>
      mosaicHasConnectedDays(portfolioMosaic(markerlessDays, width, true), markerlessDays, false)));
    const plainDay = {day:"2020-01-01"}, plainPhotos = Array.from({length:4}, () => ({portfolioDay:plainDay}));
    const withDate = portfolioMosaic([{portfolioDate:plainDay.day, portfolioDay:plainDay}, ...plainPhotos], 360);
    const withoutDate = portfolioMosaic(plainPhotos, 360);
    check("Removing a date frees its cell for the first photo and can shorten the mosaic",
      JSON.stringify(withDate.boxes[0]) === JSON.stringify(withoutDate.boxes[0]) && withDate.height > withoutDate.height);
    check("Show big pics hides photo badges", !row.querySelector(".raw-badge,.timeline-badge:not([hidden]),.timeline-annotations"));
    const portfolioLayout = photoTimeline.portfolioStream;
    const fittedColumns = Math.max(4, Math.round((portfolioLayout.width + portfolioLayout.gap) /
      (timelineTileWidth + portfolioLayout.gap)));
    const ordinaryTile = portfolioLayout.entries.findIndex(entry => entry.photo && !portfolioFeatured(entry.photo));
    check("Portfolio fits whole columns across the stage at the Timeline scale", ordinaryTile >= 0 &&
      Math.abs(fittedColumns * (portfolioLayout.base + portfolioLayout.gap) - portfolioLayout.gap - portfolioLayout.width) < .01 &&
      Math.abs(portfolioLayout.boxes[ordinaryTile].width - portfolioLayout.base) < .01);
    const rightEdgeFilled = () => {
      const stage = $("timelineStage"), right = stage.getBoundingClientRect().right;
      return [...stage.querySelectorAll(".portfolio-tile,.portfolio-date-tile,.portfolio-filler")]
        .some(tile => Math.abs(tile.getBoundingClientRect().right - right) < .05);
    };
    check("Mounted Portfolio tiles reach the right edge", rightEdgeFilled());
    const alignedToGrid = (layout, box) => {
      const pitch = layout.base + layout.gap;
      return [box.left, box.top, box.width + layout.gap, box.height + layout.gap].every(value =>
        Math.abs(value / pitch - Math.round(value / pitch)) < .001);
    };
    const tileSpans = (layout, box, columns, rows) => {
      const pitch = layout.base + layout.gap;
      return Math.abs(box.width + layout.gap - columns * pitch) < .01 &&
        Math.abs(box.height + layout.gap - rows * pitch) < .01;
    };
    check("Portfolio mosaic stays within the width without overlapping images or captions", portfolioLayout.rows.every(line => {
      const boxes = line.indices.map(i => portfolioLayout.boxes[i]);
      return boxes.every((box, i) => alignedToGrid(portfolioLayout, box) && box.left >= 0 && box.left + box.width <= portfolioLayout.width + .01 &&
        boxes.slice(i + 1).every(other => box.left + box.width <= other.left + .01 ||
          other.left + other.width <= box.left + .01 || box.top + box.height <= other.top + .01 ||
          other.top + other.height <= box.top + .01));
    }));
    check("All mounted photos belong to their connected day and have unique nodes", mosaicHasConnectedDays(portfolioLayout, portfolioLayout.entries) &&
      new Set(portfolioThumbnails.map(button => button.dataset.pid)).size === portfolioThumbnails.length);
    check("All Portfolio thumbnails cover their tile with a centred crop", portfolioThumbnails.every(button => {
      const style = getComputedStyle(button);
      return style.backgroundSize === "cover" && style.backgroundPosition === "50% 50%";
    }));
    const outline = portfolioDayOutline([{left:0, top:0, width:40, height:40}, {left:46, top:0, width:86, height:86}], 6);
    check("An outline traces the outside through the gutter and cancels the common edge", outline.some(edge =>
      edge[0] === 43 && edge[1] === 43 && edge[2] === 43 && edge[3] === 89) &&
      !outline.some(edge => edge[0] === 43 && edge[2] === 43 && edge[1] < 43));
    const outlineCanvas = $("portfolioOutlines");
    check("Portfolio paints a viewport-sized, noninteractive day outline layer", outlineCanvas?.getAttribute("aria-hidden") === "true" &&
      getComputedStyle(outlineCanvas).pointerEvents === "none" && parseFloat(outlineCanvas.style.height) <= innerHeight + 1 &&
      outlineCanvas.getContext("2d").getImageData(0, 0, outlineCanvas.width, outlineCanvas.height).data.some((value, i) => i % 4 === 3 && value));
    check("Portfolio colors the full gutter between days and beside fillers", (() => {
      const boxes = [{left:0, top:0, width:40, height:40}, {left:46, top:0, width:40, height:86}];
      const regions = new Map([["A", {start:0, end:1, color:"#ff0000"}], ["B", {start:1, end:2, color:"#0000ff"}]]);
      renderPortfolioOutlines($("timelineStage"), {width:86, height:86, gap:6, boxes, regions}, 0, new Map([["A",[0]], ["B",[1]]]));
      const ctx = outlineCanvas.getContext("2d"), scale = ctx.getTransform().a;
      const pixel = (x, y) => [...ctx.getImageData(Math.floor((x + 3) * scale), Math.floor(y * scale), 1, 1).data].join();
      const samples = Array.from({length:6}, (_, i) => i + 40.5);
      const ok = samples.every(x => pixel(x, 20) === (x < 43 ? "255,0,0,255" : "0,0,255,255")) &&
        samples.every(y => pixel(20, y) === "255,0,0,255") && pixel(20, 20) === "0,0,0,0";
      renderPortfolioStream();
      return ok;
    })());
    check("Portfolio gives diagonally connected days a continuous colored gutter at the corner", (() => {
      const boxes = [[0,0], [46,46], [46,0], [0,46]].map(([left, top]) => ({left, top, width:40, height:40}));
      const regions = new Map([["A", {start:0, end:2, color:"#ff0000"}], ["B", {start:2, end:4, color:"#0000ff"}]]);
      renderPortfolioOutlines($("timelineStage"), {width:86, height:86, gap:6, boxes, regions}, 0, new Map([["A",[0,1]], ["B",[2,3]]]));
      const ctx = outlineCanvas.getContext("2d"), scale = ctx.getTransform().a;
      const pixel = (x, y) => [...ctx.getImageData(Math.floor((x + 3) * scale), Math.floor(y * scale), 1, 1).data].join();
      const ok = pixel(42.5, 42.5) === "255,0,0,255" && pixel(43.5, 43.5) === "255,0,0,255" &&
        pixel(43.5, 42.5) === "0,0,255,255" && pixel(42.5, 43.5) === "0,0,255,255";
      renderPortfolioStream();
      return ok;
    })());
    const stage = $("timelineStage");
    const hasDateTiles = () => !!stage.querySelector(".portfolio-date-tile");
    const datePhoto = portfolioDay.allItems[0];
    const photoButton = () => photoTimeline.mounted.get(portfolioDay.day)?.photoNodes.get(0);
    const takenLine = "Taken: " + datePhoto.taken;
    const dateInTitle = () => photoButton()?.dataset.photoTooltip.split("\n").includes(takenLine);
    change("portfolioShowBorders", false);
    check("Hiding day borders keeps the date tiles and photo dates visible",
      !$("portfolioOutlines") && hasDateTiles() && dateInTitle() && photoTimeline.portfolioStream === portfolioLayout);
    change("portfolioShowDates", false);
    const markerless = photoTimeline.portfolioStream;
    renderPortfolioStream();
    check("Hiding dates repacks the same photos with no date boxes", markerless !== portfolioLayout &&
      markerless.entries.length === portfolioLayout.entries.length - portfolioLayout.dayStarts.size &&
      [...markerless.photos.keys()].join() === [...portfolioLayout.photos.keys()].join() &&
      mosaicHasConnectedDays(markerless, markerless.entries, false));
    check("Hiding date tiles preserves the photo timestamp in the tooltip and accessible label",
      !hasDateTiles() && !$("portfolioOutlines") && dateInTitle() &&
      photoButton().getAttribute("aria-label").split("\n").includes(takenLine) && !row.hasAttribute("aria-label"));
    change("portfolioShowBorders", true);
    check("Restoring borders leaves dates hidden and keeps the same photo positions",
      !!$("portfolioOutlines") && !hasDateTiles() && dateInTitle() &&
      photoTimeline.portfolioStream === markerless);
    await openTimelinePhoto(portfolioDay, datePhoto.id);
    check("Portfolio cards show the capture timestamp first with date tiles hidden", cardTaken() === datePhoto.taken);
    change("portfolioShowDates", true);
    check("Showing date tiles keeps the timestamp in the open card and tooltip",
      hasDateTiles() && dateInTitle() && cardTaken() === datePhoto.taken && !!$("portfolioOutlines"));
    closeDetail();
    const fillerFixture = {base:40, gap:6, width:461, rows:[{top:0, height:132, indices:[0, 1, 2, 3]}],
      entries:[{color_hex:"#FF0000", camera:"Test camera"}, {color_hex:"#0000FF"}, {portfolioDate:"2020-01-01"}, {color_hex:null, iso:400}],
      boxes:[{left:0, top:0, width:132, height:132}, {left:184, top:0, width:132, height:132},
        {left:322, top:0, width:40, height:40}, {left:368, top:0, width:40, height:40}]};
    const fillerSquares = portfolioFillers(fillerFixture, 0);
    const squareAt = (left, top) => fillerSquares.find(tile => tile.left === left && tile.top === top);
    check("Portfolio facts point to an adjoining photo with data, including large or uncolored photos",
      [0, 46, 92].every(top => squareAt(138, top)?.fact?.text === "Camera: Test camera" &&
        squareAt(138, top).fact.x === -1 && squareAt(138, top).fact.y === 0) &&
      squareAt(414, 0)?.fact?.text === "ISO 400" && !squareAt(414, 92)?.fact);
    const metadata = {tags:"trees,summer", rating:5, mark:"great", camera:"C", lens:"L", focal:35, shutter:"1/125", iso:200};
    check("Portfolio fact choices respect the active filter and effective rating",
      ["Tags: trees, summer", "Rating: 5+", "Camera: C", "Lens: L", "35 mm · 1/125", "ISO 200"]
        .every(fact => portfolioPhotoFacts(metadata, "").includes(fact)) &&
      [["camera","Camera: C"], ["lens","Lens: L"], ["focal","35 mm · 1/125"]].every(([field, fact]) =>
        !portfolioPhotoFacts(metadata, field).includes(fact)) && !portfolioPhotoFacts({}, "").length);
    check("Portfolio mixes equally close red and blue photos in every row of an interior gap", [0, 46, 92].every(top =>
      squareAt(138, top)?.color === "rgb(128,0,128)"));
    check("Portfolio fills the right of the final band with gray squares beyond the colored neighbors", [0, 46, 92].every(top =>
      squareAt(414, top)?.color === "#808080") && fillerSquares.length === 10 && fillerSquares.every(tile =>
        tile.width === 40 && tile.height === 40 && tile.left + tile.width <= fillerFixture.width));
    // The initial viewport can be packed completely, especially on narrow screens.
    const coloredRow = portfolioLayout.rows.find((line, i) =>
      (line.fillers ?? portfolioFillers(portfolioLayout, i)).some(tile => tile.color !== "#808080"));
    check("Stored photo colors reach the Portfolio mosaic", !!coloredRow);
    scrollTo(0, scrollY + $("timelineStage").getBoundingClientRect().top + coloredRow.top); schedulePhotoTimeline();
    const mountedFillers = () => [...$("timelineStage").querySelectorAll(".portfolio-filler")];
    await wait(() => mountedFillers().some(tile => tile.style.backgroundColor !== "rgb(128, 128, 128)"), "colored fillers mounted");
    const fillerLayer = $("portfolioFillers");
    check("Portfolio renders noninteractive square cards with arrows for displayed facts", !fillerLayer.hasAttribute("aria-hidden") &&
      getComputedStyle(fillerLayer).pointerEvents === "none" && mountedFillers().every(tile => {
        const box = Object.fromEntries(["left", "top", "width", "height"].map(key => [key, parseFloat(tile.style[key])]));
        const orange = "rgb(227, 155, 51)";
        return (!tile.textContent || [".arrow", ".fact"].every(selector => {
          const element = tile.querySelector(selector);
          return element?.textContent && getComputedStyle(element).color === orange;
        })) &&
          tileSpans(portfolioLayout, box, 1, 1) && alignedToGrid(portfolioLayout, box);
      }));
    row = await revealDay(portfolioDay);
    check("Stored sharpness bands select square tiles for 5+ and five-star photos", [25, 26].every(id => {
      const index = portfolioDay.allItems.findIndex(item => item.id === id);
      return index >= 0 && tileSpans(portfolioLayout, portfolioDay.portfolioLayout.boxes[index], 4, 4);
    }));
    for (const [id, scores] of [[26, ["55", "12"]], [27, ["23", "0"]]]){
      if (!sharpnessBadge(id)){
        const box = photoTimeline.portfolioStream.photos.get(id);
        scrollTo(0, scrollY + $("timelineStage").getBoundingClientRect().top + box.top);
        schedulePhotoTimeline();
        await wait(() => sharpnessBadge(id), "sharpness tile mounted after scrolling");
      }
      const width = sharpnessBadge(id).parentElement.getBoundingClientRect().width;
      const large = width > photoTimeline.portfolioStream.base + 1;
      check(`Portfolio shows measured sharpness on an ${id === 26 ? "enlarged" : "ordinary"} tile`,
        visibleSharpness(id, ...scores) && large === (id === 26));
    }
    change("timelineShowSharpness", false);
    row = await revealDay(portfolioDay);
    const rotatedPhoto = {id:-1, mark:"great", width:6000, height:4000};
    portfolioThumbnailLoaded(rotatedPhoto, {naturalWidth:400, naturalHeight:600});
    check("Transposed thumbnails select the portrait grid size", portfolioTileSize(rotatedPhoto).width === 3 &&
      portfolioTileSize(rotatedPhoto).height === 4);
    const unspecifiedPhoto = {id:-2, mark:"5"};
    portfolioThumbnailLoaded(unspecifiedPhoto, {naturalWidth:800, naturalHeight:450});
    check("Loaded thumbnails supply missing widescreen dimensions", portfolioTileSize(unspecifiedPhoto).width === 4 &&
      portfolioTileSize(unspecifiedPhoto).height === 2);
    photoTimeline.sourceRatios.delete(-1); photoTimeline.sourceRatios.delete(-2);
    const normalSize = portfolioLayout.base;
    const sharpCentre = {sharp_center_l:"very sharp", sharp_edge_l:"soft"};
    const sizes = [
      [{mark:"great", width:4000, height:6000}, 3, 4],
      [{mark:"5", width:6000, height:4000}, 4, 3],
      [{rating:5, width:1600, height:900}, 4, 2],
      [{mark:"5", width:2000, height:900}, 4, 2],
      [{mark:"great", width:1600, height:900, ...sharpCentre}, 4, 4],
      [{mark:"5", width:900, height:1600, ...sharpCentre, sharp_edge_l:"very soft"}, 4, 4],
      [{mark:"5", width:1600, height:900, ...sharpCentre, sharp_edge_l:null}, 4, 2],
      [{mark:"great", width:4000, height:6000, sharp_center_l:null, sharp_edge_l:"soft"}, 3, 4],
      [{mark:"5", width:1600, height:900, ...sharpCentre, sharp_edge_l:"medium"}, 4, 2],
      [{mark:"5", width:800, height:800, ...sharpCentre, sharp_center_l:"sharp"}, 4, 3],
      [{mark:"4", width:1600, height:900, ...sharpCentre}, 1, 1],
      [{width:6000, height:4000, ...sharpCentre}, 1, 1]
    ];
    check("Large grid sizes follow rating, aspect ratio and complete sharpness bands", [109, 360, 1280, 2560, 3840].every(width => {
      const layout = portfolioMosaic(sizes.map(([item]) => item), width);
      return sizes.every(([, columns, rows], i) => tileSpans(layout, layout.boxes[i], columns, rows) &&
        alignedToGrid(layout, layout.boxes[i]) && layout.boxes[i].left + layout.boxes[i].width <= width + .01);
    }));
    check("Ordinary tiles pack against landscape and portrait heroes through their standard gutter", [360, 1280, 2560, 3840].every(width => {
      return [[6000, 4000], [4000, 6000]].every(([imageWidth, imageHeight]) => {
        const items = [{mark:"great", width:imageWidth, height:imageHeight}, ...Array.from({length:149}, () => ({mark:"4"}))];
        const layout = portfolioMosaic(items, width), [hero, first] = layout.boxes;
        if (hero.width + layout.gap + first.width > width + .01)
          return first.top >= hero.top + hero.height + layout.gap - .01;
        const beside = layout.boxes.filter(box => box.left >= hero.left + hero.width + layout.gap - .01 &&
          box.top < hero.top + hero.height && tileNeighbors(hero, box, layout.gap));
        return new Set(beside.map(box => box.top)).size > 1 && first.top === hero.top &&
          Math.abs(first.left - hero.width - layout.gap) < .01 &&
          connectedTiles(layout.boxes, layout.gap);
      });
    }));
    check("Date tiles use ordinary slots and consecutive days share rows", [360, 1280, 2560, 3840].every(width => {
      const a = {}, b = {}, entries = [
        {portfolioDate:"2020-01-01", portfolioDay:a}, {portfolioDay:a},
        {portfolioDate:"2020-01-02", portfolioDay:b}, {portfolioDay:b}, {portfolioDay:b}];
      const layout = portfolioMosaic(entries, width), first = layout.boxes[0], second = layout.boxes[2];
      return Math.abs(first.width - layout.base) < .01 && Math.abs(first.height - layout.base) < .01 &&
        Math.abs(second.width - layout.base) < .01 && Math.abs(first.top - second.top) < .01 &&
        Math.abs(second.left - 2 * (layout.base + 6)) < .01;
    }));
    const columnsAt = width => {
      const {base, gap} = portfolioMosaic([], width);
      return Math.floor((width + gap + .001) / (base + gap));
    };
    check("A nearly tile-wide remainder becomes a seventeenth photo column", (() => {
      const width = 2639, photos = Array.from({length:18}, () => ({}));
      const layout = portfolioMosaic(photos, width), last = layout.boxes[16], next = layout.boxes[17];
      return last.top === 0 && Math.abs(last.left + last.width - width) < .01 &&
        next.left === 0 && Math.abs(next.top - layout.base - layout.gap) < .01;
    })());
    check("A date at a tight row edge stays connected to its first photo", [360, 1280, 3840].every(width => {
      const a = {}, b = {}, columns = columnsAt(width);
      const entries = [{portfolioDate:"2020-01-01", portfolioDay:a},
        ...Array.from({length:columns - 2}, () => ({portfolioDay:a})),
        {portfolioDate:"2020-01-02", portfolioDay:b}, {portfolioDay:b}];
      const layout = portfolioMosaic(entries, width), date = layout.boxes.at(-2), photo = layout.boxes.at(-1);
      return tileNeighbors(date, photo, layout.gap) && mosaicHasConnectedDays(layout, entries);
    }));
    check("October 13 fills the last partial row after a long October 15", [8, 24].every(fullRows => {
      const width = 3840, columns = columnsAt(width);
      const counts = {"15":fullRows * columns + 4, "13":9, "11":10, "09":5, "01":79};
      const days = ["15", "13", "11", "09", "01"].map(date => {
        const day = {day:"2023-10-" + date};
        return [{portfolioDate:day.day, portfolioDay:day},
          ...Array.from({length:counts[date]}, () => ({portfolioDay:day}))];
      });
      const entries = days.flat(), layout = portfolioMosaic(entries, width);
      const start = days[0].length, tail = layout.boxes[start - 1];
      const october13 = layout.boxes.slice(start, start + days[1].length);
      return Math.abs(october13[0].left - tail.left - tail.width - layout.gap) < .01 &&
        october13.every(box => Math.abs(box.top - tail.top) < .01) && mosaicHasConnectedDays(layout, entries);
    }));
    check("A long ordinary day starting on the right uses the whole next row", (() => {
      const width = 3840, columns = columnsAt(width);
      const entries = [79, 5, 10, 9, 132].flatMap((count, i) => {
        const day = {day:"2023-10-" + ["01", "09", "11", "13", "15"][i]};
        return [{portfolioDate:day.day, portfolioDay:day}, ...Array.from({length:count}, () => ({portfolioDay:day}))];
      });
      const layout = portfolioMosaic(entries, width), pitch = layout.base + layout.gap;
      const positions = layout.boxes.map(b => Math.round(b.top / pitch) * columns + Math.round(b.left / pitch));
      return columns === 16 && positions.length === 240 && new Set(positions).size === 240 &&
        Math.round((layout.height + layout.gap) / pitch) === 15 && mosaicHasConnectedDays(layout, entries);
    })());
    const portfolioShape = lines => ({bottom:lines.length, boxes:lines.flatMap((line, top) =>
      [...line].flatMap((cell, left) => cell === "#" ? [{left, top, width:1, height:1}] : []))});
    check("September 10 shifts two 4x3 tiles left and fills eight cells in their start row", (() => {
      const {ordinary, landscape} = portfolioTileSizes;
      const group = {date:true, sizes:[ordinary, ordinary, ordinary, landscape, landscape,
        ...Array(8).fill(ordinary), landscape, ordinary, landscape, landscape, ...Array(15).fill(ordinary)]};
      const prior = portfolioShape(["#########...#####"]).boxes;
      const starts = portfolioDayOptions(group, prior, prior[0], 1, 17, false, true, {alignFeatured:true})
        .filter(({boxes}) => boxes[0].left === 9 && boxes[0].top === 0);
      const prefix = {top:0, edge:Array(17).fill(null), largest:0};
      const {boxes} = choosePortfolioPlacement(starts, prior, 1, 17, null, prefix);
      return boxes[3].left === 0 && boxes[4].left === 4 && boxes[3].top === 1 && boxes[4].top === 1 &&
        boxes.slice(5, 13).every((box, i) => box.top === 1 && box.left === 8 + i) &&
        portfolioDayIsConnected(boxes, 17);
    })());
    check("May 8 moves the preceding ordinary strip to the right of the 4x3 photo", (() => {
      const {ordinary, landscape} = portfolioTileSizes;
      const groups = [[59, 14], [38, 5]].map(([before, after]) => ({date:true,
        sizes:[...Array(before).fill(ordinary), landscape, ...Array(after).fill(ordinary)]}));
      const {cells, checkpoints} = portfolioPacking(groups, 17);
      const photo = cells[59];
      const bottomRow = photo.top + photo.height - 1;
      const covered = cells.filter(box => box.top <= bottomRow && bottomRow < box.top + box.height)
        .reduce((width, box) => width + box.width, 0);
      return photo.left === 0 && photo.top === 3 && covered === 17 &&
        cells.slice(51, 59).every((box, i) => box.left === 4 + i && box.top === photo.top) &&
        portfolioDayIsConnected(cells.slice(0, checkpoints[0].end), 17);
    })());
    check("A tile in a lower row blocks the large photo from passing the ordinary strip", (() => {
      const {ordinary, landscape} = portfolioTileSizes;
      const group = {date:true, sizes:[...Array(59).fill(ordinary), landscape, ...Array(14).fill(ordinary)]};
      const prior = [{left:7, top:4, ...ordinary}];
      const {boxes} = placePortfolioDay(group, {left:0, top:0, below:false}, prior, [0, 17], true, false, true);
      return boxes[59].left === 8 && boxes[59].top === 3 && portfolioDayIsConnected(boxes, 17);
    })());
    check("Equal-sized Portfolio tiles stack across ordinary photos when the row is wide enough", (() => {
      const {ordinary, landscape} = portfolioTileSizes;
      const groups = [{date:false, sizes:[landscape, ordinary, landscape, ...Array(10).fill(ordinary)]}];
      return [4, 9, 17].every(columns => {
        const packed = portfolioPacking(groups, columns, true);
        const [first, small, second] = packed.cells;
        return portfolioDayIsConnected(packed.cells, columns, true) && (columns < 8 ? first.top < second.top :
          first.top === second.top && second.left === first.left + first.width &&
          small.top === first.top && small.left === second.left + second.width);
      });
    })());
    check("A date beside a 4x3 photo fits at either edge with occupied cells under the date", (() => {
      const group = {date:true, sizes:[portfolioTileSizes.ordinary, portfolioTileSizes.landscape]};
      const prior = portfolioShape(["#.........", "##........", "##........"]);
      const options = portfolioDayOptions(group, prior.boxes, prior.boxes[0], prior.bottom, 10, true, true);
      return [1, 5].every(x => options.some(({boxes:[date, photo]}) =>
        date.left === x && date.top === 0 && photo.left === x + 1 && photo.top === 0));
    })());
    check("A long ordinary day can fill both sides of the July portrait and join below it", (() => {
      const cell = portfolioTileSizes.ordinary, hero = portfolioTileSizes.landscape;
      const groups = [Array(25).fill(cell), [cell, hero, cell, cell], Array(69).fill(cell)]
        .map(sizes => ({date:true, sizes}));
      const layout = portfolioPacking(groups, 17);
      return layout.bottom === 7 && layout.gaps <= 4;
    })());
    check("A large photo early in a long day does not leave a wide gap at the previous day's edge",
      [360, 1280, 2639, 3840].every(width => [true, false].every(showDates => {
        const columns = columnsAt(width);
        const [previous, current] = [{day:"2025-06-17"}, {day:"2025-06-16"}];
        const ordinary = (count, portfolioDay) => Array.from({length:count}, () => ({portfolioDay}));
        const dated = day => showDates ? [{portfolioDay:day, portfolioDate:day.day}] : [];
        const entries = [...dated(previous), ...ordinary(3 * columns - 4 - Number(showDates), previous),
          ...dated(current), ...ordinary(5, current), {portfolioDay:current, mark:"5", width:4000, height:3000},
          ...ordinary(84, current)];
        const layout = portfolioMosaic(entries, width, !showDates);
        const rows = Array(Math.round((layout.height + layout.gap) / layout.pitch)).fill(0);
        for (const box of layout.cells){
          for (let row = box.top; row < box.top + box.height; row++) rows[row] += box.width;
        }
        const interiorGaps = rows.slice(0, -1).reduce((sum, occupied) => sum + columns - occupied, 0);
        return rows.every(occupied => occupied <= columns) && interiorGaps <= 4 &&
          mosaicHasConnectedDays(layout, entries, showDates);
      })));
    check("A date fits a one-cell opening above its first large photo", (() => {
      const group = {date:true, sizes:[portfolioTileSizes.ordinary, portfolioTileSizes.landscape]};
      const prior = portfolioShape(["######", "#.####", "#.....", "#.....", "#....."]);
      const options = portfolioDayOptions(group, prior.boxes, prior.boxes[0], prior.bottom, 6, true, true);
      return options.some(({boxes:[date, photo]}) =>
        date.left === 1 && date.top === 1 && photo.left === 1 && photo.top === 2) &&
        options.every(({boxes}) => boxes.every(b => prior.boxes.every(p =>
          b.left + b.width <= p.left || p.left + p.width <= b.left ||
          b.top + b.height <= p.top || p.top + p.height <= b.top)));
    })());
    check("Portfolio keeps the shorter complete layout for mixed days", (() => {
      // The first fixture improves with exact footprints. The second is better with the original placements.
      return [
        {days:[[9, 16, 9], [2, 4, 3]], rows:3},
        {days:[[12, 4, 3], [4, 3, 4], [2, 4, 3]], rows:4}
      ].every(({days, rows}) => {
        const entries = days.flatMap(([count, width, height], i) => {
          const day = {day:"2023-05-0" + (i + 1)};
          return [{portfolioDate:day.day, portfolioDay:day}, {portfolioDay:day, mark:"5", width, height},
            ...Array.from({length:count - 1}, () => ({portfolioDay:day}))];
        });
        const layout = portfolioMosaic(entries, 3840);
        return Math.round((layout.height + layout.gap) / (layout.base + layout.gap)) === rows &&
          mosaicHasConnectedDays(layout, entries);
      });
    })());
    check("Equal-height Portfolio candidates favor empty cells at the end, then smaller interior gaps", (() => {
      const joined = portfolioShape(["##..##", "##..##", "######"]);
      const split = portfolioShape(["##.##.", "##.##.", "######"]);
      const atEnd = portfolioShape(["######", "######", "##...."]);
      const prefix = {top:0, edge:Array(6).fill(null), largest:0};
      const choose = options => choosePortfolioPlacement(options, [], 0, 6, null, prefix);
      return choose([joined, split]) === split && choose([split, atEnd]) === atEnd;
    })());
    check("A mosaic without dates can use a corner connection when it leaves smaller interior gaps", (() => {
      const {ordinary, portrait} = portfolioTileSizes;
      const groups = [[portrait, ordinary], [ordinary], Array(6).fill(ordinary), [ordinary]]
        .map(sizes => ({date:false, sizes}));
      const baseline = portfolioPacking(groups, 16), packed = portfolioPacking(groups, 16, true);
      return baseline.cornerDays === 0 && packed.cornerDays > 0 &&
        packed.bottom === baseline.bottom && comparePortfolioLayouts(packed, baseline, 16) < 0;
    })());
    check("Repacking adjacent days without dates can remove a row and fill interior gaps", (() => {
      const {ordinary, portrait, wide, square} = portfolioTileSizes;
      const groups = [[wide, portrait, 3], [wide, 13], [wide, wide, 7], [square, square, 5]]
        .map(description => ({date:false, sizes:[...description.slice(0, -1), ...Array(description.at(-1)).fill(ordinary)]}));
      const baseline = portfolioPacking(groups, 16), packed = portfolioPacking(groups, 16, true);
      const cornersOnly = [false, true].map(exact => packPortfolioDays(groups, 16, exact, {corners:true}));
      return baseline.bottom === 8 && packed.bottom === 7 && packed.gaps === 3 &&
        cornersOnly.every(candidate => comparePortfolioLayouts(packed, candidate, 16) < 0);
    })());
    check("A gap crossing a fixed row boundary is measured independently for each candidate", (() => {
      const {boxes} = portfolioShape(["#.##.#", "#.##.#", "#....#", "##..##"]);
      const prefix = portfolioGapFrontier(boxes, 6, {top:0, edge:Array(6).fill(null), largest:0}, 2);
      const joined = portfolioGapFrontier(boxes, 6, prefix, 4);
      const other = portfolioShape(["######", "######", "#.##.#", "######"]);
      return joined.largest === 10 && portfolioGapFrontier(other.boxes, 6, prefix, 4).largest === 3;
    })());
    const samePacking = (a, b) => a.bottom === b.bottom && a.gaps === b.gaps && a.cornerDays === b.cornerDays &&
      JSON.stringify(a.cells) === JSON.stringify(b.cells);
    for (const hideDates of [false, true]){
      const {ordinary, portrait, landscape, wide, square} = portfolioTileSizes;
      const featured = [portrait, landscape, wide, square];
      const fixture = Array.from({length:64}, (_, i) => {
        const sizes = Array.from({length:3 + i * 7 % 13}, (_, j) =>
          (i + j * 9) % 17 < 2 ? featured[(i + j) % 4] : ordinary);
        return {date:!hideDates, sizes:hideDates ? sizes : [ordinary, ...sizes]};
      });
      const mode = hideDates ? "without dates" : "with dates";
      const variants = new Map(), days = [], originalPack = packPortfolioDays;
      let visited = 0, winner, same = true, earlierChange = false;
      packPortfolioDays = (groups, columns, exact, options, saved, from = 0) => {
        visited += groups.length - from;
        return originalPack(groups, columns, exact, options, saved, from);
      };
      try {
        for (let i = 0; i < fixture.length; i += 8){
          const preceding = winner?.cells[3];
          days.push(...fixture.slice(i, i + 8));
          const next = portfolioPacking(days, 8, hideDates, variants, Math.max(0, i - 1));
          if (winner && winner !== next && JSON.stringify(next.cells[3]) !== JSON.stringify(preceding)) earlierChange = true;
          winner = next;
        }
      } finally { packPortfolioDays = originalPack; }
      check(`Portfolio paging ${mode} visits at most nine days per cached variant and page`,
        visited <= 5 * (8 + 7 * 9));
      if (!hideDates) check("Appending a page can switch to a different layout in the first day", earlierChange);
      const fresh = portfolioPacking(days, 8, hideDates);
      same &&= samePacking(winner, fresh);
      // Edit an early aspect ratio, remove a middle day and then drop the tail.
      for (const [index, remove, ...added] of [[5, 1, {date:!hideDates, sizes:[ordinary, wide]}],
          [27, 1], [56, 7]]){
        days.splice(index, remove, ...added);
        winner = portfolioPacking(days, 8, hideDates, variants, index - 1);
        same &&= samePacking(winner, portfolioPacking(days, 8, hideDates));
      }
      check(`Incremental packing matches a full calculation ${mode} after paging, edits and removals`, same);
    }
    check("Extending the mosaic retains earlier filler bands and refreshes its former last band", (() => {
      const grid = portfolioGrid(760), {columns} = grid;
      const cells = Array.from({length:columns * 25 - 2}, (_, i) =>
        ({left:i % columns, top:Math.floor(i / columns), width:1, height:1}));
      const stream = {...grid, rows:[], boxes:[], cells:[]};
      projectPortfolioCells(stream, {cells, bottom:25}, 0);
      const firstFillers = stream.rows[0].fillers = [];
      const prefixBox = stream.boxes[0];
      stream.rows.at(-1).fillers = [];
      const from = cells.length;
      cells.push({left:0, top:25, width:3, height:4});
      projectPortfolioCells(stream, {cells, bottom:32}, from);
      const full = {...grid, rows:[], boxes:[], cells:[]};
      projectPortfolioCells(full, {cells, bottom:32}, 0);
      return stream.rows[0].fillers === firstFillers && stream.boxes[0] === prefixBox &&
        stream.rows.at(-1).fillers === undefined && stream.rows.every((row, i) =>
          row.top === full.rows[i].top && row.height === full.rows[i].height &&
          JSON.stringify(row.indices) === JSON.stringify(full.rows[i].indices));
    })());
    check("July 29 shifts its last row right to let July 30 use the open cells", [0, 4].every(fullRows => {
      const width = 3840, columns = columnsAt(width);
      const dates = ["07-27", "07-29", "07-30", "08-20", "08-21"];
      const counts = [fullRows * columns + 5, 15, 15, 15, 10];
      const days = dates.map((date, i) => {
        const day = {day:"2023-" + date};
        return [{portfolioDate:day.day, portfolioDay:day},
          ...Array.from({length:counts[i]}, (_, j) => i === 4 && !j
            ? {portfolioDay:day, mark:"5", width:1600, height:900} : {portfolioDay:day})];
      });
      const entries = days.flat(), layout = portfolioMosaic(entries, width), pitch = layout.base + layout.gap;
      const july29 = layout.boxes.slice(days[0].length, days[0].length + days[1].length);
      const july30 = layout.boxes.slice(days[0].length + days[1].length, days[0].length + days[1].length + days[2].length);
      const sharedTop = july29.at(-1).top;
      const tail = july29.filter(box => box.top === sharedTop), start = july30.filter(box => box.top === sharedTop);
      return tail.length === 6 && start.length === columns - tail.length &&
        Math.abs(tail[0].left - start.length * pitch) < .01 && Math.abs(start[0].left) < .01 &&
        Math.abs(layout.height + layout.gap - (fullRows + 5) * pitch) < .01 &&
        mosaicHasConnectedDays(layout, entries);
    }));
    check("Days with 15 photos fill space beside each other's large photos", [2639, 3840].every(width => {
      const days = Array.from({length:5}, (_, i) => {
        const day = {day:"2023-05-0" + (i + 4)};
        return [{portfolioDate:day.day, portfolioDay:day}, {portfolioDay:day, mark:"5", width:i % 3 ? 4500 : 4000, height:3000},
          ...Array.from({length:14}, () => ({portfolioDay:day}))];
      });
      const entries = days.flat(), layout = portfolioMosaic(entries, width);
      const separateHeight = days.reduce((sum, day) => sum + portfolioMosaic(day, width).height, 0);
      const nextStart = layout.boxes[days[0].length];
      return layout.height < .75 * separateHeight && nextStart.top < layout.boxes[1].top + layout.boxes[1].height &&
        mosaicHasConnectedDays(layout, entries);
    }));
    check("Short days around a large portrait stay connected in either date order", ["asc", "desc"].every(order => {
      const dates = ["11-01", "11-04", "11-08", "11-14", "11-18", "11-19", "11-28", "12-07", "12-09", "12-16", "12-24"];
      const days = [13, 3, 2, 14, 4, 14, 1, 2, 1, 10, 15].map((count, i) => ({day:"2009-" + dates[i], count, large:i === 3}));
      if (order === "desc") days.reverse();
      const entries = days.flatMap(day => [{portfolioDate:day.day, portfolioDay:day},
        ...Array.from({length:day.count}, (_, i) => day.large && !i
          ? {portfolioDay:day, mark:"great", width:3000, height:4000} : {portfolioDay:day})]);
      return [360, 1280, 2639, 3840].every(width => mosaicHasConnectedDays(portfolioMosaic(entries, width), entries));
    }));
    check("Every loaded day has one square date marker", photoTimeline.days.every(day => {
      const date = photoTimeline.portfolioStream.dayStarts.get(day.day);
      return date && Math.abs(date.width - normalSize) < .01 && Math.abs(date.height - normalSize) < .01;
    }));
    check("Portfolio virtualizes a large day's photo nodes", row.photoNodes.size < portfolioDay.total / 2);
    const featuredIndex = portfolioDay.allItems.findIndex(portfolioFeatured);
    const featured = portfolioDay.allItems[featuredIndex];
    await openTimelinePhoto(portfolioDay, featured.id);
    check("Portfolio card navigation follows capture order", inPortfolioOrder(state.deck));
    // Thumbnail proportions can relayout the mosaic independently of the comment.
    await revealDay(portfolioDay);
    await wait(() => thumbsIdle() && !photoTimeline.frame && !photoTimeline.layoutFrame,
      "Portfolio mosaic settled before saving the comment");
    const mosaicHeight = $("timelineStage").style.height;
    const note = ('Portfolio <b> & "text" ' + "A long caption wraps over the image. ".repeat(5)).trim();
    saveComment(state.shown, note);
    await wait(() => featured.comment === note, "Portfolio comment saved");
    await settled(); closeDetail(); row = await revealDay(portfolioDay);
    const featuredTile = row.portfolioNodes.get(featuredIndex), caption = featuredTile.querySelector(".portfolio-caption");
    const imageRect = featuredTile.firstElementChild.getBoundingClientRect(), captionRect = caption.getBoundingClientRect();
    check("Featured comments overlay the image bottom as plain text without extending the mosaic", caption.textContent === note &&
      !caption.querySelector("b") && captionRect.height > 0 && captionRect.top >= imageRect.top - 1 &&
      Math.abs(captionRect.bottom - imageRect.bottom) < 1 && caption.scrollHeight <= caption.clientHeight + 1 &&
      Math.abs(featuredTile.getBoundingClientRect().height - imageRect.height) < 1 && $("timelineStage").style.height === mosaicHeight);
    scrollTo(0, document.documentElement.scrollHeight); schedulePhotoTimeline();
    await wait(() => !featuredTile.isConnected, "featured tile scrolled out of range");
    await revealDay(portfolioDay);
    await wait(() => photoTimeline.mounted.get(portfolioDay.day)?.portfolioNodes.get(featuredIndex)?.querySelector(".portfolio-caption").textContent === note,
      "saved caption on remounted featured tile");
    change("portfolioShowBigPics", false);
    const compactStream = photoTimeline.portfolioStream;
    const compactButton = () => photoTimeline.mounted.get(portfolioDay.day)?.photoNodes.get(featuredIndex);
    const compactBox = compactStream.photos.get(featured.id);
    const compactStageTop = $("timelineStage").getBoundingClientRect().top + scrollY;
    scrollTo(0, compactStageTop + compactBox.top);
    schedulePhotoTimeline();
    await wait(() => !photoTimeline.frame && compactButton(), "featured tile mounted in the uniform grid");
    row = photoTimeline.mounted.get(portfolioDay.day);
    const fillsRows = ({cells, entries, columns, height, pitch, gap}) => cells.length === entries.length &&
      cells.every((cell, i) => cell.width === 1 && cell.height === 1 &&
        cell.left === i % columns && cell.top === Math.floor(i / columns)) &&
      height === (cells.length ? Math.ceil(cells.length / columns) * pitch - gap : 0);
    check("Turning off Show big pics fills rows in capture order across days without fillers",
      fillsRows(compactStream) && compactStream.dayStarts.size > 1 && !$("portfolioFillers") &&
      compactStream.variants.size === 0 && inPortfolioOrder(portfolioDay.allItems));
    check("The uniform grid shows ratings on the photos",
      [...row.photoNodes.values()].every(button => {
        const rating = effRating(photos.get(Number(button.dataset.pid)));
        const badge = button.querySelector(".timeline-badge");
        const expected = !rating ? "" : rating === "great" ? "5+" : rating === "bad" ? "✗ bad" : "★".repeat(+rating);
        return badge.textContent === expected && !!badge.getClientRects().length === !!rating;
      }));
    check("The uniform grid uses small previews and omits comments from tiles and tooltips",
      [...row.photoNodes.values()].every(button => button.thumbJob.size === 200 &&
        button.querySelector(".portfolio-caption").hidden && !button.dataset.photoTooltip.includes("\nComment: ")));
    await openTimelinePhoto(portfolioDay, featured.id);
    check("The uniform grid preserves the editable comment and capture-order navigation in the card",
      $("detail").querySelector(".notebox textarea").value === note && inPortfolioOrder(state.deck));
    closeDetail();
    change("portfolioShowDates", false);
    const compactWithoutDates = photoTimeline.portfolioStream;
    check("Hiding dates in the uniform grid closes their cells", fillsRows(compactWithoutDates) &&
      !compactWithoutDates.entries.some(entry => entry.portfolioDate) && !hasDateTiles() && !$("portfolioFillers") &&
      [...compactWithoutDates.photos.keys()].join() === [...compactStream.photos.keys()].join());
    change("portfolioShowDates", true);
    change("portfolioShowBigPics", true);
    row = await revealDay(portfolioDay);
    await wait(() => compactButton(), "featured tile remounted after restoring large photos");
    const restoredFeatured = compactButton();
    check("Turning on Show big pics restores large tiles and captions", restoredFeatured?.thumbJob.size === 800 &&
      restoredFeatured.querySelector(".timeline-badge").hidden &&
      restoredFeatured.querySelector(".portfolio-caption").textContent === note &&
      photoTimeline.portfolioStream.photos.get(featured.id).width > photoTimeline.portfolioStream.base);
    const ordinaryPhoto = portfolioDay.allItems.find(it => !portfolioFeatured(it));
    await openTimelinePhoto(portfolioDay, ordinaryPhoto.id); saveComment(state.shown, "Hidden ordinary comment");
    await wait(() => ordinaryPhoto.comment === "Hidden ordinary comment", "ordinary comment saved"); closeDetail();
    const ordinaryIndex = portfolioDay.allItems.indexOf(ordinaryPhoto);
    const stageTop = $("timelineStage").getBoundingClientRect().top + scrollY;
    scrollTo(0, stageTop + portfolioDay.portfolioLayout.boxes[ordinaryIndex].top);
    schedulePhotoTimeline();
    await wait(() => photoTimeline.mounted.get(portfolioDay.day)?.portfolioNodes.has(ordinaryIndex), "ordinary Portfolio tile mounted");
    row = photoTimeline.mounted.get(portfolioDay.day);
    check("Other photos never display comment captions", row.portfolioNodes.get(ordinaryIndex).querySelector(".portfolio-caption").hidden);
    await openTimelinePhoto(portfolioDay, ordinaryPhoto.id);
    const orderBeforePromotion = ids(portfolioDay.allItems).join();
    const widthBeforePromotion = portfolioDay.portfolioLayout.boxes[ordinaryIndex].width;
    $("detail").querySelector(".rate .great").click();
    await wait(() => state.shown.mark === "great" && !photoTimeline.updating.size, "Portfolio promotion"); await settled();
    check("Promoting a Portfolio photo enlarges its tile and preserves capture order",
      portfolioDay.portfolioLayout.boxes[ordinaryIndex].width > widthBeforePromotion &&
      ids(portfolioDay.allItems).join() === orderBeforePromotion && ids(state.deck).join() === orderBeforePromotion);
    closeDetail();
    await revealDay(portfolioDay); await settled();
    await wait(() => thumbsIdle() && !photoTimeline.layoutFrame, "steady Portfolio after scrolling to the day");
    row = photoTimeline.mounted.get(portfolioDay.day);
    const orderedTiles = [...row.children];
    const logicalOrder = row.orderedIndices;
    const focusedTile = [...row.photoNodes.values()][0];
    focusedTile.focus({preventScroll:true});
    const portfolioWork = countSteadyRenderWork(".portfolio-tile,.portfolio-date-tile");
    check("Steady Portfolio keeps its geometry, order and keyboard focus",
      portfolioWork.styles === 0 && portfolioWork.stage === 2 && portfolioWork.lateReads === 0 &&
      row.orderedIndices === logicalOrder && document.activeElement === focusedTile &&
      row.children.length === orderedTiles.length &&
      [...row.children].every((tile, i) => tile === orderedTiles[i] && +tile.dataset.streamIndex === logicalOrder[i]));
    check("Portfolio footer follows the computed height of the scene",
      Math.abs($("timelineFooter").getBoundingClientRect().top - $("timelineStage").getBoundingClientRect().top -
        photoTimeline.portfolioStream.height) < .05);

    change("timelineLimit", true); await settled();
    const portfolioPreview = photoTimeline.days.find(day => day.day === "2020-01-03");
    row = await revealDay(portfolioPreview); await settled();
    check("Portfolio shows exactly fifteen photos plus a separate date tile", portfolioPreview.items.length === 15 &&
      portfolioPreview.portfolioLayout.boxes.length === 15 &&
      photoTimeline.portfolioStream.entries.filter(it => it.portfolioDay === portfolioPreview).length === 16 &&
      $("timelineLimitLabel").textContent === "15 per day");
    const originalFifteen = portfolioPreview.candidates.slice(0, 15).map(it => it.id);
    check("The exact fifteen retain highlight priority and client order", originalFifteen.every(id => portfolioPreview.items.some(it => it.id === id)) &&
      inPortfolioOrder(portfolioPreview.items));
    await openTimelinePhoto(portfolioPreview, portfolioPreview.items[0].id);
    const previewStage = $("timelineStage"), previousWidth = previewStage.clientWidth;
    const outlineColor = photoTimeline.portfolioStream.regions.get(portfolioPreview).color;
    const startStream = photoTimeline.portfolioStream, startCells = startStream.cells.slice();
    const nextWidth = [previousWidth - 1, previousWidth + 1].find(width => columnsAt(width) === startStream.columns);
    const originalPack = packPortfolioDays;
    let resizePacks = 0, resizeLayouts = 0;
    const originalLayout = layoutPortfolioStream;
    packPortfolioDays = (...args) => { resizePacks++; return originalPack(...args); };
    layoutPortfolioStream = (...args) => { resizeLayouts++; return originalLayout(...args); };
    try {
      previewStage.style.width = nextWidth + "px";
      for (let i = 0; i < 5; i++) window.dispatchEvent(new Event("resize"));
      check("A burst of resize events defers the Portfolio layout", resizeLayouts === 0);
      await wait(() => photoTimeline.portfolioStream.width === nextWidth && !photoTimeline.resizeTimer, "same-column resize");
      check("One same-column resize updates pixel geometry without packing or rebuilding the deck", resizeLayouts === 1 &&
        resizePacks === 0 && startCells.every((cell, i) => startStream.cells[i] === cell) && state.deck === portfolioPreview.items);
    } finally {
      packPortfolioDays = originalPack;
      layoutPortfolioStream = originalLayout;
    }
    previewStage.style.width = Math.floor(previousWidth * .7) + "px"; layoutPhotoTimeline(); await settled();
    check("The resized Portfolio still reaches the right edge", rightEdgeFilled());
    check("Resizing recalculates the shared mosaic and keeps exactly fifteen", photoTimeline.portfolioStream.width < previousWidth &&
      portfolioPreview.items.length === 15 && photoTimeline.portfolioStream.rows.every(line => {
        return line.indices.every(i => {
          const box = photoTimeline.portfolioStream.boxes[i];
          return box.left + box.width <= previewStage.clientWidth + .01;
        });
      }) && originalFifteen.every(id => portfolioPreview.items.some(it => it.id === id)) &&
      photoTimeline.portfolioStream.regions.get(portfolioPreview).color === outlineColor);
    check("Resizing also updates the open photo's navigation selection", state.deck === portfolioPreview.items && inPortfolioOrder(state.deck));
    previewStage.style.width = ""; layoutPhotoTimeline(); await settled();
    closeDetail();
    const smallDay = photoTimeline.days.find(day => day.total < 15);
    check("Short days show every available photo", smallDay && smallDay.items.length === smallDay.total);
    check("Portfolio contains no Show all, Analyse day or tag buttons", !$("timelineStage").querySelector(
      ".timeline-toggle-all,.timeline-add-tags,.timeline-remove-tags,.timeline-date,.timeline-actions"));
    change("timelineLimit", false); await settled();
    const unlimitedPortfolio = photoTimeline.days.find(day => day.day === "2020-01-03");
    await revealDay(unlimitedPortfolio); await settled();
    check("Disabling the limit automatically loads every Portfolio photo", unlimitedPortfolio.allNext === null &&
      unlimitedPortfolio.allItems.length === unlimitedPortfolio.total && inPortfolioOrder(unlimitedPortfolio.allItems));
    change("timelineRating", "good"); change("timelineUnrated", false); await settled();
    for (const day of photoTimeline.days){
      await revealDay(day);
      await wait(() => day.allNext === null, "full rated Portfolio day");
    }
    await settled();
    const ratedStream = photoTimeline.portfolioStream;
    check("Good only without unrated keeps days and their date tiles in visual order", photoTimeline.days.length > 1 &&
      ratedStream.entries.every(it => it.portfolioDate || ["great", "5", "4"].includes(effRating(it.photo))) &&
      mosaicHasConnectedDays(ratedStream, ratedStream.entries) && photoTimeline.days.every((day, i, days) =>
        inPortfolioOrder(day.allItems) && (!i || day.day < days[i - 1].day)));
    check("Portfolio tiles use the same records as full days and cards", ratedStream.entries.every(entry =>
      entry.portfolioDate || entry.photo === photos.get(entry.id) && entry.photo === entry.portfolioDay.allById.get(entry.id)));
    change("timelineLimit", true); await settled();
    const restoredPreview = photoTimeline.days.find(day => day.day === "2020-01-03");
    change("timelineView", "timeline"); await settled();
    row = await revealDay(restoredPreview);
    check("Switching back restores Timeline sorting, badges, day controls and exact limit", restoredPreview.items.length === 15 &&
      inCaptureOrder(restoredPreview.items) && row.querySelector(".timeline-badge") && row.querySelector(".timeline-toggle-all") &&
      row.querySelector(".timeline-add-tags") && !row.querySelector(".portfolio-tile") && !$("portfolioFillers") && !$("portfolioOutlines"));
    row.querySelector(".timeline-toggle-all").click(); await settled();
    change("timelineView", "portfolio"); await settled();
    check("Portfolio's limit overrides a manually expanded Timeline day", !restoredPreview.expanded &&
      timelineItems(restoredPreview).length === 15 && !$("timelineStage").querySelector(".timeline-toggle-all"));
    change("timelineView", "timeline"); await settled();
    check("Returning to Timeline restores its previous expansion", restoredPreview.expanded);
    check("Portfolio introduced no horizontal overflow", document.documentElement.scrollWidth <= innerWidth + 1);

    $("timelineTagsClear").click(); change("timelineRating", "great"); change("timelineUnrated", false);
    change("timelineLimit", true); await settled();
    selectTimelineTag("kids", true); await settled();
    await field("year"); await chooseOption("2020");
    day = photoTimeline.days.find(day => day.day === "2020-01-03"); row = await revealDay(day);
    row.querySelector(".timeline-date .tool").click();
    await wait(() => state.page === "statistics", "Analyse day");
    check("Analyse day opens only the whole-day Statistics filter", JSON.stringify(state.filters) === JSON.stringify({day:[day.day]}));
    history.back(); await wait(() => state.page === "timeline", "Back to Timeline");
    check("Back retains current in-memory Timeline options", photoTimeline.ratingMode === "great" &&
      !photoTimeline.includeUnrated && photoTimeline.limitDaily && photoTimeline.tags[0] === "kids" &&
      photoTimeline.extraType === "year" && photoTimeline.extraValue === "2020");

    const pageFixture = Array.from({length:16}, (_, i) => {
      const day = "2020-06-" + String(16 - i).padStart(2, "0");
      const items = Array.from({length:15}, (_, j) => ({id:20000 + 15 * i + j, filename:`${i}-${j}.jpg`, ext:"jpg",
        taken:`${day} 12:00:${String(j).padStart(2, "0")}`, mark:"great", width:1600, height:900,
        sharp_center_l:"very sharp", sharp_edge_l:"soft", color_hex:"#836147", tags:"kids"}));
      return {day, items, highlight_ids:ids(items), total:items.length};
    });
    const fetchBeforePageFixture = window.fetch;
    let releasePage, requestedPage = false;
    const pageGate = new Promise(resolve => { releasePage = resolve; });
    window.fetch = async (input, options) => {
      const url = new URL(input, location.href);
      if (url.pathname !== "/api/timeline/photos") return fetchBeforePageFixture.call(window, input, options);
      const offset = url.searchParams.has("cursor") ? 8 : 0;
      if (offset){ requestedPage = true; await pageGate; }
      const days = url.searchParams.has("day") ? [] : pageFixture.slice(offset, offset + 8);
      return Response.json({days, next:offset || !days.length ? null : days.at(-1).day});
    };
    try {
      change("timelineView", "portfolio"); resetPhotoTimeline(false); await settled();
      const stream = photoTimeline.portfolioStream;
      scrollTo(0, document.documentElement.scrollHeight - innerHeight); schedulePhotoTimeline();
      await wait(() => requestedPage, "Portfolio requests a second page at the footer");
      const anchor = timelinePosition();
      releasePage(); await settled();
      const anchorBox = stream.photos.get(anchor.photoId) || stream.dayStarts.get(anchor.day);
      const scrollPoint = anchorBox && anchorBox.top + Math.min(anchor.within, anchorBox.height - 1);
      check("Scrolling to the footer appends a page and keeps the Portfolio scroll anchor", photoTimeline.ended &&
        photoTimeline.portfolioStream === stream && photoTimeline.days.length === 16 && anchor.within >= 0 &&
        Math.abs($("timelineStage").getBoundingClientRect().top + scrollPoint) <= 1);

      const revised = stream.entries.find(entry => entry.photo).photo;
      const oldBox = stream.photos.get(revised.id);
      applyPhotoChanges(revised, {sharp_edge_l:"sharp"}); await settled();
      const newBox = stream.photos.get(revised.id), size = portfolioTileSize(revised);
      check("Late photo metadata updates the cached Portfolio tile size", oldBox !== newBox &&
        Math.round((newBox.width + stream.gap) / stream.pitch) === size.width &&
        Math.round((newBox.height + stream.gap) / stream.pitch) === size.height);

      const removed = pageFixture[4], oldPhoto = removed.items[0].id;
      await refreshTimelineDay(removed.day); await settled();
      const full = portfolioMosaic(stream.entries, stream.width);
      check("Removing a day in Portfolio updates its maps, virtual bands and positions", !stream.photos.has(oldPhoto) &&
        !stream.dayStarts.has(removed.day) && !photoTimeline.dayIndices.has(removed.day) &&
        stream.dayStarts.size === 15 && stream.photos.size === 225 && stream.height === full.height &&
        stream.rows.length === full.rows.length && JSON.stringify(stream.boxes) === JSON.stringify(full.boxes) && stream.rows.every((band, i) =>
          JSON.stringify(band.indices) === JSON.stringify(full.rows[i].indices)));

      const ratiosDay = photoTimeline.days[0];
      const [rotating, wide, obsolete] = ratiosDay.allItems.slice(0, 3);
      const applyAspectRatio = portfolioThumbnailLoaded;
      const realScroll = window.scrollTo.bind(window);
      const nextFrame = () => new Promise(requestAnimationFrame);
      try {
        portfolioThumbnailLoaded = () => {};
        for (const photo of [rotating, wide, obsolete]){
          photoTimeline.sourceRatios.delete(photo.id);
          applyPhotoChanges(photo, {width:2400, height:1600, sharp_edge_l:"sharp"});
        }
        await settled();
        const previous = [rotating, wide, obsolete].map(photo => stream.photos.get(photo.id));
        const thirdDay = photoTimeline.days[2];
        const top = $("timelineStage").getBoundingClientRect().top + scrollY + stream.dayStarts.get(thirdDay.day).top;
        realScroll(0, top + 9);
        await wait(() => thumbScrollTimer && !photoTimeline.frame, "scrolling over the later Portfolio day");
        const arrange = layoutPortfolioStream;
        let layouts = 0, scrolls = 0;
        layoutPortfolioStream = (...args) => { layouts++; return arrange(...args); };
        window.scrollTo = (x, y) => { scrolls++; realScroll(x, y); };
        try {
          const portrait = {naturalWidth:400, naturalHeight:800};
          const landscape = {naturalWidth:800, naturalHeight:450};
          applyAspectRatio(rotating, landscape, ratiosDay);
          await nextFrame(); await nextFrame();
          realScroll(0, scrollY + 9);
          await wait(() => thumbScrollTimer && !photoTimeline.frame, "continued Portfolio scrolling");
          applyAspectRatio(rotating, portrait, ratiosDay);
          applyAspectRatio(wide, landscape, ratiosDay);
          applyAspectRatio(obsolete, portrait, ratiosDay);
          check("Late thumbnails leave the running Portfolio scroll and tile sizes intact",
            layouts === 0 && scrolls === 0 && photoTimeline.pendingRatios.size === 3 &&
            previous.every((box, i) => box === stream.photos.get([rotating, wide, obsolete][i].id)));
          applyPhotoChanges(obsolete, {thumb_version:"replacement"});
          check("A new thumbnail version discards the pending aspect ratio of its predecessor",
            !photoTimeline.pendingRatios.has(obsolete.id) && !photoTimeline.sourceRatios.has(obsolete.id));

          const anchor = portfolioThumbnailAnchor();
          check("Thumbnail adjustments anchor a visible photo below the sticky Portfolio tools",
            !!anchor && anchor.screenY >= $("timelineTools").getBoundingClientRect().bottom - .01 &&
            anchor.screenY < innerHeight && !!$("timelineStage").querySelector(`.timeline-photo[data-pid="${anchor.photoId}"]`));
          await wait(() => !photoTimeline.pendingRatios.size && !photoTimeline.layoutFrame, "pending Portfolio ratios applied");
          check("Scrolling settles into a single layout with the latest valid aspect ratios",
            layouts === 1 && scrolls <= 1 && portfolioTileSize(rotating) === portfolioTileSizes.portrait &&
            portfolioTileSize(wide) === portfolioTileSizes.wide && stream.photos.get(obsolete.id) &&
            portfolioTileSize(obsolete) === portfolioTileSizes.landscape &&
            tileSpans(stream, stream.photos.get(rotating.id), 3, 4) && tileSpans(stream, stream.photos.get(wide.id), 4, 2));
          const box = stream.photos.get(anchor.photoId);
          const observedY = $("timelineStage").getBoundingClientRect().top + box.top + Math.min(anchor.within, box.height - 1);
          check("The anchor point remains at the same screen height after repacking", Math.abs(observedY - anchor.screenY) <= 1);
        } finally {
          layoutPortfolioStream = arrange;
          window.scrollTo = realScroll;
        }
      } finally { portfolioThumbnailLoaded = applyAspectRatio; }

      const requeueMountedTiles = () => {
        const tiles = [...$("timelineStage").querySelectorAll("[data-thumb-pid]")];
        for (const button of tiles){
          const {size, virtualized, valid, loaded} = button.thumbJob;
          queueThumb(button, photos.get(Number(button.dataset.thumbPid)), size, {virtualized, valid, loaded});
        }
        return tiles;
      };
      const beforeScroll = requeueMountedTiles();
      scrollTo(0, 0); renderPhotoTimeline();
      const scrolledAway = beforeScroll.filter(button => !button.isConnected);
      check("An abrupt Portfolio scroll releases unmounted thumbnails synchronously",
        scrolledAway.length > 0 && scrolledAway.every(button => !thumbQueue.has(button)));

      const beforeView = requeueMountedTiles();
      window.dispatchEvent(new Event("scroll"));
      portfolioThumbnailLoaded(rotating, {naturalWidth:800, naturalHeight:500}, ratiosDay);
      const ratioPendingAtViewChange = photoTimeline.pendingRatios.has(rotating.id);
      change("timelineView", "timeline");
      check("A view change releases queued thumbnails in the old stage",
        beforeView.length > 0 && beforeView.every(button => !button.isConnected && !thumbQueue.has(button)));
      check("Switching views drops pending Portfolio aspect-ratio adjustments",
        ratioPendingAtViewChange && !photoTimeline.pendingRatios.size);
      const beforeReset = requeueMountedTiles();
      resetPhotoTimeline(false);
      check("Resetting filters releases every queued thumbnail in the replaced stage",
        beforeReset.length > 0 && beforeReset.every(button => !button.isConnected && !thumbQueue.has(button)));
      await settled();
      const firstTimelinePage = photoTimeline.days.length;
      scrollTo(0, document.documentElement.scrollHeight); renderPhotoTimeline();
      await wait(() => photoTimeline.ended && !photoTimeline.loading, "Timeline appends a page at the footer");
      check("Timeline requests and appends the next page at the computed footer",
        firstTimelinePage === 8 && photoTimeline.days.length === 16);
      const beforeExit = requeueMountedTiles();
      navigatePage("directories");
      check("Leaving Timeline releases thumbnails from its unmounted days",
        beforeExit.length > 0 && beforeExit.every(button => !button.isConnected && !thumbQueue.has(button)));
    } finally {
      releasePage(); window.fetch = fetchBeforePageFixture;
    }

    navigatePage("directories");
    await wait(() => !activeThumbs.size && !activeDetailThumb, "idle thumbnail slots");
    const sample = document.createElement("section");
    sample.style.cssText = "position:absolute;top:0;left:0;width:100%;height:2600px";
    document.body.append(sample); scrollTo(0, 0);
    const photoFor = (id, version) => ({id, thumb_version:version, filename:id + ".jpg", ext:"jpg",
      size:1000, width:80, height:80, taken:"2020-01-01 12:00:00"});
    const sampleTile = (photo, top, options) => {
      const el = document.createElement("button"); el.className = "timeline-photo";
      el.style.cssText = "position:absolute;left:5px;width:48px;height:48px;top:" + top + "px";
      sample.append(el); queueThumb(el, photo, 200, options);
      return el;
    };
    const queueState = (release = "") => fetch("/__thumbnail_queue_state?release=" + release).then(r => r.json());
    const requested = (report, id, size) => report.requests.some(([pid, s]) => pid === id && (!size || s === size));
    const waitRequest = async (id, size) => {
      for (let i = 0; i < 150; i++){
        const report = await queueState();
        if (requested(report, id, size)) return report;
        await delay(20);
      }
      throw new Error("Timed out waiting for thumbnail " + id + "/" + (size || ""));
    };
    const previewImage = () => $("detail").querySelector("img");
    const previewError = () => $("detail").querySelector(".preview-error");
    const dpr = Object.getOwnPropertyDescriptor(window, "devicePixelRatio");
    try {
      const buffered = sampleTile(photoFor(5003), 1610);
      const nextVisible = sampleTile(photoFor(5004), 1110);
      const discarded = sampleTile(photoFor(5005), 1130);
      sampleTile(photoFor(5001), 120);
      sampleTile(photoFor(5002), 200);
      const alreadyVisible = sampleTile(photoFor(5006), 830);
      await waitRequest(5001); const started = await waitRequest(5002);
      check("Two visible thumbnails start while earlier buffered tiles wait", activeThumbs.size === 2 &&
        started.active === 2 && started.requests.map(([id]) => id).sort().join() === "5001,5002");

      const queueSample = document.createElement("div");
      queueSample.style.cssText = "position:absolute;top:4000px";
      sample.append(queueSample);
      const tiles = Array.from({length:128}, (_, i) => {
        const button = document.createElement("button"); button.textContent = "Photo";
        queueSample.append(button); queueThumb(button, photoFor(8000 + i), 200);
        return button;
      });
      await wait(() => thumbQueue.get(tiles.at(-1))?.priority === 0 && thumbQueue.get(tiles.at(-1))?.near === false,
        "offscreen thumbnail queue measured");
      const jobs = tiles.map(button => thumbQueue.get(button));
      const originalKeys = thumbQueue.keys;
      let scans = 0;
      thumbQueue.keys = function(){ scans++; return originalKeys.call(this); };
      try {
        for (let i = 0; i < 12; i++){
          $("timelineStatus").textContent = "Testing status " + i;
          queueSample.insertBefore(queueSample.lastElementChild, queueSample.firstElementChild);
          await delay(0);
        }
        check("Status changes and repositioning tiles leave all 128 queued jobs untouched",
          scans === 0 && tiles.every((button, i) => jobs[i] === thumbQueue.get(button)));
      } finally { delete thumbQueue.keys; }

      await Promise.resolve();
      const originalPump = pumpThumbs;
      let releasePumps = 0;
      pumpThumbs = () => { releasePumps++; originalPump(); };
      try {
        removeThumbTree(tiles[0]);
        removeThumbTree(queueSample);
        updateVisibleThumbs([]);
        schedulePump();
        check("Removing a thumbnail or a subtree immediately releases its pending jobs",
          tiles.every(button => !thumbQueue.has(button)));
        await Promise.resolve();
        check("Removals and visibility updates in the same turn schedule one queue pump", releasePumps === 1);
      } finally { pumpThumbs = originalPump; }

      const orphan = sampleTile(photoFor(8099), 1100);
      orphan.remove();
      nextThumb();
      check("Selecting a job prunes an unexpectedly detached queued thumbnail", !thumbQueue.has(orphan));

      const intersection = (target, visible) => ({
        target, time:performance.now(), intersectionRect:{width:visible ? 1 : 0, height:visible ? 1 : 0}
      });
      const first = sampleTile(photoFor(8100), 4000, {virtualized:true});
      const second = sampleTile(photoFor(8101), 4000, {virtualized:true});
      const third = sampleTile(photoFor(8102), 4000, {virtualized:true});
      updateVisibleThumbs([intersection(first, false), intersection(second, false), intersection(third, false)]);
      check("Mounted virtualized tiles enter the FIFO buffer without a near-zone verdict",
        bufferedThumbQueue.last === third.thumbJob && third.thumbJob.previous === second.thumbJob &&
        second.thumbJob.previous === first.thumbJob);
      updateVisibleThumbs([intersection(first, true)]);
      updateVisibleThumbs([intersection(third, true), intersection(second, true), intersection(first, true)]);
      check("A new visible batch goes first in registration order while still-visible jobs stay in place",
        nextThumb() === second.thumbJob && second.thumbJob.next === third.thumbJob && third.thumbJob.next === first.thumbJob);
      updateVisibleThumbs([intersection(second, false)]);
      check("A tile leaving the viewport goes to the end of the buffer",
        nextThumb() === third.thumbJob && bufferedThumbQueue.last === second.thumbJob);
      third.remove();
      check("Selection prunes a detached job at the front of the visible queue",
        nextThumb() === first.thumbJob && !thumbQueue.has(third));
      removeThumbTree(first); removeThumbTree(second);

      for (const count of [128, 256, 512, 1024]){
        const group = document.createElement("div");
        sample.append(group);
        let examined = 0;
        const valid = () => { examined++; return true; };
        const buttons = Array.from({length:count}, (_, i) => {
          const button = document.createElement("button");
          group.append(button); queueThumb(button, photoFor(9000 + i), 200, {virtualized:true, valid});
          return button;
        });
        updateVisibleThumbs(buttons.map(button => intersection(button, true)));
        let inOrder = true;
        for (const button of buttons){
          if (nextThumb() !== button.thumbJob) inOrder = false;
          unqueueThumb(button);
        }
        check(`Draining ${count} visible jobs inspects exactly ${count} candidates in order`, inOrder && examined === count);
        removeThumbTree(group);
      }

      const heldCard = photoFor(5010), missingCard = photoFor(5011);
      openDetail(heldCard, [heldCard, missingCard]);
      const heldImage = previewImage();
      const busy = await waitRequest(5010, 1400);
      check("The card starts while both background slots are occupied", busy.active === 3);
      $("detail").querySelector(".nav.next").click();
      check("Rapid navigation keeps a single pending detail preview", state.shown.id === 5011 &&
        previewImage() !== heldImage && !(await queueState()).requests.some(([id]) => id === 5011));
      await queueState(5010);
      await wait(() => !previewError().hidden, "missing preview placeholder");
      check("A 404 shows a placeholder and the previous frame stays detached", previewImage().hidden &&
        !heldImage.isConnected && previewError().textContent === "Preview unavailable" &&
        !$("detail").querySelector(".nav.prev").disabled);
      closeDetail();

      scrollTo(0, 700);
      await wait(() => thumbQueue.get(nextVisible)?.priority > 0 && thumbQueue.get(buffered)?.priority === 0,
        "thumbnail visibility updated after scroll");
      check("A thumbnail already visible before scrolling keeps its place behind the newly visible one",
        thumbQueue.get(alreadyVisible)?.priority > 0 &&
        thumbQueue.get(nextVisible).priority > thumbQueue.get(alreadyVisible).priority);
      removeThumbTree(discarded);
      check("Removing a single buffered tile releases its job immediately", !thumbQueue.has(discarded));
      renderStrip([photoFor(8098)]);
      const oldStripTile = $("strip").querySelector("[data-thumb-pid]");
      renderStrip([]);
      check("Replacing the random strip releases its queue while Timeline jobs remain",
        !thumbQueue.has(oldStripTile) && thumbQueue.has(nextVisible));
      await queueState(5001);
      const resumed = await waitRequest(5004);
      check("The newly visible tile takes the next slot and survives a strip refresh",
        !requested(resumed, 5003) && !requested(resumed, 5005) && !requested(resumed, 5006));
      await queueState(5004); await queueState(5002);
      await wait(() => nextVisible.classList.contains("in") && buffered.classList.contains("in") && !activeThumbs.size,
        "remaining thumbnails paint");
      const drained = await queueState();
      check("Detached tiles send zero requests and a painted tile makes one request",
        !requested(drained, 5005) && drained.requests.filter(([id]) => id === 5004).length === 1 && drained.peak === 3);

      openDetail(photoFor(5012), []);
      await wait(() => !previewError().hidden, "unsupported preview placeholder");
      check("A 415 shows the same placeholder without breaking card actions",
        previewImage().hidden && !!$("detail").querySelector(".acts [data-a=close]"));
      closeDetail();

      const featuredCard = photoFor(5013);
      openDetail(featuredCard, []);
      await wait(() => !previewImage().hidden, "fullscreen base preview");
      const base = previewImage();
      Object.defineProperty(window, "devicePixelRatio", {configurable:true, value:4});
      const larger = Math.min(2800, innerWidth * 4);
      toggleFull(photos.get(featuredCard.id));
      await waitRequest(5013, larger);
      await queueState(5013);
      await wait(() => !activeDetailThumb, "failed fullscreen upgrade releases detail slot");
      check("A failed fullscreen upgrade keeps the loaded base image",
        full() && previewImage() === base && base.naturalWidth > 0 && previewError().hidden);
      closeDetail();

      const zoomCard = photoFor(5007);
      openDetail(zoomCard, []);
      await wait(() => !previewImage().hidden, "base preview for successful upgrade");
      toggleFull(photos.get(zoomCard.id));
      await wait(() => !activeDetailThumb && Number(new URL(previewImage().src).searchParams.get("s")) === larger,
        "fullscreen preview upgraded");
      const upgraded = previewImage();
      document.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape"}));
      check("A successful fullscreen upgrade displays the loaded image with one HTTP request",
        !full() && previewImage() === upgraded && upgraded.naturalWidth > 0 &&
        (await queueState()).requests.filter(([pid, size]) => pid === 5007 && size === larger).length === 1);
      closeDetail();

      const versioned = photoFor(5014, "old");
      const tileVersions = [];
      const mounted = sampleTile(versioned, 1150, {virtualized:true,
        loaded:image => tileVersions.push(new URL(image.src).searchParams.get("v"))});
      openDetail(versioned, []);
      await waitRequest(5014, 200); await waitRequest(5014, 1400);
      const oldVersion = activeThumbs.get(mounted).image;
      mergePhoto({...versioned, thumb_version:"new"}, photoVersion + 1);
      check("Replacing a thumbnail version releases its old image transfer immediately",
        !activeThumbs.has(mounted) && !oldVersion.hasAttribute("src"));
      await wait(() => mounted.querySelector(".thumb-image")?.src.endsWith("v=new"), "replacement tile preview");
      await queueState(5014);
      await wait(() => !previewImage().hidden && previewImage().src.endsWith("v=new") && !activeThumbs.size,
        "replacement card preview");
      check("A superseded image updates neither the current card nor Portfolio geometry",
        tileVersions.join() === "new" && previewError().hidden && mounted.thumbJob.virtualized &&
        mounted.querySelectorAll(".thumb-image").length === 1);
      closeDetail();

      scrollTo(0, 0);
      await wait(() => scrollY === 0, "scroll reset before testing prefetch");
      let detachedPaints = 0;
      const slowPrefetch = sampleTile(photoFor(5008), 1100, {loaded:() => detachedPaints++});
      const secondPrefetch = sampleTile(photoFor(5009), 1450);
      const afterScroll = sampleTile(photoFor(5015), 2000);
      await waitRequest(5008);
      await wait(() => thumbQueue.get(secondPrefetch)?.near, "both background tiles measured");
      const prefetch = await queueState();
      check("Prefetch occupies one slot and reserves the other for the viewport",
        prefetch.active === 1 && !requested(prefetch, 5009));
      scrollTo(0, 1500);
      await wait(() => afterScroll.classList.contains("in"), "new visible tile loads while prefetch is held");
      const whileHeld = await queueState();
      check("Scrolling paints a newly visible thumbnail before a slow prefetch finishes",
        whileHeld.active === 1 && requested(whileHeld, 5015) && !requested(whileHeld, 5009));
      removeThumbTree(slowPrefetch);
      await wait(() => secondPrefetch.classList.contains("in"), "prefetch resumes");
      check("Unmounting a prefetch releases its slot before the old response arrives",
        detachedPaints === 0 && !slowPrefetch.classList.contains("in") && (await queueState()).active === 1);
      await queueState(5008);

      Object.defineProperty(document, "hidden", {configurable:true, value:true});
      try {
        const inHiddenTab = sampleTile(photoFor(5016), 1700);
        await wait(() => thumbQueue.get(inHiddenTab)?.priority > 0, "hidden tab queue measured");
        check("A background tab does not start queued thumbnail requests",
          !requested(await queueState(), 5016));
      } finally {
        delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
      }
      await waitRequest(5016);
      check("A queued thumbnail resumes when its tab becomes visible", !document.hidden);

      await wait(thumbsIdle, "idle thumbnail slots before canceling both");
      scrollTo(0, 0);
      const staleRow = document.createElement("div");
      sample.append(staleRow);
      const stale = sampleTile(photoFor(5017), 120);
      const sibling = sampleTile(photoFor(5018), 145);
      staleRow.append(stale, sibling);
      await waitRequest(5017);
      await waitRequest(5018);
      const staleImage = activeThumbs.get(stale).image, siblingImage = activeThumbs.get(sibling).image;
      const lateLoad = staleImage.onload, lateError = staleImage.onerror;
      staleRow.insertBefore(sibling, stale);
      check("Moving an in-flight tile within a mounted row preserves its request",
        activeThumbs.get(sibling)?.image === siblingImage && siblingImage.hasAttribute("src"));
      removeThumbTree(staleRow);
      check("Removing a row synchronously cancels both active transfers with an empty waiting queue",
        !thumbQueue.size && !activeThumbs.size && !staleImage.hasAttribute("src") && !siblingImage.hasAttribute("src") &&
        !staleImage.onload && !staleImage.onerror);

      const replacement = sampleTile(photoFor(5019), 170);
      const overlap = await waitRequest(5019);
      check("A newly visible tile starts while both canceled thumbnails are still held on the server",
        overlap.active === 3 && activeThumbs.size === 1 && activeThumbs.has(replacement));
      lateLoad();
      lateError();
      removeThumbTree(staleRow);
      check("Late events and repeated removals leave the replacement slot occupied",
        activeThumbs.size === 1 && activeThumbs.has(replacement) && !stale.classList.contains("in"));
      await queueState(5019);
      await wait(() => replacement.classList.contains("in"), "new viewport paints before old responses");
      check("The new viewport paints before either abandoned server response",
        (await queueState()).active === 2 && !sibling.classList.contains("in"));
      await queueState(5017); await queueState(5018);
      const revisited = sampleTile(photoFor(5017), 195);
      await wait(() => revisited.classList.contains("in"), "a remounted tile loads");
      check("Returning to an unmounted photo creates a working thumbnail",
        revisited.querySelector(".thumb-image")?.naturalWidth && !stale.classList.contains("in"));

      const movingAway = sampleTile(photoFor(5020), 225, {virtualized:true});
      await waitRequest(5020);
      const movingImage = activeThumbs.get(movingAway).image;
      const page = state.page;
      state.page = "timeline";
      try {
        window.dispatchEvent(new Event("scroll"));
        cancelAnimationFrame(photoTimeline.frame); photoTimeline.frame = 0;
        removeThumbTree(movingAway);
        const finalViewport = sampleTile(photoFor(5021), 250, {virtualized:true});
        updateVisibleThumbs([intersection(finalViewport, true)]);
        pumpThumbs();
        check("A scroll cancellation frees the slot while the viewport is still moving",
          !activeThumbs.size && thumbQueue.get(finalViewport)?.priority > 0 && thumbCancelTimer);
        await wait(() => thumbCanceledDuringScroll && !movingImage.hasAttribute("src"),
          "a transfer still pending after a frame is canceled during scrolling");
        await waitRequest(5021);
        check("Once scrolling settles, the final viewport loads while the old server request is held",
          !thumbCanceledDuringScroll && (await queueState()).active >= 1);
      } finally {
        state.page = page;
        await queueState(5020);
      }

      await wait(thumbsIdle, "idle thumbnail slots before directional prefetch");
      const inView = sampleTile(photoFor(8103), 200, {virtualized:true});
      const aheadFar = sampleTile(photoFor(8104), innerHeight + 260, {virtualized:true});
      const aheadNear = sampleTile(photoFor(8105), innerHeight + 40, {virtualized:true});
      const behind = sampleTile(photoFor(8106), -80, {virtualized:true});
      const direction = thumbScrollDirection, position = thumbScrollPosition;
      try {
        state.page = "timeline";
        thumbScrollPosition = scrollY;
        thumbScrollDirection = 1;
        window.dispatchEvent(new Event("scroll"));
        cancelAnimationFrame(photoTimeline.frame); photoTimeline.frame = 0;
        const publishWindow = () => {
          const view = startTimelineThumbWindow();
          trackTimelineThumb(view, inView, 200, 48);
          trackTimelineThumb(view, aheadFar, innerHeight + 260, 48);
          trackTimelineThumb(view, aheadNear, innerHeight + 40, 48);
          trackTimelineThumb(view, behind, -80, 48);
          commitTimelineThumbWindow(view);
        };
        publishWindow();
        check("The buffer waits only for the unmeasured tile in the viewport", !nextThumb());
        updateVisibleThumbs([intersection(inView, true)]);
        check("Visible work goes before the directional buffer", nextThumb() === inView.thumbJob);
        unqueueThumb(inView);
        check("Scrolling chooses the nearest tile ahead even while distant tiles are unmeasured",
          nextThumb() === aheadNear.thumbJob && aheadFar.thumbJob.priority === undefined);
        thumbScrollDirection = -1;
        publishWindow();
        pumpThumbs();
        check("Reversing direction loads the opposite buffer while scrolling",
          activeThumbs.get(behind)?.prefetch && activeThumbs.size === 1 &&
          thumbQueue.has(aheadNear) && thumbQueue.has(aheadFar));
      } finally {
        state.page = page;
        for (const tile of [inView, aheadFar, aheadNear, behind]) removeThumbTree(tile);
        thumbScrollDirection = direction;
        thumbScrollPosition = position;
        timelineThumbWindow = null;
        clearTimeout(thumbScrollTimer);
        thumbScrollTimer = 0;
      }
    } finally {
      Object.defineProperty(window, "devicePixelRatio", dpr);
      closeDetail(); removeThumbTree(sample);
      navigatePage("timeline");
    }
    check("Browser has no script errors", !window.timelineTestErrors.length);
    sessionStorage.setItem("timeline-test-checks", JSON.stringify(checks));
    sessionStorage.setItem("timeline-test-reload", "1");
    location.reload();
  } catch (error){ finish({ok:false, checks, error:String(error), errors:window.timelineTestErrors}); }
})();
</script>
"""


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class DevTools:
    """Small standard-library WebSocket transport for local Chromium test hosts.

    Only protocol commands used below are exposed; no external browser service
    or additional Python runtime dependencies are needed in CI.
    """

    def __init__(self, url):
        parsed = urllib.parse.urlsplit(url)
        self.socket = socket.create_connection((parsed.hostname, parsed.port), timeout=10)
        self.buffer = bytearray()
        self.serial = 0
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        self.socket.sendall((f"GET {parsed.path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
                             "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                             f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buffer:
            self.buffer.extend(self.socket.recv(4096))
        headers, remaining = self.buffer.split(b"\r\n\r\n", 1)
        if b" 101 " not in headers.split(b"\r\n", 1)[0]:
            raise RuntimeError("Chromium rejected its local DevTools connection")
        self.buffer = bytearray(remaining)

    def read(self, size):
        while len(self.buffer) < size:
            data = self.socket.recv(max(4096, size - len(self.buffer)))
            if not data:
                raise EOFError("Chromium closed DevTools")
            self.buffer.extend(data)
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def send(self, payload, opcode=1):
        mask = secrets.token_bytes(4)
        length = len(payload)
        header = bytes([0x80 | opcode, 0x80 | (length if length < 126 else 126 if length < 65536 else 127)])
        if length >= 126:
            header += struct.pack("!H" if length < 65536 else "!Q", length)
        self.socket.sendall(header + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)))

    def receive(self):
        parts = bytearray()
        while True:
            first, second = self.read(2)
            size = second & 127
            if size in (126, 127):
                size = struct.unpack("!H" if size == 126 else "!Q", self.read(2 if size == 126 else 8))[0]
            payload = self.read(size)
            opcode = first & 15
            if opcode == 8:
                raise EOFError("Chromium closed DevTools")
            if opcode == 9:
                self.send(payload, opcode=10)
                continue
            if opcode in (0, 1):
                parts.extend(payload)
                if first & 0x80:
                    return json.loads(parts)

    def call(self, method, **params):
        self.serial += 1
        self.send(json.dumps({"id": self.serial, "method": method, "params": params}).encode())
        while True:
            response = self.receive()
            if response.get("id") == self.serial:
                if "error" in response:
                    raise RuntimeError(response["error"])
                return response.get("result", {})


THUMB_CACHE_SCRIPT = r"""
<script>
(() => {
  const tiles = () => Array.from($("timelineStage").querySelectorAll(".timeline-photo[data-pid]"));
  const thumb = id => tiles().find(button => Number(button.dataset.pid) === id);
  const versionIn = url => new URL(url, location.href).searchParams.get("v");
  const until = async (ready, label) => {
    for (let i = 0; i < 350; i++){
      if (ready()) return;
      await new Promise(resolve => setTimeout(resolve, 16));
    }
    throw new Error("Timed out: " + label);
  };

  window.thumbCacheReady = (async () => {
    const start = performance.now();
    photoTimeline.tags.push("httpcache");
    $("portfolioShowBigPics").click();
    $("timelineView").value = "portfolio";
    $("timelineView").onchange();
    let first, last;
    await until(() => {
      const buttons = tiles();
      const visible = buttons.filter(button => {
        const box = button.getBoundingClientRect();
        return box.bottom > 0 && box.top < innerHeight;
      });
      const elapsed = Math.round(performance.now() - start);
      if (visible.some(button => button.classList.contains("in"))) first ??= elapsed;
      if (photoTimeline.ended && visible.length && visible.every(button => button.classList.contains("in"))) last ??= elapsed;
      return last !== undefined && !activeThumbs.size && !photoTimeline.layoutFrame &&
        buttons.every(button => button.classList.contains("in") && versionIn(button.thumbJob.url));
    }, "real Portfolio thumbnails paint");
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1)
      throw new Error("Portfolio overflows the viewport horizontally");
    return {first, last, urls:tiles().map(button => button.thumbJob.url).sort()};
  })();

  window.checkThumbnailsWithBusySlots = async () => {
    const known = tiles().slice(0, 3);
    const sample = document.createElement("section");
    sample.style.cssText = `position:absolute;top:${scrollY + 120}px;left:5px`;
    document.body.append(sample);
    const make = (photo, size) => {
      const button = document.createElement("button");
      button.style.cssText = "width:45px;height:45px";
      sample.append(button);
      queueThumb(button, photo, size, {virtualized:true});
      return button;
    };
    const returning = original => make(photos.get(Number(original.dataset.pid)), original.thumbJob.size);
    const release = id => fetch("/__thumbnail_queue_state?release=" + id);
    const realFetch = window.fetch;
    const attempted = new Set();
    try {
      const held = [make({id:5022}, 200), make({id:5023}, 200)];
      await until(() => held.every(button => activeThumbs.has(button)), "both tile slots are held");
      const cached = returning(known[0]);
      await until(() => cached.querySelector(".thumb-image")?.naturalWidth, "a cached tile paints with both slots held");
      if (!cached.querySelector("img").src.startsWith("blob:") || !held.every(button => activeThumbs.has(button)))
        throw new Error("The warm tile did not bypass the busy network queue");
      const [evictedURL, revalidateURL] = known.slice(1).map(button => button.thumbJob.url);
      window.fetch = (url, options) => {
        if (options?.cache === "only-if-cached"){
          attempted.add(url);
          if (url === evictedURL) return Promise.reject(new TypeError("Cache entry evicted"));
          if (url === revalidateURL)
            return Promise.resolve(new Response("stale", {headers:{"Cache-Control":"private, no-cache"}}));
        }
        return realFetch(url, options);
      };
      const waiting = [returning(known[1]), returning(known[2])];
      await until(() => attempted.size === 2 && waiting.every(button => !button.thumbJob.cacheRead),
        "cache miss and revalidation finish their probes");
      if (!waiting.every(button => thumbQueue.has(button) && !button.classList.contains("in")))
        throw new Error("A cache miss or revalidation bypassed the normal tile queue");
      await release(5022);
      await until(() => waiting.every(button => button.querySelector(".thumb-image")?.naturalWidth),
        "both fallback tiles load through the normal queue");
      return true;
    } finally {
      window.fetch = realFetch;
      removeThumbTree(sample);
      await Promise.all([release(5022), release(5023)]);
    }
  };

  window.openThumbCacheCard = async () => {
    const day = photoTimeline.days[0], photo = day.allItems[0];
    await openTimelinePhoto(day, photo.id);
    const image = $("detail").querySelector("img");
    await until(() => image.complete && image.naturalWidth > 0, "real photo card thumbnail loads");
    return {id:photo.id, version:versionIn(image.src)};
  };

  window.checkThumbReplacement = async (id, previousVersion) => {
    const day = photoTimeline.days[0], button = thumb(id);
    const {data, version} = await ask("timeline-thumb-cache-test", timelineDayURL(day, {photo:id}), true);
    const photo = mergePhoto(data.items[0], version), token = photo.thumb_version;
    if (token === previousVersion) throw new Error("New file requires a new thumbnail version");
    mergePhoto({...photo, thumb_version:previousVersion}, version - 1);
    const image = $("detail").querySelector("img");
    await until(() => button.classList.contains("in") && versionIn(button.querySelector(".thumb-image").src) === token &&
      image.complete && image.naturalWidth > 0 && versionIn(image.src) === token && !photoTimeline.layoutFrame,
      "the mounted thumbnail and open card both show the new version");
    return {token, sameTile:thumb(id) === button, portrait:image.naturalWidth < image.naturalHeight};
  };
})();
</script>
"""


def add_thumbnail_cache_fixture(folder, photos):
    rows = []
    for offset in range(24):
        pid = 4001 + offset
        path = Path(folder) / f"httpcache-{pid}.jpg"
        Image.new("RGB", (320, 240), (offset * 10, 64, 128)).save(path)
        source = path.stat()
        rows.append((pid, str(path), path.name, source.st_mtime, source.st_size,
                     f"2025-06-15 12:00:{offset:02d}", "great" if offset == 0 else None))
        photos[pid] = path
    with closing(sqlite3.connect(app.DB_PATH)) as con, con:
        con.executemany("INSERT INTO photos(id,path,filename,mtime,size,taken,mark,ext,year,month,ym,width,height) "
                        "VALUES (?,?,?,?,?,?,?,'jpg',2025,6,'2025-06',320,240)", rows)
        con.executemany("INSERT INTO photo_tags VALUES (?,'httpcache')", [(row[0],) for row in rows])


def check_browser_thumbnail_cache(client, origin, photos, requests):
    def value(expression):
        result = client.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise AssertionError(result.get("result", {}).get("description", result["exceptionDetails"]))
        return result["result"].get("value")

    def open_portfolio(visit):
        url = f"{origin}/__thumbnail_cache_test?visit={visit}#timeline"
        client.call("Page.navigate", url=url)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if value(f"location.href === {json.dumps(url)} && !!window.thumbCacheReady"):
                return value("window.thumbCacheReady")
            time.sleep(.02)
        raise AssertionError("The thumbnail cache test page did not start")

    cold = open_portfolio(1)
    cold_requests = list(requests)
    if not cold_requests or any(status != 200 or not version for _, status, _, version in cold_requests):
        raise AssertionError(f"Cold Portfolio did not load versioned thumbnails from Flask: {cold_requests}")
    warm = open_portfolio(2)
    if not cold["urls"] or cold["urls"] != warm["urls"] or requests != cold_requests:
        raise AssertionError(f"Reopening Portfolio requested thumbnails again: {requests[len(cold_requests):]}")
    if not value("checkThumbnailsWithBusySlots()") or requests != cold_requests:
        raise AssertionError("Remounting known thumbnails sent more requests to Flask")

    original = value("openThumbCacheCard()")
    pid, previous_version = original["id"], original["version"]
    if not previous_version or not any(f"/{pid}?" in url and f"v={previous_version}" in url for url in warm["urls"]):
        raise AssertionError("The open card and Portfolio did not use the same source version")
    path = photos[pid]
    Image.new("RGB", (170, 620), "red").save(path)
    source = path.stat()
    with closing(sqlite3.connect(app.DB_PATH)) as con, con:
        con.execute("UPDATE photos SET mtime=?, size=?, width=170, height=620 WHERE id=?",
                    (source.st_mtime, source.st_size, pid))
    after = value(f"checkThumbReplacement({pid}, {json.dumps(previous_version)})")
    new_sizes = {size for seen_id, status, size, version in requests
                 if status == 200 and seen_id == pid and version == after["token"]}
    if not after["sameTile"] or not after["portrait"] or not {"800", "1400"}.issubset(new_sizes):
        raise AssertionError("Replacing the original did not update both the mounted tile and the open card")
    return {
        "cold": {"requests": len(cold_requests), "first_ms": cold["first"], "last_ms": cold["last"]},
        "warm": {"requests": 0, "first_ms": warm["first"], "last_ms": warm["last"]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--no-sandbox", action="store_true")
    parser.add_argument("--allow-skip", action="store_true")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    candidates = [args.browser, shutil.which("google-chrome"), shutil.which("chromium"),
                  Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
                  Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe"]
    browser = next((Path(path) for path in candidates if path and Path(path).is_file()), None)
    if not browser:
        if args.allow_skip:
            print("SKIP: no installed Chromium browser")
            return 0
        parser.error("No installed Chromium browser; pass --browser")
    with tempfile.TemporaryDirectory(prefix="PhotoArchiveMax-timeline-browser-") as folder:
        app.DB_PATH = str(Path(folder) / "fixture.db")
        app.CACHE_DIR = str(Path(folder) / "thumbs")
        make_fixture(app.DB_PATH)
        with closing(sqlite3.connect(app.DB_PATH)) as con, con:
            # Cross rating/page boundaries in both directions and include ties;
            # the transport below also deliberately reverses server batches.
            con.execute("UPDATE photos SET taken = substr(taken,1,10) || ' ' || "
                        "CASE WHEN id % 5 = 0 THEN '12:00:00' ELSE "
                        "printf('%02d:%02d:%02d', (id*137/3600)%24, (id*137/60)%60, (id*137)%60) END")
            con.execute("UPDATE photos SET iso=400, shutter='1/125'")
            con.execute("UPDATE photos SET lat=55.75, lon=37.62+id/10000.0 WHERE id IN (75,150)")
            con.execute("UPDATE photos SET color_hex=CASE WHEN id%2=0 THEN '#68765b' ELSE '#836147' END WHERE id <= 1030")
            con.execute("UPDATE photos SET width=CASE WHEN id%3=0 THEN 800 ELSE 1200 END, "
                        "height=CASE WHEN id%3=1 THEN 1800 ELSE 800 END")
            con.execute("UPDATE photos SET sharp_center=55, sharp_edge=12 WHERE id IN (25, 26)")
            con.execute("UPDATE photos SET sharp_center=43.25, sharp_edge=18, exposure=.008, "
                        "color='red', color_share=.8, color_center='blue', color_center_share=.7 WHERE id=2003")
            con.execute("UPDATE photos SET sharp_edge=0 WHERE id IN (27, 2002)")
            con.execute("UPDATE photos SET sharp_center=23 WHERE id=27")
            con.execute("UPDATE photos SET brightness=.4231 WHERE id IN (25,26,27)")
            con.executemany("INSERT INTO photos(id,path,filename,ext,size,taken,year,month,ym,mark,camera,lens) "
                            "VALUES (?,?,?,'jpg',1000,?,2019,1,'2019-01',?,'Camera 00','Lens 00')",
                            [(3001+i, f"bulk/{i}.jpg", f"bulk-{i}.jpg", f"2019-01-01 12:00:{i:02d}",
                              "great" if i < 24 else "bad" if i < 32 else None) for i in range(40)])
            con.executemany("INSERT INTO photo_tags VALUES (?,'base')", [(3001+i,) for i in range(40)])
            con.execute("UPDATE photos SET brand=CASE WHEN camera='Camera 01' THEN 'Brand B' ELSE 'Brand A' END")
            con.execute("UPDATE photos SET folder=substr(path,1,instr(path,'/')-1)")
            con.executemany("UPDATE photos SET pair_stem=?, date_src='exif' WHERE id=?",
                            [(raw_pairs.stem(filename), pid) for pid, filename in
                             con.execute("SELECT id, filename FROM photos").fetchall()])
            con.execute("INSERT INTO photos(path,filename,ext,pair_stem,taken,date_src,year,month,ym,mark,camera) "
                        "SELECT path || '.nef', pair_stem || '.NEF', 'nef', pair_stem, taken, 'exif', "
                        "year, month, ym, 'bad', 'Hidden RAW camera' FROM photos WHERE ext='jpg' AND id%3=0")
        pictures = []
        for size in ((80, 80), (80, 120), (120, 80)):
            picture = io.BytesIO()
            Image.new("RGB", size, (104, 118, 91)).save(picture, "JPEG")
            pictures.append(picture.getvalue())
        cache_photos = {}
        cache_requests = []
        held_thumbs = (5001, 5002, 5004, 5008, 5010, 5013, 5014, 5017, 5018, 5019, 5020, 5022, 5023)
        queue_gates = {pid: threading.Event() for pid in held_thumbs}
        queue_lock = threading.Lock()
        queue_state = {"requests": [], "active": 0, "peak": 0}

        @app.app.get("/__thumbnail_queue_state")
        def thumbnail_queue_state():
            gate = queue_gates.get(request.args.get("release", type=int))
            if gate:
                gate.set()
            with queue_lock:
                return jsonify(queue_state)

        @app.app.before_request
        def thumbnail():
            if request.path.startswith("/api/thumb/"):
                pid = int(request.path.rsplit("/", 1)[1])
                if 5001 <= pid <= 5023:
                    size = request.args.get("s", type=int)
                    version = request.args.get("v")
                    with queue_lock:
                        queue_state["requests"].append((pid, size, version))
                        queue_state["active"] += 1
                        queue_state["peak"] = max(queue_state["peak"], queue_state["active"])
                    try:
                        gate = queue_gates.get(pid)
                        if gate and (pid != 5013 or size > 1400) and (pid != 5014 or version == "old"):
                            if not gate.wait(timeout=8):
                                return Response(status=503)
                        if pid == 5011:
                            return Response(status=404)
                        if pid == 5012 or pid == 5013 and size > 1400:
                            return Response(status=415)
                        return Response(pictures[pid % 3], mimetype="image/jpeg")
                    finally:
                        with queue_lock:
                            queue_state["active"] -= 1
                if pid not in cache_photos:
                    return Response(pictures[pid % 3], mimetype="image/jpeg")

        @app.app.after_request
        def unordered_timeline(response):
            if request.endpoint == "api_thumb" and request.view_args["pid"] in cache_photos:
                cache_requests.append((request.view_args["pid"], response.status_code,
                                       request.args.get("s"), request.args.get("v")))
            if request.path in ("/api/timeline/photos", "/api/timeline/day") and response.status_code == 200:
                data = response.get_json()
                for day in data.get("days", []):
                    day["items"].reverse()
                if "items" in data:
                    data["items"].reverse()
                response.set_data(json.dumps(data))
            return response

        @app.app.get("/__timeline_test")
        def harness():
            source = app.index()
            source = source.replace("<script>", EARLY_SCRIPT + "<script>", 1)
            return Response(source.replace("</body>", SCRIPT + "</body>"), mimetype="text/html")

        @app.app.get("/__thumbnail_cache_test")
        def thumbnail_cache_harness():
            source = app.index()
            return Response(source.replace("</body>", THUMB_CACHE_SCRIPT + "</body>"), mimetype="text/html")

        server = make_server("127.0.0.1", 0, app.app, threaded=True, request_handler=QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            command = [str(browser), "--headless", "--disable-gpu", "--in-process-gpu",
                       "--disable-software-rasterizer", "--disable-background-networking",
                       "--disable-component-update", "--disable-sync", "--no-first-run",
                       "--no-default-browser-check", f"--user-data-dir={Path(folder) / 'profile'}",
                       f"--window-size={args.width},900", "--remote-debugging-port=0"]
            if args.no_sandbox:
                command.append("--no-sandbox")
            command.append("about:blank")
            with tempfile.TemporaryFile() as log:
                process = subprocess.Popen(command, stdout=log, stderr=log,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                client = None
                try:
                    port_file = Path(folder) / "profile/DevToolsActivePort"
                    deadline = time.monotonic() + 45
                    while True:
                        try:
                            # Chromium can create the file before releasing its
                            # Windows write lock or finishing the first line.
                            port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
                            if not 0 < port < 65536:
                                raise ValueError("Invalid DevTools port")
                            break
                        except (OSError, ValueError, IndexError):
                            pass
                        if process.poll() is not None or time.monotonic() > deadline:
                            log.seek(0)
                            raise RuntimeError("Chromium did not start: " + log.read().decode(errors="replace")[-1500:])
                        time.sleep(0.05)
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
                        pages = json.load(response)
                    page = next(page for page in pages if page["type"] == "page")
                    client = DevTools(page["webSocketDebuggerUrl"])
                    # New headless Chrome may clamp window sizes below 500 px;
                    # emulate the CSS viewport explicitly for the 360 px check.
                    client.call("Emulation.setDeviceMetricsOverride", width=args.width, height=900,
                                deviceScaleFactor=1, mobile=False)
                    client.call("Page.navigate", url=f"http://127.0.0.1:{server.server_port}/__timeline_test#timeline")
                    while time.monotonic() < deadline:
                        result = client.call("Runtime.evaluate", expression="document.getElementById('timelineTestResult')?.textContent",
                                             returnByValue=True)
                        value = result.get("result", {}).get("value")
                        if value:
                            report = json.loads(value)
                            if args.screenshot:
                                args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                                shot = client.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
                                args.screenshot.write_bytes(base64.b64decode(shot["data"]))
                            if report["ok"] and not report["errors"] and report["width"] == args.width:
                                add_thumbnail_cache_fixture(folder, cache_photos)
                                origin = f"http://127.0.0.1:{server.server_port}"
                                try:
                                    report["thumbnail_cache"] = check_browser_thumbnail_cache(
                                        client, origin, cache_photos, cache_requests)
                                    report["checks"].extend([
                                        "Portfolio loads versioned JPEGs through the real thumbnail endpoint",
                                        "Reopening Portfolio in a new document makes no thumbnail requests",
                                        "A fresh local thumbnail bypasses busy network slots",
                                        "A cache miss or revalidation uses the normal thumbnail queue",
                                        "Replacing an original updates the mounted tile and open card",
                                    ])
                                except AssertionError as error:
                                    report.update(ok=False, error=str(error))
                            print(json.dumps(report, indent=2, ensure_ascii=True))
                            return int(not report["ok"] or bool(report["errors"]) or report["width"] != args.width)
                        time.sleep(0.05)
                    raise TimeoutError("Timeline browser checks did not finish")
                finally:
                    if client:
                        try:
                            client.call("Browser.close")
                        except (OSError, EOFError):
                            pass
                        client.socket.close()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=5)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    sys.exit(main())
