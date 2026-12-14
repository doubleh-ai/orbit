// Joints are specified in the 320px preview grid. Eye coordinates can
// optionally use the illustration's original crop for precise placement.
type Eye = [x: number, y: number, rx: number, ry: number, angle: number];
type Joint = {
  root: [number, number];
  region: Region;
  swing: (t: number) => number;
  exclude?: (x: number, y: number) => boolean;
};
type Region = {
  bounds: [number, number, number, number];
  weight: (x: number, y: number) => number;
};

function ease(value: number) {
  const t = Math.max(0, Math.min(1, value));
  return t * t * (3 - 2 * t);
}

// Keep the center rigid. Across the attachment, ease the rotation back
// to zero so that a single continuous contour joins the stationary fur.
function oval(x: number, y: number, rx: number, ry = rx, rigid = .2): Region {
  return {
    bounds: [x - rx, y - ry, x + rx, y + ry],
    weight: (u, v) => ease((1 - Math.hypot((u - x) / rx, (v - y) / ry)) / (1 - rigid)),
  };
}

function band(left: number, top: number, right: number, bottom: number, feather: number): Region {
  return {
    bounds: [left, top, right, bottom],
    weight: (u, v) => ease(Math.min(u - left, v - top, right - u, bottom - v) / feather),
  };
}

type Drawing = {
  bounds?: [number, number, number, number];
  eyes?: Eye[];
  lids?: [string, string] | [string, string, string];
  blink?: number;
  doze?: (t: number) => number;
  accent?: (ctx: CanvasRenderingContext2D, t: number, angles: number[]) => void;
  joints: Joint[];
};

const pulse = (t: number, start: number, rise: number, hold: number, fall: number) => {
  const u = t - start;
  if (u < 0 || u >= rise + hold + fall) return 0;
  const phase = u < rise ? u / rise : Math.min(1, (rise + hold + fall - u) / fall);
  return phase * phase * (3 - 2 * phase);
};

const polarShoulder: [number, number] = [119, 153];

// In the paw's local frame, the flake slows down, lands just above the
// pads and melts. Keep its entire path inside the arm's redraw region.
function catchSnow(ctx: CanvasRenderingContext2D, t: number, [angle]: number[]) {
  const u = t % 4;
  const drift = 1 - ease((u - .14) / 1.22);
  const melt = ease((u - 1.66) / .69);
  if (drift === 1 || melt === 1) return;
  const [x, y] = polarShoulder;
  const dx = 61 - x, dy = 81 - y;
  const sway = (t < 4 ? 1 : -1) * 13 * Math.sin(2 * Math.PI * drift);
  ctx.save();
  ctx.translate(
    x + dx * Math.cos(angle) - dy * Math.sin(angle) + sway,
    y + dx * Math.sin(angle) + dy * Math.cos(angle) - 65 * drift,
  );
  ctx.rotate(angle + drift * 2);
  ctx.scale(1 - melt * .8, 1 - melt * .8);
  ctx.globalAlpha = ease((u - .14) / .28) * (1 - melt);
  ctx.strokeStyle = "#77b8e0";
  ctx.lineWidth = 1.9;
  ctx.lineCap = "round";
  ctx.beginPath();
  for (let i = 0; i < 6; i++) {
    ctx.moveTo(0, 0);
    ctx.lineTo(0, 10);
    ctx.moveTo(-2.8, 8);
    ctx.lineTo(0, 5);
    ctx.lineTo(2.8, 8);
    ctx.rotate(Math.PI / 3);
  }
  ctx.stroke();
  ctx.restore();
}

