// The rectangles share a normalized perimeter so the highlight rounds corners at the same speed.
const namespace = "http://www.w3.org/2000/svg";
const duration = 900;

function interactiveTarget(node) {
  const target = node?.closest?.("[data-opal-trail]");
  if (!target || node.closest(":disabled, [aria-disabled='true'], [inert], [hidden]")) return null;
  if (target.dataset.opalTrail === "chat" || node === target || node.matches("textarea")) return target;
  return null;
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
  const controller = new AbortController();
  const options = {capture: true, signal: controller.signal};
  let svg, lastTarget;
  function stop() {
    if (!svg) return;
    for (const animation of svg.getAnimations()) {
      animation.onfinish = null;
      animation.cancel();
    }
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
    const style = getComputedStyle(target, target.dataset.opalTrail === "composer" ? "::before" : null);
    const radius = Math.min(parseFloat(style.borderTopLeftRadius) || 0, bounds.width / 2, bounds.height / 2);
    svg.style.setProperty("--opal-radius", Math.max(0, radius - 1.65) + "px");
    target.append(svg);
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
  shell.addEventListener("focusin", event => {
    const target = interactiveTarget(event.target);
    if (target?.dataset.opalTrail === "composer" && shell.dataset.opalInput === "keyboard") play(target);
  }, options);
  shell.addEventListener("click", event => {
    const target = interactiveTarget(event.target);
    if (target && event.button === 0) play(target, event.detail === 0 ? null : event);
  }, options);
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); }, options);
  calm.addEventListener("change", stop, options);
  window.addEventListener("resize", stop, options);
  return () => { controller.abort(); stop(); };
}
