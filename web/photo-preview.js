/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

function thumbnailURL(photo, size){
  const url = "/api/thumb/" + photo.id + "?s=" + size;
  return photo.thumb_version ? url + "&v=" + encodeURIComponent(photo.thumb_version) : url;
}

function photoTakenText(photo){
  if (!photo.taken) return "—";
  return photo.taken + (photo.date_src === "file" ? " (from file date)" : "");
}

function tagsOf(it){ return it.tags ? String(it.tags).split(",") : []; }

function loadThumbnail(image, url, done){
  const finish = ok => {
    image.onload = image.onerror = null;
    done(ok);
  };
  image.onload = () => finish(true);
  image.onerror = () => finish(false);
  image.src = url;
}

function rawBadge(it){
  const badge = document.createElement("span");
  badge.className = "raw-badge";
  badge.textContent = "RAW";
  badge.title = "RAW file available";
  badge.setAttribute("aria-label", "RAW file available");
  badge.hidden = !it.has_raw;
  return badge;
}

function photoHoverText(it, showComment = true){
  const present = value => value !== null && value !== undefined && value !== "";
  const value = (raw, prefix = "", suffix = "") => present(raw) ? prefix + raw + suffix : "—";
  const lines = [it.filename || "", "Taken: " + photoTakenText(it), "Camera model: " + value(it.camera)];
  if (it.has_raw) lines.push("RAW file available");
  if (present(it.lens)) lines.push("Lens: " + it.lens);
  lines.push("Focal length: " + value(it.focal, "", " mm") + " · Aperture: " + value(it.fnumber, "f/") +
    " · ISO: " + value(it.iso) + " · Shutter speed: " + value(it.shutter));
  const tags = tagsOf(it);
  if (tags.length) lines.push("Tags: " + tags.join(", "));
  if (showComment && it.comment) lines.push("Comment: " + it.comment);
  return lines.join("\n");
}

function effRating(photo){
  return photo.mark || (photo.rating ? String(photo.rating) : null);
}

function ratingBadgeText(rating){
  if (!rating) return "";
  if (rating === "great") return "5+";
  if (rating === "bad") return "✗ bad";
  return "★".repeat(+rating);
}

function placePhotoHover(preview, anchor){
  const tile = anchor.getBoundingClientRect();
  const {width, height} = preview.getBoundingClientRect();
  const margin = 8, gap = 10;
  const right = document.documentElement.clientWidth - margin - width;
  const bottom = document.documentElement.clientHeight - margin - height;
  let left = tile.right + gap, top = tile.top;
  if (left > right){
    left = tile.left - gap - width;
    if (left < margin){
      left = tile.left;
      top = tile.bottom + gap <= bottom ? tile.bottom + gap : tile.top - gap - height;
    }
  }
  preview.style.left = Math.max(margin, Math.min(left, right)) + "px";
  preview.style.top = Math.max(margin, Math.min(top, bottom)) + "px";
}

function createPhotoHover(isBlocked = () => false){
  const preview = document.getElementById("photoHoverPreview");
  const info = document.getElementById("photoHoverInfo");
  let current = null;

  function hide(){
    if (!current) return;
    clearTimeout(current.timer);
    const {image} = current;
    current = null;
    if (image){
      image.onload = image.onerror = null;
      image.remove();
      image.removeAttribute("src");
    }
    preview.hidden = true;
  }

  function refresh(){
    if (!current) return;
    const {anchor, photo} = current;
    if (anchor.title){ hide(); return; }
    if (preview.hidden) return;
    info.textContent = anchor.dataset.photoTooltip ?? photoHoverText(photo);
    placePhotoHover(preview, anchor);
  }

  function start(anchor, photo){
    hide();
    const hover = current = {anchor, photo};
    hover.timer = setTimeout(() => {
      if (!anchor.isConnected || document.hidden || isBlocked() || anchor.title){
        hide();
        return;
      }
      const image = hover.image = new Image();
      image.alt = "";
      loadThumbnail(image, thumbnailURL(photo, 800), async ok => {
        if (ok){
          try { await image.decode(); } catch { ok = false; }
        }
        if (current !== hover) return;
        if (!ok || !anchor.getClientRects().length){ hide(); return; }
        const ratio = image.naturalWidth / image.naturalHeight;
        image.style.width = `min(100%, ${380 * ratio}px, ${50 * ratio}vh)`;
        preview.prepend(image);
        preview.hidden = false;
        refresh();
      });
    }, 250);
  }

  function bind(anchor, photo){
    anchor.onpointerenter = event => {
      if (event.pointerType === "mouse" && !anchor.title && !isBlocked()) start(anchor, photo);
    };
    anchor.onpointerleave = () => {
      if (current?.anchor === anchor) hide();
    };
  }

  window.addEventListener("scroll", hide, {capture:true, passive:true});
  window.addEventListener("resize", hide);
  return {get current(){ return current; }, bind, hide, refresh};
}