const drawings: Partial<Record<string, Drawing>> = {
  polarbear: {
    eyes: [[157, 61, 5.5, 8.4, .69], [185.5, 80.5, 11.8, 12.4, .69]],
    lids: ["#ffedd8", "#fff1df", "#563527"],
    doze: t => pulse(t, 1.53, .19, .32, .32) + pulse(t, 5.42, .17, .15, .26),
    joints: [{
      root: polarShoulder,
      region: {
        bounds: [0, 0, 140, 187],
        weight: (x, y) => ease(Math.min(187 - y, 140 - x, 112 + Math.max(0, y - 106) * .75 - x) / 36),
      },
      swing: t => (t < 4 ? .235 : .17) * pulse(t % 4, .03, 1.19, .42, 1.51)
        - .044 * pulse(t % 4, 1.33, .19, 0, .36),
    }],
    accent: catchSnow,
  },
  aby: {
    bounds: [257, 25, 980, 1228],
    eyes: [[638, 404, 66, 49, -.08], [804, 346, 43, 46, -.37]],
    lids: ["#df9758", "#f5c383"], blink: .36,
    joints: [{
      root: [96, 245], region: band(24, 96, 166, 253, 29),
      exclude: (x, y) => x > Math.min(127, y - 4, 199 - .45 * y),
      swing: t => -.153 * pulse(t, 0, 1.06, .04, 1.4) - .105 * pulse(t, 2.54, .75, .04, 1.21)
        - .166 * pulse(t, 4.9, 1.4, .08, 1.35),
    }, {
      root: [130, 101], region: oval(93, 63, 62),
      swing: t => -.145 * pulse(t, .55, .14, .04, .34) - .08 * pulse(t, 4.32, .12, 0, .25),
    }],
  },
  devon: {
    bounds: [90, 187, 1190, 1105],
    eyes: [[356, 568, 87, 80, .15], [617, 565, 82, 81, -.18]],
    lids: ["#ae9184", "#95786b"], blink: .30,
    joints: [{
      root: [66, 109], region: oval(35, 56, 70),
      swing: t => -.209 * pulse(t, .12, .16, .065, .34) - .083 * pulse(t, .72, .1, 0, .25)
        - .1 * pulse(t, 5.07, .16, 0, .29),
    }, {
      root: [181, 101], region: oval(199, 53, 59),
      swing: t => .092 * pulse(t, .28, .26, .06, .45) + .146 * pulse(t, 3.16, .17, .11, .26),
    }],
  },
  // Tucked into her tail, Bluegold dozes with her chin on both paws.
  bluegold: {
    bounds: [668, 767, 1207, 1143],
    eyes: [[794, 970, 36, 31, -.17], [898, 935, 32, 32, -.34]],
    lids: ["#f9e6ce", "#ffefdb"],
    doze: t => pulse(t, .64, .69, 2.75, .76) + pulse(t, 5.52, .41, .23, .58),
    joints: [{
      root: [51, 137], region: oval(30, 104, 47),
      swing: t => -.09 * pulse(t,.14,.2,.04,.45) - .11 * pulse(t,2.58,.18,.03,.42)
        - .056 * pulse(t,3.05,.15,0,.36) - .073 * pulse(t,6.22,.27,.04,.42),
    }],
  },
  // Lean into the front paws, then let the high ringed tail catch up.
  cheetahcub: {
    joints: [{
      root: [257, 107], region: band(170, -16, 341, 109, 29),
      swing: t => .22 * pulse(t,.24,.28,.06,.61) - .21 * pulse(t,.95,.37,.06,.66) + .16 * pulse(t,4.2,.45,.04,.42),
    }, {
      root: [158, 212], region: band(10, 80, 213, 257, 39),
      swing: t => -.105 * pulse(t,.06,.33,.13,.56) - .056 * pulse(t,1.08,.2,.05,.3) - .08 * pulse(t,4,.57,.04,.54),
    }],
  },
  // The Westie's two front feet stay planted as the head and tail respond.
  westie: {
    bounds: [265, 46, 1019, 1206],
    joints: [{
      root: [149, 161], region: band(-17, -20, 330, 176, 32),
      swing: t => -.175 * pulse(t,.08,.55,.24,.63) + .061 * pulse(t,1.51,.2,.06,.49)
        - .135 * pulse(t,4.2,.38,.14,.59),
    }, {
      root: [215, 220], region: oval(242, 185, 44, 40, .42),
      swing: t => Math.sin(t * Math.PI * 4.6) * (.19 * pulse(t,.32,.19,1.26,.42) + .145 * pulse(t,4.38,.23,.87,.5)),
    }],
  },
  // Muzzle lifts twice in quick succession, with a longer third sniff.
  schnauzer: {
    joints: [{
      root: [195, 139], region: band(82, -16, 316, 153, 29),
      swing: t => -.132 * pulse(t,.13,.18,.04,.29) - .088 * pulse(t,.7,.16,.06,.34) - .165 * pulse(t,3.84,.5,.32,.74),
    }],
  },
  // The head tips back and the loose ribbon follows, slightly late.
  iggy: {
    joints: [{
      root: [134, 117], region: band(24, -20, 243, 128, 24),
      swing: t => .154 * pulse(t,.11,.56,.37,.51) - .072 * pulse(t,2,.48,.06,.5) + .093 * pulse(t,4.55,.38,.19,.73),
    }, {
      root: [151, 140], region: oval(177, 146, 29, 33, .38),
      swing: t => -.22 * pulse(t,.47,.29,.1,.65) - .1 * pulse(t,1.52,.21,0,.45) - .17 * pulse(t,4.96,.3,.08,.6),
    }],
  },
  golden: {
    joints: [{
      root: [246, 149], region: band(160, -8, 350, 153, 32),
      exclude: (x, y) => x < Math.min(221, .65 * y + 146),
      swing: t => Math.sin(t * Math.PI * 2.5) * (.065 + .102 * pulse(t,.06,.5,1.6,.65) + .083 * pulse(t,4.1,.51,1.2,.84)),
    }],
  },
  // The Dachshund steps forward, then flicks its tail.
  dachshund: {
    joints: [{
      root: [211, 222], region: oval(253, 214, 50, 43, .47),
      swing: t => -.31 * pulse(t,.13,.23,.08,.38) - .17 * pulse(t,.85,.28,.06,.49) - .25 * pulse(t,4.26,.3,.06,.55),
    }, {
      root: [51, 149], region: oval(35, 108, 52, 53, .5),
      swing: t => -.225 * pulse(t,.27,.24,.04,.45) - .125 * pulse(t,1,.25,0,.42) - .21 * pulse(t,4.48,.26,0,.46),
    }],
  },
  shepherd: {
    joints: [{
      root: [159, 66], region: oval(184, 62, 36),
      swing: t => -.35 * pulse(t,.16,.21,.27,.64) - .17 * pulse(t,1.37,.17,.06,.37) - .34 * pulse(t,5.05,.3,.4,.59),
    }, {
      root: [94, 79], region: oval(94, 24, 53),
      swing: t => .098 * pulse(t,.04,.19,.58,.37) - .16 * pulse(t,3.48,.17,.09,.36),
    }],
  },
  ragdoll: {
    eyes: [[207,117,17,13,-.07],[253,103,12,13,-.45]], lids: ["#c5a997","#ecd0b5"], blink:.86,
    joints: [{
      root: [83, 257], region: oval(123, 281, 114, 48, .28),
      swing: t => -.08 * pulse(t,.12,.67,.16,.96) + .068 * pulse(t,2.28,.8,.12,.91) - .051 * pulse(t,5,.62,.1,.88),
    }],
  },
  siamese: {
    joints: [{
      root: [117, 142], region: band(-8, 22, 168, 139, 31),
      // Pass between the paw and the two fine whisker tips.
      exclude: (x, y) => x > .46 * y + 56.6 + .2 * Math.max(0, y - 87),
      swing: t => -.33 * pulse(t,.09,.14,.062,.48) - .25 * pulse(t,.89,.12,.028,.39) - .36 * pulse(t,3.92,.16,.22,.73),
    }],
  },
  tuxedo: {
    eyes: [[212,105,15,15,-.05]], lids: ["#49332c","#5a4339","#241513"], blink:.43,
    joints: [{
      root: [128, 199], region: oval(134, 176, 37, 36, .3),
      swing: t => -.168 * pulse(t,.14,.31,.04,.37) - .129 * pulse(t,.91,.3,.028,.39) - .105 * pulse(t,4.3,.54,.04,.42),
    }],
  },
  ginger: {
    joints: [{
      root: [257, 212], region: oval(264, 178, 47, 46, .31),
      swing: t => .18 * pulse(t,.13,.25,.06,.37) + .17 * pulse(t,.99,.23,.06,.43) + .151 * pulse(t,4.12,.23,.02,.41),
    }, {
      root: [148, 245], region: oval(151, 207, 52, 51, .32),
      swing: t => -.158 * pulse(t,.51,.25,.024,.36) - .16 * pulse(t,1.44,.28,.03,.38) - .14 * pulse(t,4.64,.28,.03,.39),
    }],
  },
  mainecoon: {
    eyes: [[164,106,18,12,.06],[210,105,14,13,-.05]], lids: ["#e3bb93","#fce1b9"], blink:.55,
    joints: [{
      root: [132, 74], region: oval(116, 23, 57),
      swing: t => -.195 * pulse(t,.11,.39,.33,.43) - .092 * pulse(t,3.43,.22,.19,.63),
    }, {
      root: [215, 72], region: oval(230, 23, 56),
      swing: t => .21 * pulse(t,.14,.35,.39,.57) + .11 * pulse(t,3.61,.21,.09,.49),
    }],
  },
  bengal: {
    joints: [{
      root: [179, 217], region: oval(214, 245, 49, 47, .49),
      swing: t => -.29 * pulse(t,.07,.65,.12,.44) - .155 * pulse(t,1.64,.47,.08,.31) - .27 * pulse(t,4.8,.71,.22,.75),
    }, {
      root: [61, 112], region: band(-16, -22, 166, 112, 27),
      exclude: (x, y) => x > 129 && y > 58,
      swing: t => -.14 * pulse(t,.3,.65,.1,.98) + .038 * pulse(t,2.52,.57,0,.87) - .119 * pulse(t,4.29,.6,.11,1.2),
    }],
  },
  cheetah: {
    joints: [{
      root: [154, 110], region: band(154, 60, 234, 126, 22),
      exclude: (x, y) => x >= 205 || (x > 190 && y > 118),
      swing: t => -.17 * pulse(t,.13,.24,.2,.51) + .075*Math.sin(t*Math.PI*2) - .2 * pulse(t,3.6,.53,.45,.74),
    }, {
      root: [255, 137], region: band(175, 0, 352, 133, 36),
      exclude: (x, y) => x < 205 || (x < 246 && y > 115),
      swing: t => .12 * Math.sin(t * Math.PI / 2),
    }],
  },
  tiger: {
    joints: [{
      root: [238, 239], region: oval(262, 179, 55, 63, .47),
      swing: t => .23 * pulse(t,.13,.29,.04,.35) + .11 * pulse(t,.9,.25,.05,.4) + .18 * pulse(t,4.32,.4,.08,.67),
    }, {
      root: [112, 199], region: oval(83, 162, 49, 56, .37),
      swing: t => -.137 * pulse(t,.23,.31,.31,.61) - .115 * pulse(t,3.68,.38,.18,.57),
    }],
  },
  snowleopard: {
    eyes: [[155,124,23,11,-.27],[215,97,20,12,-.61]],lids:["#eed8be","#f8e8d0"],blink:1.26,
    joints: [{
      root: [140, 194], region: oval(151, 172, 50, 36, .27),
      swing: t => .105 * pulse(t,.12,.7,.28,.87) + .065 * pulse(t,5.2,.77,.18,.84),
    }, {
      root: [249, 159], region: oval(244, 142, 38, 29, .3),
      swing: t => -.065 * pulse(t,1,.47,.2,.78) - .085 * pulse(t,4.55,.49,.31,.85),
    }],
  },
  giraffe: {
    joints: [{
      root: [157, 146], region: band(10, -30, 310, 166, 30),
      swing: t => -.205 * pulse(t,.19,.68,.26,.9) + .126 * pulse(t,2.53,.51,.11,.64) - .12 * pulse(t,5.1,.74,.12,.8),
    }],
  },
};

