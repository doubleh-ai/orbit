import { useEffect, useRef } from "react";
import { CompanionArtwork, legacyPortrait } from "./CompanionArtwork";
import "../styles/companion-motion.css";

const motionRoot = "/companions/motion";
type MotionDefinition = {
  still: string;
  stillMedallion?: string;
  legacyStill?: { extension: "png" | "webp"; medallion?: true };
  portrait?: true;
  frame?: "4:3";
  closeupLabel: string;
  idle: string;
  gestures: readonly string[];
  idleCycles: readonly [number, number];
  adaptiveDaily?: true;
};

const fourByThreeMotion = {
  still: "standing.webp",
  stillMedallion: "standing-medallion.webp",
  legacyStill: { extension: "webp", medallion: true },
  portrait: true,
  frame: "4:3",
  idle: "idle",
  idleCycles: [1, 2],
  adaptiveDaily: true,
} as const;

const motionByAnimal = {
  westie: {
    still: "standing.png", legacyStill: { extension: "png" }, closeupLabel: "westieCloseup",
    idle: "tail", gestures: ["head", "stretch"], idleCycles: [3, 6],
  },
  devon: {
    still: "seated.png", stillMedallion: "seated-medallion.webp", legacyStill: { extension: "webp" },
    portrait: true, closeupLabel: "devonCloseup",
    idle: "idle", gestures: ["wash", "stretch"], idleCycles: [1, 2], adaptiveDaily: true,
  },
  schnauzer: {
    still: "standing.webp", stillMedallion: "standing-medallion.webp", legacyStill: { extension: "png" },
    portrait: true, closeupLabel: "schnauzerCloseup",
    idle: "idle", gestures: ["sniff", "listen"], idleCycles: [1, 2], adaptiveDaily: true,
  },
  cheetahcub: {
    ...fourByThreeMotion, closeupLabel: "cheetahcubCloseup", gestures: ["pounce", "tail"],
  },
  bluegold: {
    ...fourByThreeMotion, closeupLabel: "bluegoldCloseup", gestures: ["knead", "tuck"],
  },
  aby: {
    ...fourByThreeMotion, closeupLabel: "abyCloseup", gestures: ["reach", "turn"],
  },
} satisfies Record<string, MotionDefinition>;

type MotionAnimal = keyof typeof motionByAnimal;
type Codec = "webm" | "mov";
export type CompanionMotionMode = "still" | "daily" | "closeup";

export function hasCompanionMotion(animal: string): animal is MotionAnimal {
  return Object.prototype.hasOwnProperty.call(motionByAnimal, animal);
}

export function getCompanionMotion(animal: string): MotionDefinition | undefined {
  return hasCompanionMotion(animal) ? motionByAnimal[animal] : undefined;
}

function motionAssetUrl(animal: string, file: string): string {
  return `${motionRoot}/${animal}/v1/${file}`;
}

export function companionMotionPortraitUrl(animal: string): string | undefined {
  if (getCompanionMotion(animal)?.portrait) return motionAssetUrl(animal, "portrait.webp");
}

async function hasAlpha(codec: Codec): Promise<boolean> {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  let timer = 0;
  try {
    await new Promise<void>((resolve, reject) => {
      timer = window.setTimeout(reject, 3000);
      video.onloadeddata = () => resolve();
      video.onerror = reject;
      video.src = motionAssetUrl("westie", `alpha.${codec}`);
    });
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 32;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) return false;
    for (let i = 0; i < 8; i++) {
      ctx.clearRect(0, 0, 32, 32);
      ctx.drawImage(video, 0, 0, 32, 32);
      const pixels = ctx.getImageData(0, 0, 32, 32).data;
      if (pixels[3] < 8 && pixels.some((value, index) => index % 4 === 3 && value > 248)) return true;
      // A decoded frame may reach the canvas after loadeddata.
      if (!i) video.currentTime = 0.01;
      await new Promise(resolve => window.setTimeout(resolve, 40));
    }
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
    video.onloadeddata = video.onerror = null;
    video.removeAttribute("src");
    video.load();
  }
  return false;
}

let codecCheck: Promise<Codec | undefined> | undefined;
async function chooseCodec(): Promise<Codec | undefined> {
  for (const codec of ["webm", "mov"] as const) {
    if (await hasAlpha(codec)) return codec;
  }
  codecCheck = undefined;
}

function resetVideo(video: HTMLVideoElement) {
  video.onended = video.onerror = video.ontimeupdate = null;
  video.removeAttribute("data-current");
  video.pause();
  video.preload = "none";
  if (video.hasAttribute("src")) {
    video.removeAttribute("src");
    video.load();
  }
}

