/* The Sleepy Moon: draws the repeated shapes, then builds the one timeline that moves everything. */

const SVG = "http://www.w3.org/2000/svg";

/** Add one SVG shape to a group and return it. */
function addShape(group, kind, attributes) {
  const shape = document.createElementNS(SVG, kind);
  for (const name in attributes) shape.setAttribute(name, attributes[name]);
  document.querySelector(group).appendChild(shape);
  return shape;
}

/** Scatter 46 stars with fixed arithmetic, so every render puts them in the same place. */
function drawStars() {
  for (let i = 0; i < 46; i++) {
    addShape("#stars", "circle", { cx: (i * i * 137 + i * 61) % 1080, cy: (i * 607 + i * i * 29) % 1000, r: 3 + (i % 4), opacity: 0.35 + (i % 5) * 0.13 });
  }
}

/** Draw six houses along the shore, each with a roof and two windows. */
function drawTown() {
  const walls = ["#5b6db0", "#8a5d9b", "#4d86a8", "#a8637a", "#5b6db0", "#8a5d9b"];
  for (let i = 0; i < walls.length; i++) {
    const x = 30 + i * 172;
    const y = 1610 - (i % 3) * 36;
    addShape("#town", "rect", { x, y, width: 140, height: 420, fill: walls[i], stroke: "#10183f", "stroke-width": 10 });
    addShape("#town", "path", { d: `M${x - 18} ${y}L${x + 70} ${y - 90}L${x + 158} ${y}Z`, fill: "#33406f", stroke: "#10183f", "stroke-width": 10, "stroke-linejoin": "round" });
    for (const offset of [24, 82]) {
      addShape("#town", "rect", { class: "window", x: x + offset, y: y + 46, width: 36, height: 48, rx: 6, fill: "#ffdf7e" });
    }
  }
}

/** Fade a caption in with a small bounce at `start` and out just before `end` (seconds). */
function showLine(timeline, id, start, end) {
  timeline.fromTo(id, { opacity: 0, y: 40, scale: 0.92 }, { opacity: 1, y: 0, scale: 1, duration: 0.35, ease: "back.out(2)" }, start);
  timeline.to(id, { opacity: 0, duration: 0.2 }, end - 0.2);
}