export const hasInkMotion = (id: string) => Object.prototype.hasOwnProperty.call(drawings, id);

// Upper and lower eyelids travel different distances over the original eye.
// Only their contours change. Eyes, cheeks, paws on the ground and clothing
// never change scale, and the closing stroke follows the angle of each face.
function eyelid(ctx: CanvasRenderingContext2D, eye: Eye, colors: string[], amount: number) {
  if (amount <= .004) return;
  const [x, y, rx, ry, angle] = eye;
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.scale(rx, ry);
  // Fade only beyond the iris. At the edge the original fur shows through.
  ctx.globalAlpha = Math.min(amount * 9, 1);
  const wash = ctx.createRadialGradient(.06, .48, .12, 0, 0, 1.29);
  wash.addColorStop(0, colors[1]);
  wash.addColorStop(.72, colors[0]);
  wash.addColorStop(.83, colors[0] + "cf");
  wash.addColorStop(1, colors[0] + "00");
  const edge = .12 * amount;
  const curve = .36 * amount;
  for (const sign of [-1, 1]) {
    const rim = edge + sign * (1 - amount) * .48;
    const control = edge + curve + sign * (1 - amount) * 1.58;
    ctx.beginPath();
    ctx.moveTo(-1.3, rim);
    ctx.bezierCurveTo(-.46, control, .46, control, 1.3, rim);
    ctx.lineTo(1.3, sign * 1.3);
    ctx.lineTo(-1.3, sign * 1.3);
    ctx.closePath();
    ctx.fillStyle = wash;
    ctx.fill();
    // Fixed short brush strokes keep the lids from looking glossy as they close.
    ctx.save();
    ctx.clip();
    ctx.beginPath();
    for (let i = 0; i < 79; i++) {
      const u = Math.sin(i * 2.4) * Math.sqrt(i / 79);
      const v = Math.cos(i * 2.4) * Math.sqrt(i / 79);
      ctx.moveTo(u, v);
      ctx.lineTo(u + .07 + .035 * v, v - .038 + u * .036);
    }
    ctx.strokeStyle = "rgba(108, 55, 27, .12)";
    ctx.lineWidth = .026;
    ctx.stroke();
    ctx.restore();
  }
  ctx.beginPath();
  const rim = edge - (1 - amount) * .48;
  const bend = edge + curve - (1 - amount) * 1.58;
  ctx.moveTo(-1, rim);
  ctx.bezierCurveTo(-.56, bend - .09, .56, bend - .09, 1, rim);
  ctx.bezierCurveTo(.56, bend + .1, -.56, bend + .1, -1, rim);
  ctx.fillStyle = colors[2] ?? "#442c24";
  ctx.fill();
  ctx.restore();
}