function startPlayer(
  host: HTMLSpanElement,
  videos: [HTMLVideoElement, HTMLVideoElement],
  animal: string,
  motion: MotionDefinition,
  mode: "daily" | "closeup",
) {
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let visible = false;
  let active = false;
  let generation = 0;
  let current: HTMLVideoElement | undefined;
  let stopWatchingFrame: (() => void) | undefined;
  let gesture = Math.floor(Math.random() * motion.gestures.length);

  function release() {
    generation++;
    stopWatchingFrame?.();
    stopWatchingFrame = undefined;
    current = undefined;
    host.removeAttribute("data-playing");
    videos.forEach(resetVideo);
  }

  async function play(clip: string) {
    const id = ++generation;
    stopWatchingFrame?.();
    stopWatchingFrame = undefined;
    const codec = await (codecCheck ??= chooseCodec());
    if (!codec || id !== generation) return;

    const displayPixels = host.clientWidth * window.devicePixelRatio;
    const highDensityDaily = motion.adaptiveDaily && displayPixels > 320;
    const size = mode === "closeup" || highDensityDaily ? 512 : 256;
    const video = current === videos[0] ? videos[1] : videos[0];
    const isIdle = clip === motion.idle;
    const [minCycles, maxCycles] = motion.idleCycles;
    let loopsRemaining = isIdle ? minCycles + Math.floor(Math.random() * (maxCycles - minCycles + 1)) : 0;
    let previousTime = -1;
    const nextClip = isIdle ? motion.gestures[gesture] : motion.idle;
    const url = (name: string) => motionAssetUrl(animal, `${name}-${size}.${codec}`);

    function showFrame() {
      const outgoing = current;
      current = video;
      video.dataset.current = "";
      host.dataset.playing = clip;
      if (outgoing) resetVideo(outgoing);
    }

    function updatePlayback() {
      if (current !== video || id !== generation) return;
      const time = video.currentTime;
      if (video.loop && time < previousTime) {
        loopsRemaining--;
        if (loopsRemaining === 1) video.loop = false;
      }
      previousTime = time;
      // Warm the next clip near the end so a remote fetch never blanks the last pose.
      if (!video.loop && video.duration - time < 3) {
        const standby = video === videos[0] ? videos[1] : videos[0];
        if (!standby.hasAttribute("src")) {
          standby.preload = "auto";
          standby.src = url(nextClip);
        }
      }
    }

    function fail() {
      if (id !== generation) return;
      if (!isIdle && current && current !== video) {
        resetVideo(video);
        void play(motion.idle);
      } else {
        release();
      }
    }

    video.loop = isIdle && loopsRemaining > 1;
    video.ontimeupdate = updatePlayback;
    video.onended = () => {
      if (id !== generation) return;
      if (current !== video) {
        fail();
        return;
      }
      if (isIdle) {
        gesture = (gesture + 1) % motion.gestures.length;
      }
      void play(nextClip);
    };
    video.onerror = fail;
    if (video.getAttribute("src") !== url(clip) || video.error) video.src = url(clip);

    try {
      if (typeof video.requestVideoFrameCallback === "function") {
        const frameId = video.requestVideoFrameCallback(() => {
          if (id !== generation) return;
          // Keep the previous video and its pixels until the incoming frame is composited.
          if (current !== video) showFrame();
        });
        stopWatchingFrame = () => video.cancelVideoFrameCallback(frameId);
        await video.play();
      } else {
        await video.play();
        if (id !== generation) return;
        const frameId = requestAnimationFrame(() => {
          if (id !== generation) return;
          showFrame();
        });
        stopWatchingFrame = () => cancelAnimationFrame(frameId);
      }
    } catch {
      fail();
    }
  }

  function update() {
    const covered = mode === "daily" && document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]');
    const shouldPlay = visible && !document.hidden && !reduced.matches && !covered;
    if (active === shouldPlay) return;
    active = shouldPlay;
    if (active) void play(motion.idle);
    else release();
  }
  function retryAfterReconnect() {
    if (active && videos.every(video => !video.hasAttribute("src"))) void play(motion.idle);
  }
  const observer = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); });
  observer.observe(host);
  const overlays = new MutationObserver(update);
  if (mode === "daily") overlays.observe(document.body, {
    childList: true, subtree: true, attributeFilter: ["open", "role", "aria-modal"],
  });
  window.addEventListener("online", retryAfterReconnect);
  document.addEventListener("visibilitychange", update);
  reduced.addEventListener("change", update);
  return () => {
    observer.disconnect();
    overlays.disconnect();
    window.removeEventListener("online", retryAfterReconnect);
    document.removeEventListener("visibilitychange", update);
    reduced.removeEventListener("change", update);
    release();
  };
}

export function CompanionMotion({ animal, motion, mode, medallion }: {
  animal: string;
  motion: MotionDefinition;
  mode: CompanionMotionMode;
  medallion: boolean;
}) {
  const frame = useRef<HTMLSpanElement>(null);
  const first = useRef<HTMLVideoElement>(null);
  const second = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const host = frame.current;
    if (!host || !first.current || !second.current || mode === "still" || !window.IntersectionObserver) return;
    return startPlayer(host, [first.current, second.current], animal, motion, mode);
  }, [animal, motion, mode]);

  const { still, stillMedallion, legacyStill } = motion;
  const showMedallion = medallion && mode === "still";
  const poster = showMedallion && stillMedallion ? stillMedallion : still;
  const legacyShape = showMedallion && legacyStill?.medallion ? "medallion" : "floating";
  const fallback = legacyStill && `/companions/cutouts/${legacyShape}/full_sit_cel_${animal}.${legacyStill.extension}`;
  return <span className="companion-motion" ref={frame} aria-hidden="true">
    <CompanionArtwork sources={[motionAssetUrl(animal, poster), ...(fallback ? [fallback] : []), legacyPortrait(animal)]} />
    {mode !== "still" && <>
      <video ref={first} muted playsInline disablePictureInPicture preload="none" />
      <video ref={second} muted playsInline disablePictureInPicture preload="none" />
    </>}
  </span>;
}
