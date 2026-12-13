/* PhotoArchiveMax - Copyright (C) 2026 Sergey Inyutin. SPDX-License-Identifier: AGPL-3.0-only */
"use strict";

function createSharpnessInputs(element, format){
  const [min, max] = element.querySelectorAll('input[type="range"]');
  const [from, to] = element.querySelectorAll("output");
  let ready = false;

  function showBounds(){
    from.textContent = format(+min.value);
    to.textContent = format(+max.value);
    min.setAttribute("aria-valuetext", from.textContent);
    max.setAttribute("aria-valuetext", to.textContent);
  }

  for (const bound of [min, max]){
    bound.addEventListener("input", () => {
      if (!ready) return;
      if (+min.value > +max.value) (bound === min ? max : min).value = bound.value;
      showBounds();
    });
  }

  return {
    sync(low, high, first = low, last = high){
      min.min = max.min = low;
      min.max = max.max = high;
      min.value = first;
      max.value = last;
      ready = true;
      showBounds();
    },
    values: () => [+min.value, +max.value],
  };
}

function createSharpnessRange(element){
  let bands = [];
  const inputs = createSharpnessInputs(element, value => bands[value].l);

  return {
    sync(choices, selected = []){
      bands = choices;
      const positions = bands.flatMap((band, index) => selected.includes(band.k) ? [index] : []);
      inputs.sync(0, bands.length - 1, positions[0], positions.at(-1));
    },
    selection(){
      const [first, last] = inputs.values();
      if (first === 0 && last === bands.length - 1) return [];
      return bands.slice(first, last + 1);
    },
  };
}

function createNumericSharpnessRange(element){
  let limits, bands = [];
  const format = value => {
    const band = bands.find(({low, high}) => low <= value && value < high);
    return band ? value + " · " + band.label : String(value);
  };
  const inputs = createSharpnessInputs(element, format);

  return {
    sync(choices, range){
      limits = range;
      bands = choices.map(({k, l}) => {
        const [low, high] = k.split("-").map(Number);
        return {low, high, label:l};
      });
      inputs.sync(limits.min, limits.max);
    },
    selection(){
      const [min, max] = inputs.values();
      if (!limits || (min === limits.min && max === limits.max)) return null;
      return {min, max, label:min === max ? format(min) : format(min) + " – " + format(max)};
    },
  };
}