// Cache the unposed pixels once. All parts read from that same drawing,
// so a returning paw cannot leave an imprint from the previous frame.
function bindPose(ctx: CanvasRenderingContext2D, joints: Joint[]) {
  const { width, height } = ctx.canvas;
  const scale = width / 320;
  const rects = joints.map(({ region: { bounds: [l, t, r, b] } }) => ({
    left: Math.max(0, l * scale), top: Math.max(0, t * scale),
    right: Math.min(width, r * scale), bottom: Math.min(height, b * scale),
  }));
  const x = Math.min(...rects.map(r => r.left)), y = Math.min(...rects.map(r => r.top));
  const w = Math.max(...rects.map(r => r.right)) - x, h = Math.max(...rects.map(r => r.bottom)) - y;
  const frame = ctx.getImageData(x, y, w, h);
  const dst = frame.data;
  const base = dst.slice();
  const layers = joints.map(({ root, region, exclude }, i) => {
    const src = exclude ? base.slice() : base;
    const { left, top, right, bottom } = rects[i];
    const weights = new Float32Array((right - left) * (bottom - top));
    for (let v = top; v < bottom; v++) for (let u = left; u < right; u++) {
      const a = u / scale, b = v / scale;
      // Nearby whiskers, scarves and ears stay in the base. Also remove
      // them from the moving sampler so they cannot appear a second time.
      const alpha = ((v - y) * w + u - x) * 4 + 3;
      if (exclude?.(a, b)) {
        src[alpha] = 0;
        continue;
      }
      weights[(v - top) * (right - left) + u - left] = region.weight(a, b);
    }
    return {
      left: left - x, top: top - y, right: right - x, bottom: bottom - y,
      px: root[0] * scale - x, py: root[1] * scale - y, weights, src,
    };
  });

  return (angles: number[]) => {
    dst.set(base);
    layers.forEach(({ left, top, right, bottom, px, py, weights, src }, i) => {
      const radians = angles[i];
      if (Math.abs(radians) <= .0001) return;
      const cosFull = Math.cos(radians), sinFull = Math.sin(radians);
      for (let v = top; v < bottom; v++) for (let u = left; u < right; u++) {
        const pos = v * w + u, weight = weights[(v - top) * (right - left) + u - left];
        if (!weight) continue;
        const angle = radians * weight;
        const cos = weight === 1 ? cosFull : Math.cos(angle);
        const sin = weight === 1 ? sinFull : Math.sin(angle);
        const sx = Math.min(w - 1, Math.max(0, px + (u - px) * cos + (v - py) * sin));
        const sy = Math.min(h - 1, Math.max(0, py - (u - px) * sin + (v - py) * cos));
        const ix = Math.min(w - 2, Math.floor(sx)), iy = Math.min(h - 2, Math.floor(sy));
        const fx = sx - ix, fy = sy - iy;
        // Alpha-weighted sampling prevents dark fringes on the outer hairs.
        const a = (iy * w + ix) * 4, b = a + w * 4;
        const tl = (1 - fx) * (1 - fy) * src[a + 3], tr = fx * (1 - fy) * src[a + 7];
        const bl = (1 - fx) * fy * src[b + 3], br = fx * fy * src[b + 7];
        const alpha = tl + tr + bl + br;
        dst[pos * 4 + 3] = alpha;
        if (alpha < .5) continue;
        for (let channel = 0; channel < 3; channel++) {
          dst[pos * 4 + channel] = (src[a + channel] * tl + src[a + 4 + channel] * tr
            + src[b + channel] * bl + src[b + 4 + channel] * br) / alpha;
        }
      }
    });
    ctx.putImageData(frame, x, y);
  };
}