/** Build and return the 25-second story. Positions at the end of each call are seconds. */
function buildStory() {
  const t = gsap.timeline({ paused: true });
  t.set("#sun", { y: 330 }, 0);

  // 0-4.2 s: the moon yawns and nods off. The caption is up from the first frame as the hook.
  t.set("#l1", { opacity: 1 }, 0);
  t.to("#l1", { opacity: 0, duration: 0.2 }, 4.0);
  t.to("#mouth", { attr: { ry: 44, rx: 34 }, duration: 0.6, ease: "sine.inOut" }, 0.3);
  t.to("#mouth", { attr: { ry: 7, rx: 16 }, duration: 0.5 }, 1.5);
  t.to("#eyesOpen", { opacity: 0, duration: 0.1 }, 1.6);
  t.to("#eyesShut", { opacity: 1, duration: 0.1 }, 1.6);
  t.to("#moon", { rotation: 13, svgOrigin: "420 430", duration: 1.4, ease: "sine.inOut" }, 1.7);
  t.to("#zzz", { opacity: 1, duration: 0.4 }, 2.3);
  t.fromTo("#zzz", { y: 30 }, { y: -40, duration: 2.2, ease: "none" }, 2.3);

  // 4.2-8.6 s: it slides behind the sea and the windows go out one by one.
  showLine(t, "#l2", 4.2, 8.6);
  t.to("#moon", { y: 1050, x: -60, duration: 2.2, ease: "power2.in" }, 4.0);
  t.to("#zzz", { opacity: 0, duration: 0.3 }, 5.2);
  t.to(".window", { attr: { fill: "#1b2550" }, duration: 0.05, stagger: 0.13 }, 5.6);
  t.to("#dark", { opacity: 0.62, duration: 1.4 }, 5.6);
  t.to("#stars", { opacity: 0.35, duration: 1.4 }, 5.6);
  t.to("#boat", { rotation: -7, svgOrigin: "245 1190", duration: 0.7, repeat: 5, yoyo: true, ease: "sine.inOut" }, 4.4);

  // 8.6-13 s: move in on the lighthouse as it looks left, right, then lights up.
  showLine(t, "#l3", 8.6, 13.0);
  t.to("#camera", { scale: 1.75, svgOrigin: "985 900", duration: 1.6, ease: "power2.inOut" }, 8.5);
  t.to("#lhEyes", { x: -9, duration: 0.25 }, 10.2);
  t.to("#lhEyes", { x: 9, duration: 0.25 }, 10.9);
  t.to("#lhEyes", { x: 0, y: -9, duration: 0.25 }, 11.6);
  t.to("#lamp", { attr: { fill: "#fff3b8" }, duration: 0.08, repeat: 4, yoyo: true }, 11.9);
  t.to("#spot", { opacity: 1, duration: 0.3 }, 12.3);

  // 13-17.6 s: pull back while the beam paints a stand-in moon and the boat finds its way.
  showLine(t, "#l4", 13.0, 17.6);
  t.to("#camera", { scale: 1, duration: 1.3, ease: "power2.inOut" }, 13.0);
  t.fromTo("#beamUp", { opacity: 0, scaleY: 0.05, svgOrigin: "828 868" }, { opacity: 1, scaleY: 1, duration: 0.9, ease: "power3.out" }, 13.9);
  t.to("#dark", { opacity: 0.12, duration: 0.9 }, 14.1);
  t.to(".window", { attr: { fill: "#ffdf7e" }, duration: 0.05, stagger: 0.09 }, 14.7);
  t.to("#boat", { x: 260, duration: 3.2, ease: "sine.inOut" }, 14.4);
  t.to("#lighthouse", { scaleY: 1.06, svgOrigin: "828 1150", duration: 0.22, repeat: 3, yoyo: true }, 14.0);

  // 17.6-21.4 s: the rested moon comes back in a nightcap and the beam switches off.
  showLine(t, "#l5", 17.6, 21.4);
  t.set("#cap", { opacity: 1 }, 17.4);
  t.set("#moon", { rotation: 0 }, 17.4);
  t.to("#moon", { y: 0, x: 0, duration: 1.7, ease: "back.out(1.3)" }, 17.5);
  t.to("#beamUp", { opacity: 0, duration: 0.6 }, 17.9);
  t.to("#spot", { opacity: 0, duration: 0.6 }, 18.4);
  t.to("#dark", { opacity: 0, duration: 0.6 }, 17.9);
  t.to("#lamp", { attr: { fill: "#5b6796" }, duration: 0.3 }, 18.4);
  t.to("#eyesShut", { opacity: 0, duration: 0.1 }, 19.0);
  t.to("#eyesOpen", { opacity: 1, duration: 0.1 }, 19.0);
  t.to("#lhEyes", { scaleY: 0.15, y: 0, svgOrigin: "828 962", duration: 0.12, repeat: 1, yoyo: true }, 20.0);
  t.to("#eyesOpen", { scaleY: 0.12, svgOrigin: "420 425", duration: 0.12, repeat: 1, yoyo: true }, 20.5);

  // 21.4-25 s: the sun peeks over the water and everyone freezes.
  showLine(t, "#l6", 21.4, 25.2);
  t.to("#dawnSky", { opacity: 0.85, duration: 1.4 }, 21.4);
  t.to("#stars", { opacity: 0, duration: 1.0 }, 21.4);
  t.to("#sun", { y: 0, duration: 1.1, ease: "back.out(1.6)" }, 21.9);
  t.to("#sunEye", { x: 14, y: -12, duration: 0.3 }, 23.2);
  t.to("#moon", { y: -34, duration: 0.18, ease: "power2.out" }, 23.4);
  t.to("#mouth", { attr: { rx: 14, ry: 18 }, duration: 0.15 }, 23.4);
  t.to("#lhEyes", { x: -9, duration: 0.2 }, 23.5);

  t.fromTo("#waves", { x: 0 }, { x: 46, duration: 2.5, repeat: 9, yoyo: true, ease: "sine.inOut" }, 0);
  return t;
}

drawStars();
drawTown();
window.__timelines = window.__timelines || {};
window.__timelines["sleepy-moon"] = buildStory();
