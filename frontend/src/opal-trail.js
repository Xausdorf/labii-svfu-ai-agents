// The rectangles share a normalized perimeter so the highlight rounds corners at the same speed.
const namespace = "http://www.w3.org/2000/svg";
const controls = "button, input, select, textarea, a[href], summary, .composer";
const duration = 1100;

function interactiveTarget(node) {
  if (!node?.closest || node.closest(":disabled, [aria-disabled='true'], [inert], [hidden]")) return null;
  let target = node.closest(controls);
  if (!target) target = node.closest("label")?.control;
  if (!target || target.matches(":disabled, [aria-disabled='true'], [hidden], [type=hidden], .sr-only")) return null;
  if (target.matches("textarea") && target.closest(".composer")) return target.closest(".composer");
  return target.closest(".file-picker, .group-option") || target;
}

function placeTrail(svg, target) {
  // Inputs and selects cannot contain a visible SVG. Mount beside them in the same
  // scroll container / native dialog so the light follows the field into the top layer.
  const host = target.matches("input, select, textarea") ? target.parentElement : target;
  if (getComputedStyle(host).position === "static") host.classList.add("opal-trail-anchor");
  Object.assign(svg.style, { left: "0", top: "0", width: "1px", height: "1px" });
  host.append(svg);
  const bounds = target.getBoundingClientRect();
  // Measure the actual positioning origin and scale. The content of a fieldset
  // starts below its legend, and an animated ancestor can translate or scale it.
  const origin = svg.getBoundingClientRect();
  const scaleX = origin.width || 1, scaleY = origin.height || 1;
  const inset = 1.65;
  const style = getComputedStyle(target, target.matches(".composer") ? "::before" : null);
  const width = bounds.width / scaleX, height = bounds.height / scaleY;
  const radius = Math.min(parseFloat(style.borderTopLeftRadius) || 0, width / 2, height / 2);
  Object.assign(svg.style, {
    left: (bounds.left - origin.left) / scaleX + inset + "px",
    top: (bounds.top - origin.top) / scaleY + inset + "px",
    width: Math.max(0, width - 2 * inset) + "px",
    height: Math.max(0, height - 2 * inset) + "px",
  });
  svg.style.setProperty("--opal-radius", Math.max(0, radius - inset) + "px");
}

function makeTrail() {
  const svg = document.createElementNS(namespace, "svg");
  svg.classList.add("opal-trail");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (let i = 0; i < 40; i++) {
    const t = i / 40;
    const length = 19 * (1 - t);
    const stop = t < .57 ? ["tail", "mid", t / .57] : ["mid", "core", (t - .57) / .43];
    const arc = document.createElementNS(namespace, "rect");
    arc.setAttribute("width", "100%");
    arc.setAttribute("height", "100%");
    arc.setAttribute("pathLength", "100");
    arc.setAttribute("stroke-width", 2.3 - .55 * t);
    arc.setAttribute("stroke-opacity", .045 + .13 * t);
    arc.setAttribute("stroke-dasharray", length + " " + (100 - length));
    arc.style.stroke = "color-mix(in srgb, var(--opal-" + stop[0] + "), var(--opal-" + stop[1] + ") " + stop[2] * 100 + "%)";
    arc.style.strokeDashoffset = "calc(var(--opal-distance) + " + length + "px)";
    svg.append(arc);
  }
  return svg;
}

function nearestPoint(svg, event) {
  if (!event) return 5;
  const {left, top} = svg.getBoundingClientRect();
  const curve = svg.firstElementChild;
  const perimeter = curve.getTotalLength();
  let closest = Infinity, start = 0;
  for (let i = 0; i < 80; i++) {
    const point = curve.getPointAtLength(perimeter * i / 80);
    const distance = (point.x + left - event.clientX) ** 2 + (point.y + top - event.clientY) ** 2;
    if (distance < closest) {
      closest = distance;
      start = 100 * i / 80;
    }
  }
  return start;
}

export function installOpalTrail(shell) {
  const calm = matchMedia("(prefers-reduced-motion: reduce), (prefers-reduced-transparency: reduce), (prefers-contrast: more), (forced-colors: active)");
  const hover = matchMedia("(hover: hover) and (pointer: fine)");
  const controller = new AbortController();
  const options = {capture: true, signal: controller.signal};
  let svg, hoverTimer, lastTarget;
  function stop() {
    clearTimeout(hoverTimer);
    if (!svg) return;
    for (const animation of svg.getAnimations()) {
      animation.onfinish = null;
      animation.cancel();
    }
    svg.parentElement?.classList.remove("opal-trail-anchor");
    svg.remove();
  }
  function play(target, event) {
    if (target === lastTarget || !target?.isConnected || !shell.contains(target) || document.hidden || calm.matches ||
        document.documentElement.hasAttribute("data-low-vision") || !window.CSS?.registerProperty) return;
    const bounds = target.getBoundingClientRect();
    if (bounds.width < 5 || bounds.height < 5) return;
    stop();
    lastTarget = target;
    svg ??= makeTrail();
    placeTrail(svg, target);
    const start = nearestPoint(svg, event);
    svg.animate([{"--opal-distance": -start + "px"}, {"--opal-distance": (-start - 100) + "px"}],
                {duration, easing: "cubic-bezier(.27,.46,.54,.91)", fill: "both"});
    const fade = svg.animate([{opacity: 0}, {opacity: 1, offset: .1}, {opacity: 1, offset: .79}, {opacity: 0}],
                             {duration, fill: "both"});
    fade.onfinish = stop;
  }
  window.addEventListener("keydown", event => {
    if (event.key === "Tab" || event.key.startsWith("Arrow")) shell.dataset.opalInput = "keyboard";
  }, options);
  window.addEventListener("pointerdown", () => { shell.dataset.opalInput = "pointer"; }, options);
  shell.addEventListener("pointerover", event => {
    const target = interactiveTarget(event.target);
    if (!target || !hover.matches || event.pointerType === "touch" || target === interactiveTarget(event.relatedTarget)) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => play(target, event), 130);
  }, options);
  shell.addEventListener("pointerout", event => {
    if (interactiveTarget(event.target) !== interactiveTarget(event.relatedTarget)) clearTimeout(hoverTimer);
  }, options);
  shell.addEventListener("pointerdown", event => {
    const target = interactiveTarget(event.target);
    if (target && event.isPrimary && event.button === 0) play(target, event);
  }, options);
  shell.addEventListener("focusin", event => {
    const target = interactiveTarget(event.target);
    if (target && shell.dataset.opalInput === "keyboard") play(target);
  }, options);
  shell.addEventListener("click", event => {
    const target = interactiveTarget(event.target);
    if (target && event.detail === 0) play(target);
  }, options);
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); }, options);
  calm.addEventListener("change", stop, options);
  window.addEventListener("resize", stop, options);
  return () => { controller.abort(); stop(); };
}