export function animateInk(id: string, canvas: HTMLCanvasElement, source: HTMLImageElement, daily: boolean) {
  const art = drawings[id];
  const ctx = canvas.getContext("2d");
  if (!art || !ctx || !window.IntersectionObserver) return;
  const [left, top, right, bottom] = art.bounds ?? [0, 0, 319, 319];
  const span = art.bounds ? (Math.max(right - left, bottom - top) + 1) / .89 : 320;
  const x = (left + right + 1 - span) / 2;
  const y = (top + bottom + 1 - span) / 2;
  const size = 640;
  const k = size / span;
  let pose: ReturnType<typeof bindPose> | undefined;
  let lastAngles: number[] = [], lastBlink = 0;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let visible = false, frame = 0, timer = 0, start = 0, nextBlink = 1.2, last = -1;
  const pace = .94 + Math.random() * .12;
  const draw = (now: number) => {
    frame = 0;
    if (!start) start = now;
    const seconds = (now - start) / 1000;
    const tick = Math.floor(seconds * 36);
    if (tick !== last) {
      last = tick;
      const t = seconds * pace % 8;
      const d = art.blink ?? 0;
      if (d && seconds > nextBlink + d) nextBlink = seconds + 2.4 + Math.random() * 3.2;
      const blink = art.doze?.(t) ?? (d && pulse(seconds, nextBlink, d * .34, d * .16, d * .5));
      const angles = art.joints.map(j => j.swing(t));
      const active = blink > .004 || angles.some(a => Math.abs(a) > .0001);
      if (!active && canvas.hidden) {
        timer = window.setTimeout(() => { timer = 0; frame = requestAnimationFrame(draw); }, 60);
        return;
      }
      if (!art.accent && active && !canvas.hidden && blink === lastBlink && angles.every((a, i) => a === lastAngles[i])) {
        frame = requestAnimationFrame(draw);
        return;
      }
      if (canvas.width !== size) canvas.width = canvas.height = size;
      const g = ctx;
      // Copy the base at 1:1, including during modal entry. Only articulated
      // parts are resampled, so stationary paws keep their exact pixels.
      if (!pose || lastBlink || blink) {
        g.setTransform(1, 0, 0, 1, 0, 0);
        g.clearRect(0, 0, size, size);
        g.drawImage(source, 0, 0);
        pose ??= bindPose(g, art.joints);
      }
      pose(angles);
      if (art.accent) {
        g.setTransform(size / 320, 0, 0, size / 320, 0, 0);
        art.accent(g, t, angles);
      }
      if (blink && art.eyes && art.lids) {
        g.setTransform(k, 0, 0, k, -x * k, -y * k);
        for (const eye of art.eyes) eyelid(g, eye, art.lids, blink);
      }
      lastBlink = blink;
      lastAngles = angles;
      canvas.hidden = !active;
    }
    frame = requestAnimationFrame(draw);
  };
  function update() {
    const covered = daily && document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]');
    if (visible && !document.hidden && !reduced.matches && !covered && source.naturalWidth === size && source.naturalHeight === size && source.dataset.fallback !== "true") {
      if (!frame && !timer) frame = requestAnimationFrame(draw);
    } else {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      frame = timer = start = 0;
      nextBlink = 1.2;
      last = -1;
      pose = undefined;
      canvas.hidden = true;
    }
  }
  const observer = new IntersectionObserver(entries => { visible = entries[0].isIntersecting; update(); });
  const overlays = new MutationObserver(update);
  observer.observe(source);
  if (daily) overlays.observe(document.body, { childList: true, subtree: true, attributeFilter: ["open", "aria-modal"] });
  source.addEventListener("load", update);
  document.addEventListener("visibilitychange", update);
  reduced.addEventListener("change", update);
  return () => {
    observer.disconnect();
    overlays.disconnect();
    source.removeEventListener("load", update);
    document.removeEventListener("visibilitychange", update);
    reduced.removeEventListener("change", update);
    cancelAnimationFrame(frame);
    clearTimeout(timer);
    canvas.hidden = true;
  };
}
