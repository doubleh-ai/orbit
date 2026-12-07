import { useEffect, useRef } from "react";
import type { Theme } from "../types";

interface CloudSpec {
  x: number;
  y: number;
  r: number;
  sx: number;
  sy: number;
  phase: number;
  lightRgb: string;
  lightAlpha: number;
  darkRgb: string;
  darkAlpha: number;
}

interface SparkleSpec {
  x: number;
  y: number;
  size: number;
  speed: number;
  phase: number;
  kind: "gold" | "mint";
}

const CLOUDS: CloudSpec[] = [
  { x: 0.16, y: 0.18, r: 0.42, sx: 0.24, sy: 0.2, phase: 0.2, lightRgb: "136, 204, 170", lightAlpha: 0.24, darkRgb: "110, 186, 152", darkAlpha: 0.18 },
  { x: 0.84, y: 0.2, r: 0.44, sx: -0.2, sy: 0.26, phase: 1.5, lightRgb: "248, 198, 134", lightAlpha: 0.28, darkRgb: "230, 178, 102", darkAlpha: 0.15 },
  { x: 0.78, y: 0.82, r: 0.46, sx: 0.18, sy: -0.22, phase: 2.8, lightRgb: "146, 206, 212", lightAlpha: 0.22, darkRgb: "88, 160, 168", darkAlpha: 0.15 },
  { x: 0.2, y: 0.84, r: 0.4, sx: -0.22, sy: -0.18, phase: 4.1, lightRgb: "244, 182, 168", lightAlpha: 0.2, darkRgb: "152, 136, 186", darkAlpha: 0.12 },
];

const SPARKLES: SparkleSpec[] = Array.from({ length: 18 }, (_, i) => ({
  x: ((i * 37 + 11) % 94 + 3) / 100,
  y: ((i * 53 + 7) % 90 + 5) / 100,
  size: 4.5 + (i % 4) * 2.2,
  speed: 0.9 + (i % 5) * 0.28,
  phase: i * 1.13,
  kind: i % 2 === 0 ? "gold" : "mint",
}));

function drawFourPointStar(ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number, color: string): void {
  const inner = r * 0.28;
  ctx.beginPath();
  ctx.moveTo(cx, cy - r);
  ctx.quadraticCurveTo(cx + inner * 0.6, cy - inner * 0.6, cx + r, cy);
  ctx.quadraticCurveTo(cx + inner * 0.6, cy + inner * 0.6, cx, cy + r);
  ctx.quadraticCurveTo(cx - inner * 0.6, cy + inner * 0.6, cx - r, cy);
  ctx.quadraticCurveTo(cx - inner * 0.6, cy - inner * 0.6, cx, cy - r);
  ctx.closePath();
  ctx.fillStyle = color;
  ctx.fill();
}

export function LoginAmbientCanvas({ theme }: { theme: Theme }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const themeRef = useRef<Theme>(theme);
  const redrawRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    themeRef.current = theme;
    redrawRef.current?.();
  }, [theme]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;

    const reducedQuery = typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : { matches: false };

    let width = 0;
    let height = 0;
    let rafId = 0;
    let running = false;
    const startTs = performance.now();

    let pointerTargetX = 0;
    let pointerTargetY = 0;
    let pointerX = 0;
    let pointerY = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const scale = 0.8 * dpr;
      width = Math.max(360, Math.round((window.innerWidth || 1280) * scale));
      height = Math.max(260, Math.round((window.innerHeight || 800) * scale));
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
    };

    const drawFrame = (now: number) => {
      const speedScale = reducedQuery.matches ? 0.35 : 1.0;
      const t = (now - startTs) * 0.001 * speedScale;
      pointerX += (pointerTargetX - pointerX) * 0.05;
      pointerY += (pointerTargetY - pointerY) * 0.05;

      const dark = themeRef.current === "dark";
      const diag = Math.hypot(width, height);

      // Base warm storybook gradient
      const bg = ctx.createLinearGradient(0, 0, width, height);
      if (dark) {
        bg.addColorStop(0.0, "#131b18");
        bg.addColorStop(0.52, "#17221d");
        bg.addColorStop(1.0, "#111715");
      } else {
        bg.addColorStop(0.0, "#fcfbf6");
        bg.addColorStop(0.48, "#f3f7f0");
        bg.addColorStop(1.0, "#fcf4e6");
      }
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, width, height);

      // Soft watercolor pasture & sky blooms
      for (const c of CLOUDS) {
        const cx = width * (c.x + Math.sin(t * c.sx + c.phase) * 0.05 + pointerX * 0.025);
        const cy = height * (c.y + Math.cos(t * c.sy + c.phase) * 0.045 + pointerY * 0.025);
        const radius = diag * c.r;
        const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
        const rgb = dark ? c.darkRgb : c.lightRgb;
        const alpha = dark ? c.darkAlpha : c.lightAlpha;
        grad.addColorStop(0.0, `rgba(${rgb}, ${alpha.toFixed(3)})`);
        grad.addColorStop(0.58, `rgba(${rgb}, ${(alpha * 0.42).toFixed(3)})`);
        grad.addColorStop(1.0, `rgba(${rgb}, 0)`);
        ctx.fillStyle = grad;
        ctx.fillRect(0, 0, width, height);
      }

      // Gentle twinkling 4-point companion catchlight stars
      for (const sp of SPARKLES) {
        const twinkle = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * sp.speed + sp.phase));
        const sx = width * (sp.x + pointerX * 0.015);
        const sy = height * (sp.y + Math.sin(t * 0.4 + sp.phase) * 0.012 + pointerY * 0.015);
        const r = sp.size * (0.85 + 0.25 * twinkle);
        const rgb = sp.kind === "gold"
          ? (dark ? "244, 206, 128" : "229, 164, 59")
          : (dark ? "152, 218, 186" : "66, 152, 122");
        const maxAlpha = dark ? 0.58 : 0.44;
        drawFourPointStar(ctx, sx, sy, r, `rgba(${rgb}, ${(maxAlpha * twinkle).toFixed(3)})`);
      }
    };

    const tick = (now: number) => {
      if (!running) return;
      drawFrame(now);
      rafId = window.requestAnimationFrame(tick);
    };

    const start = () => {
      if (document.hidden) {
        running = false;
        drawFrame(performance.now());
        return;
      }
      if (running) return;
      running = true;
      rafId = window.requestAnimationFrame(tick);
    };

    const stop = () => {
      running = false;
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        rafId = 0;
      }
    };

    const onResize = () => {
      resize();
      if (!running) drawFrame(performance.now());
    };

    const onPointerMove = (e: PointerEvent) => {
      if (!window.innerWidth || !window.innerHeight) return;
      pointerTargetX = (e.clientX / window.innerWidth - 0.5) * 2;
      pointerTargetY = (e.clientY / window.innerHeight - 0.5) * 2;
    };

    const onVisibility = () => {
      if (document.hidden) stop();
      else start();
    };

    redrawRef.current = () => drawFrame(performance.now());
    window.addEventListener("resize", onResize, { passive: true });
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);

    resize();
    start();

    return () => {
      redrawRef.current = null;
      stop();
      window.removeEventListener("resize", onResize);
      window.removeEventListener("pointermove", onPointerMove);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  return (
    <div className="login-ambient-stage" aria-hidden="true">
      <canvas ref={canvasRef} className="login-ambient-canvas" />
    </div>
  );
}
