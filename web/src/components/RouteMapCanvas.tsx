import { useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type WheelEvent as ReactWheelEvent } from "react";
import { Minus, Plus, RotateCcw } from "lucide-react";
import {
  computeMercatorScaleBar,
  computeScaleBar,
  fitMercatorViewport,
  graticuleSteps,
  LAND_POLYGONS,
  latToWorldPx,
  lonToWorldPx,
  polygonPath,
  polygonPathMercator,
  projectGeo,
  projectMercator,
  SEA_LABELS,
  wgs84ToGcj02,
  worldPxToLat,
  worldPxToLon,
} from "../geo/worldLand";
import type { Bi, GeoBbox, Locale, RouteLeg, RouteStop, Theme, TripTraveler } from "../types";

export type MapStyleMode = "real" | "amap" | "vector";

interface Props {
  stops: RouteStop[];
  legs: RouteLeg[];
  travelers?: TripTraveler[];
  bbox?: GeoBbox;
  useTransit: boolean;
  mapDay: number;
  mapStyle: MapStyleMode;
  activeLegSeq: number | null;
  onSelectLeg: (seq: number | null) => void;
  onSelectStop: (stop: RouteStop) => void;
  locale: Locale;
  theme: Theme;
  t: (key: string, vars?: Record<string, string | number>) => string;
  b: (bi: Bi) => string;
}

interface ProjectedPin {
  stop: RouteStop;
  x: number;
  y: number;
  gx: number;
  gy: number;
}

// The server sends schematic coordinates in a 1000 × 520 reference frame.
// Keep a common projection for land, leaders and route endpoints. Labels,
// pins and controls stay in CSS pixels even in a narrow split pane.
function useMapSize(active: boolean) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ W: 1000, H: 520 });
  useLayoutEffect(() => {
    const node = stageRef.current;
    if (!node || !active) return;
    const measure = () => {
      const W = node.clientWidth, H = node.clientHeight;
      if (W && H) setSize(prev => prev.W === W && prev.H === H ? prev : { W, H });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [active]);
  return { stageRef, ...size };
}

function separatePins(raw: ProjectedPin[], minSep: number, W: number, H: number): ProjectedPin[] {
  const nodes = raw.map((p) => ({ ...p }));
  if (nodes.length < 2 || minSep <= 0) return nodes;
  for (let iter = 0; iter < 16; iter++) {
    let moved = false;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const dx = nodes[j].x - nodes[i].x;
        const dy = nodes[j].y - nodes[i].y;
        const dist = Math.hypot(dx, dy);
        if (dist < minSep) {
          const ux = dist < 0.1 ? Math.cos((i + j) * 1.15) : dx / dist;
          const uy = dist < 0.1 ? Math.sin((i + j) * 1.15) : dy / dist;
          const push = (minSep - dist) * 0.52;
          nodes[i].x = Math.min(W - 44, Math.max(44, nodes[i].x - ux * push));
          nodes[i].y = Math.min(H - 44, Math.max(44, nodes[i].y - uy * push));
          nodes[j].x = Math.min(W - 44, Math.max(44, nodes[j].x + ux * push));
          nodes[j].y = Math.min(H - 44, Math.max(44, nodes[j].y + uy * push));
          moved = true;
        }
      }
    }
    if (!moved) break;
  }
  return nodes;
}

export function RouteMapCanvas({
  stops,
  legs,
  travelers = [],
  bbox: sourceBox,
  useTransit,
  mapDay,
  mapStyle,
  activeLegSeq,
  onSelectLeg,
  onSelectStop,
  locale,
  theme,
  t,
  b,
}: Props) {
  const isTileMode = mapStyle === "real" || mapStyle === "amap";
  const { stageRef, W, H } = useMapSize(stops.length > 0);
  const sourceW = sourceBox?.width ?? 1000, sourceH = sourceBox?.height ?? 520;
  const scale = Math.min(W / sourceW, H / sourceH);
  const offsetX = (W - sourceW * scale) / 2, offsetY = (H - sourceH * scale) / 2;
  const bbox = useMemo(() => sourceBox && ({
    ...sourceBox, width: W, height: H,
    pad_x: sourceBox.pad_x * scale + offsetX, pad_y: sourceBox.pad_y * scale + offsetY,
  }), [sourceBox, W, H, scale, offsetX, offsetY]);
  const stopsKey = useMemo(
    () => `${useTransit ? "t" : "l"}:${mapDay}:${mapStyle}:${stops.map((s) => `${s.id}@${s.lat},${s.lon}`).join("|")}`,
    [stops, useTransit, mapDay, mapStyle],
  );

  const initialVp = useMemo(() => {
    const pts = stops.map((s) => {
      if (mapStyle === "amap") {
        const [lat, lon] = wgs84ToGcj02(s.lat, s.lon);
        return { lat, lon };
      }
      return { lat: s.lat, lon: s.lon };
    });
    return fitMercatorViewport(pts, W, H, useTransit);
  }, [stopsKey, W, H]);

  const [vp, setVp] = useState(initialVp);
  useLayoutEffect(() => {
    setVp(initialVp);
  }, [initialVp]);

  const dragRef = useRef<{ startX: number; startY: number; startCenterX: number; startCenterY: number; moved: boolean } | null>(null);
  const [dragging, setDragging] = useState(false);

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if (!isTileMode) return;
    if ((e.target as HTMLElement).closest("button, .map-pin, .map-leg-pill")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      startCenterX: lonToWorldPx(vp.centerLon, vp.zoom),
      startCenterY: latToWorldPx(vp.centerLat, vp.zoom),
      moved: false,
    };
    setDragging(true);
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    const d = dragRef.current;
    if (!d || !stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    const scaleX = W / Math.max(1, rect.width);
    const scaleY = H / Math.max(1, rect.height);
    const dx = (e.clientX - d.startX) * scaleX;
    const dy = (e.clientY - d.startY) * scaleY;
    if (Math.hypot(dx, dy) > 4) d.moved = true;
    const nextLon = worldPxToLon(d.startCenterX - dx, vp.zoom);
    const nextLat = Math.max(-80, Math.min(80, worldPxToLat(d.startCenterY - dy, vp.zoom)));
    setVp((cur) => ({ ...cur, centerLon: nextLon, centerLat: nextLat }));
  }

  function onPointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    if (dragRef.current) {
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    dragRef.current = null;
    setDragging(false);
  }

  function onWheel(e: ReactWheelEvent<HTMLDivElement>) {
    if (!isTileMode || (!e.ctrlKey && !e.metaKey)) return;
    e.preventDefault();
    const delta = e.deltaY < 0 ? 1 : -1;
    setVp((cur) => ({ ...cur, zoom: Math.max(2, Math.min(16, cur.zoom + delta)) }));
  }

  // Build visible raster tiles when in tile mode
  const tiles = useMemo(() => {
    if (!isTileMode) return [];
    const z = Math.max(2, Math.min(16, Math.round(vp.zoom)));
    const maxTile = 1 << z;
    const cx = lonToWorldPx(vp.centerLon, z);
    const cy = latToWorldPx(vp.centerLat, z);
    const leftPx = cx - W / 2;
    const topPx = cy - H / 2;
    const minTx = Math.floor(leftPx / 256);
    const maxTx = Math.floor((leftPx + W) / 256);
    const minTy = Math.max(0, Math.floor(topPx / 256));
    const maxTy = Math.min(maxTile - 1, Math.floor((topPx + H) / 256));
    const out: { key: string; leftPct: number; topPct: number; widthPct: number; heightPct: number; tx: number; ty: number; z: number }[] = [];
    for (let tx = minTx; tx <= maxTx; tx++) {
      const wrappedX = ((tx % maxTile) + maxTile) % maxTile;
      for (let ty = minTy; ty <= maxTy; ty++) {
        const pxX = tx * 256 - leftPx;
        const pxY = ty * 256 - topPx;
        out.push({
          key: `${z}-${tx}-${ty}`,
          leftPct: (pxX / W) * 100,
          topPct: (pxY / H) * 100,
          widthPct: (256 / W) * 100,
          heightPct: (256 / H) * 100,
          tx: wrappedX,
          ty,
          z,
        });
      }
    }
    return out;
  }, [isTileMode, vp, W, H]);

  // Project stops into the same inner box as the raster and land layers.
  const { pins, pinByStopId } = useMemo(() => {
    const uniqueRaw: ProjectedPin[] = [];
    const seen = new Map<string, ProjectedPin>();
    const byId = new Map<number, ProjectedPin>();

    for (const st of stops) {
      let x = st.x * scale + offsetX;
      let y = st.y * scale + offsetY;
      let gx = (st.gx ?? st.x) * scale + offsetX;
      let gy = (st.gy ?? st.y) * scale + offsetY;
      if (isTileMode) {
        const [lat, lon] = mapStyle === "amap" ? wgs84ToGcj02(st.lat, st.lon) : [st.lat, st.lon];
        const [mx, my] = projectMercator(lon, lat, vp.centerLon, vp.centerLat, vp.zoom, W, H);
        x = mx;
        y = my;
        gx = mx;
        gy = my;
      }
      const key = st.kind === "transit" ? `${st.lat}:${st.lon}` : String(st.id);
      if (mapDay === 0 && st.kind === "transit" && seen.has(key)) {
        byId.set(st.id, seen.get(key)!);
        continue;
      }
      const entry: ProjectedPin = { stop: st, x, y, gx, gy };
      seen.set(key, entry);
      uniqueRaw.push(entry);
      byId.set(st.id, entry);
    }

    const separated = separatePins(uniqueRaw, !isTileMode && W < 550 ? 60 : 48, W, H);
    if (separated.length > 1) {
      const remapped = new Map<string, ProjectedPin>();
      for (const p of separated) {
        remapped.set(p.stop.kind === "transit" ? `${p.stop.lat}:${p.stop.lon}` : String(p.stop.id), p);
      }
      for (const st of stops) {
        const hit = remapped.get(st.kind === "transit" ? `${st.lat}:${st.lon}` : String(st.id));
        if (hit) byId.set(st.id, hit);
      }
    }
    return { pins: separated, pinByStopId: byId };
  }, [stops, isTileMode, mapStyle, vp, mapDay, W, H, scale, offsetX, offsetY]);

  // Underlay vector coastlines
  const landPaths = useMemo(() => {
    if (isTileMode) {
      return LAND_POLYGONS.map((p) => ({
        id: p.id,
        d: polygonPathMercator(p.ring, vp.centerLon, vp.centerLat, vp.zoom, W, H),
      })).filter((p) => p.d);
    }
    if (!bbox) return [];
    return LAND_POLYGONS.map((p) => ({ id: p.id, d: polygonPath(p.ring, bbox) })).filter((p) => p.d);
  }, [isTileMode, vp, bbox, W, H]);

  const scaleBar = isTileMode
    ? computeMercatorScaleBar(vp.centerLat, vp.zoom)
    : bbox
      ? computeScaleBar(bbox)
      : null;

  const latLines: { deg: number; y: number }[] = [];
  const lonLines: { deg: number; x: number }[] = [];
  if (!isTileMode && bbox) {
    const latStep = graticuleSteps(bbox.max_lat - bbox.min_lat);
    const lonStep = graticuleSteps(bbox.max_lon - bbox.min_lon);
    const latStart = Math.ceil(bbox.min_lat / latStep) * latStep;
    for (let d = latStart; d <= bbox.max_lat + 1e-6; d += latStep) {
      const [, y] = projectGeo(bbox.min_lon, d, bbox);
      if (y > 18 && y < H - 18) latLines.push({ deg: d, y });
    }
    const lonStart = Math.ceil(bbox.min_lon / lonStep) * lonStep;
    for (let d = lonStart; d <= bbox.max_lon + 1e-6; d += lonStep) {
      const [x] = projectGeo(d, bbox.min_lat, bbox);
      if (x > 38 && x < W - 28) lonLines.push({ deg: d, x });
    }
  }

  // Prefer labels over distance badges. Reserve controls and markers first,
  // then place each name on a free side of its marker.
  const compact = W < 550;
  const labelSize = compact ? 12 : 14;
  const occupied = pins.map(({ stop, x, y }) => {
    const radius = stop.kind === "transit" ? 23 : 17;
    return { x, y, rx: radius, ry: radius };
  });
  if (scaleBar) occupied.push({ x: 43 + scaleBar.px / 2, y: H - 34, rx: scaleBar.px / 2 + 34, ry: 14 });
  occupied.push({ x: W - 27, y: isTileMode ? 58 : 30, rx: 24, ry: isTileMode ? 58 : 16 });
  if (isTileMode) occupied.push({ x: W - 80, y: H - 16, rx: 80, ry: 16 });
  const overlaps = (x: number, y: number, rx: number, ry: number) =>
    occupied.some(p => Math.abs(x - p.x) < rx + p.rx && Math.abs(y - p.y) < ry + p.ry);
  const labels = new Map<number, { tx: number; ty: number; text: string }>();
  const candidates = pins.map(({ stop, x, y }) => {
    const raw = stop.kind === "transit" ? b(stop.title).replace(/\s*\([A-Z]{3}\)\s*$/, "") : b(stop.title);
    const limit = Math.max(4, Math.floor(Math.min(250, W * 0.6) / labelSize));
    const chars = Array.from(raw);
    const text = chars.length > limit ? chars.slice(0, limit - 1).join("") + "…" : raw;
    const rx = Math.min(chars.length, limit) * labelSize / 2 + 5;
    const ry = labelSize / 2 + 4;
    const gap = stop.kind === "transit" ? 26 : 20;
    const cx = Math.min(W - rx - 3, Math.max(rx + 3, x));
    const options = [
      [cx, y + gap + ry], [cx, y - gap - ry],
      [x + gap + rx, y], [x - gap - rx, y],
      [Math.min(W - rx - 2, cx + 18), y + gap + ry], [Math.max(rx + 2, cx - 18), y + gap + ry],
      [Math.min(W - rx - 2, cx + 18), y - gap - ry], [Math.max(rx + 2, cx - 18), y - gap - ry],
    ].filter(([u, v]) => u >= rx && v >= ry && u <= W - rx && v <= H - ry && !overlaps(u, v, rx, ry));
    return { id: stop.id, options, text, rx, ry };
  });
  // Place the most constrained labels first. The stop list always includes full names.
  for (const { id, options, text, rx, ry } of candidates.sort((a, b) => a.options.length - b.options.length)) {
    const place = options.find(([u, v]) => !overlaps(u, v, rx, ry));
    if (!place) continue;
    const [tx, ty] = place;
    occupied.push({ x: tx, y: ty, rx, ry });
    labels.set(id, { tx, ty, text });
  }
  const placedBadges: { x: number; y: number; w: number }[] = [];

  if (stops.length === 0) {
    return (
      <div className="route-canvas">
        <div className="empty" style={{ border: 0, minHeight: 220 }}>{t("routeMapEmpty")}</div>
      </div>
    );
  }

  const tileBaseStyle = mapStyle === "amap" ? "amap" : theme === "dark" ? "dark" : "street";
  const showDarkRef = mapStyle === "real" && theme === "dark";

  return (<>
    <div
      ref={stageRef}
      className="route-canvas route-canvas-stage"
      data-style={mapStyle}
      data-dragging={dragging ? "true" : undefined}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onWheel={onWheel}
    >
      {/* Layer 1: Vector basemap underlay (instant first paint + 100% offline fallback) */}
      <svg className="map-layer-underlay" viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
        <rect width={W} height={H} className="map-ocean" />
        {!isTileMode && !bbox && (
          <>
            <defs>
              <pattern id="orbitGridFallback" width="60" height="60" patternUnits="userSpaceOnUse">
                <path d="M 60 0 L 0 0 0 60" fill="none" stroke="currentColor" strokeOpacity="0.05" strokeWidth="1" />
              </pattern>
            </defs>
            <rect width={W} height={H} fill="url(#orbitGridFallback)" />
          </>
        )}
        {!isTileMode && bbox && (
          <>
            {latLines.map((ln) => (
              <g key={`lat-${ln.deg}`}>
                <line x1="0" y1={ln.y} x2={W} y2={ln.y} className="map-grat" />
                <text x="10" y={ln.y - 4} className="map-grat-txt">
                  {Math.abs(ln.deg) < 1 || bbox.max_lat - bbox.min_lat < 2 ? ln.deg.toFixed(2) : Math.round(ln.deg)}°{ln.deg >= 0 ? "N" : "S"}
                </text>
              </g>
            ))}
            {lonLines.map((ln) => (
              <g key={`lon-${ln.deg}`}>
                <line x1={ln.x} y1="0" x2={ln.x} y2={H} className="map-grat" />
                <text x={ln.x + 4} y="16" className="map-grat-txt">
                  {Math.abs(ln.deg) < 1 || bbox.max_lon - bbox.min_lon < 2 ? ln.deg.toFixed(2) : Math.round(ln.deg)}°{ln.deg >= 0 ? "E" : "W"}
                </text>
              </g>
            ))}
          </>
        )}
        {landPaths.map((lp) => (
          <path key={lp.id} d={lp.d} className="map-land" />
        ))}
        {!isTileMode && bbox && SEA_LABELS.map((sl) => {
          if (bbox.max_lat - bbox.min_lat < sl.minSpan) return null;
          const [sx, sy] = projectGeo(sl.lon, sl.lat, bbox);
          if (sx < 70 || sx > W - 70 || sy < 40 || sy > H - 40) return null;
          return (
            <text key={sl.en} x={sx} y={sy} textAnchor="middle" className="map-sea-lbl">
              {locale === "zh" ? sl.zh : sl.en}
            </text>
          );
        })}
      </svg>

      {/* Layer 2: Cached same-origin raster map tiles (ArcGIS Dark/Street or AutoNavi AMap) */}
      {isTileMode && (
        <div className="map-tile-layer" data-tile-style={tileBaseStyle} aria-hidden="true">
          {tiles.map((tile) => (
            <img
              key={`${tileBaseStyle}-${tile.key}`}
              className="map-tile-img"
              src={`/api/maps/tiles/${tileBaseStyle}/${tile.z}/${tile.tx}/${tile.ty}`}
              alt=""
              draggable={false}
              style={{
                left: `${tile.leftPct}%`,
                top: `${tile.topPct}%`,
                width: `${tile.widthPct + 0.08}%`,
                height: `${tile.heightPct + 0.08}%`,
              }}
              onError={(e) => {
                e.currentTarget.style.display = "none";
              }}
            />
          ))}
          {showDarkRef && tiles.map((tile) => (
            <img
              key={`ref-${tile.key}`}
              className="map-tile-img map-tile-ref"
              src={`/api/maps/tiles/dark_ref/${tile.z}/${tile.tx}/${tile.ty}`}
              alt=""
              draggable={false}
              style={{
                left: `${tile.leftPct}%`,
                top: `${tile.topPct}%`,
                width: `${tile.widthPct + 0.08}%`,
                height: `${tile.heightPct + 0.08}%`,
              }}
              onError={(e) => {
                e.currentTarget.style.display = "none";
              }}
            />
          ))}
        </div>
      )}

      {/* Layer 3: Sequenced directional flight arcs, arrows, pins, and HUD */}
      <svg className="map-layer-overlay" viewBox={`0 0 ${W} ${H}`} role="group" aria-label={t("tripTabMap")}>
        {legs.map((lg, i) => {
          const seq = lg.seq ?? i + 1;
          const isFlight = useTransit || lg.kind === "transit";
          const fromPin = pinByStopId.get(lg.from_id);
          const toPin = pinByStopId.get(lg.to_id);
          const x1 = fromPin ? fromPin.x : lg.x1 * scale + offsetX;
          const y1 = fromPin ? fromPin.y : lg.y1 * scale + offsetY;
          const x2 = toPin ? toPin.x : lg.x2 * scale + offsetX;
          const y2 = toPin ? toPin.y : lg.y2 * scale + offsetY;
          const dx = x2 - x1;
          const dy = y2 - y1;
          const dist = Math.hypot(dx, dy) || 1;
          const origR = isFlight ? 21 : 15;
          const destR = isFlight ? 21 : 15;
          const legTravelers = lg.travelers ?? [];
          const singleTraveler = legTravelers.length === 1 ? legTravelers[0] : "";
          const trackIdx = singleTraveler && travelers.length >= 2
            ? travelers.findIndex((tv) => tv.username === singleTraveler)
            : -1;
          const trackStroke = trackIdx >= 0 ? `var(--track-${trackIdx % 4})` : "var(--accent)";
          const travelerShort = trackIdx >= 0
            ? (travelers[trackIdx]?.display_name || singleTraveler).slice(0, 8)
            : "";
          const baseCurve = isFlight ? Math.min(82, Math.max(30, dist * 0.18)) : 0;
          const curve = isFlight && trackIdx > 0 ? baseCurve + (trackIdx % 2 === 1 ? 18 : -14) : baseCurve;
          const cx = (x1 + x2) / 2 - (dy / dist) * curve;
          const cy = (y1 + y2) / 2 + (dx / dist) * curve;

          // Trim start & end outside pin circles so arrival arrowheads are 100% visible
          const depVx = cx - x1;
          const depVy = cy - y1;
          const depLen = Math.hypot(depVx, depVy) || 1;
          const sx = dist > origR + destR + 12 ? x1 + (depVx / depLen) * (origR + 3) : x1;
          const sy = dist > origR + destR + 12 ? y1 + (depVy / depLen) * (origR + 3) : y1;

          const arrVx = x2 - cx;
          const arrVy = y2 - cy;
          const arrLen = Math.hypot(arrVx, arrVy) || 1;
          const ux = arrVx / arrLen;
          const uy = arrVy / arrLen;
          const tipX = dist > origR + destR + 12 ? x2 - ux * (destR + 4) : x2;
          const tipY = dist > origR + destR + 12 ? y2 - uy * (destR + 4) : y2;
          const ex = tipX - ux * 6;
          const ey = tipY - uy * 6;
          const arrDeg = (Math.atan2(uy, ux) * 180) / Math.PI;

          // Mid-arc directional plane/chevron at t = 0.68
          const mt = 0.68;
          const invM = 1 - mt;
          const mx = isFlight ? invM * invM * sx + 2 * invM * mt * cx + mt * mt * ex : sx + (ex - sx) * mt;
          const my = isFlight ? invM * invM * sy + 2 * invM * mt * cy + mt * mt * ey : sy + (ey - sy) * mt;
          const mtx = isFlight ? 2 * invM * (cx - sx) + 2 * mt * (ex - cx) : ex - sx;
          const mty = isFlight ? 2 * invM * (cy - sy) + 2 * mt * (ey - cy) : ey - sy;
          const midDeg = (Math.atan2(mty, mtx) * 180) / Math.PI;

          const isFocused = activeLegSeq === seq;
          const isDimmed = activeLegSeq !== null && !isFocused;
          const baseBadge = lg.badge || `${Number(lg.distance_km.toFixed(1))} km`;
          const shortBadge = travelerShort ? `${baseBadge}·${travelerShort}` : baseBadge;
          const badgeTxtW = shortBadge.length * 7.6 + (travelerShort ? 18 : 12);
          const seqW = 20;
          const pillW = Math.max(66, seqW + badgeTxtW + 10);

          // Collision-aware sequence badge placement: avoid airport pins, pin labels, and prior leg pills
          const evalAt = (tParam: number) => {
            const inv = 1 - tParam;
            const bx = isFlight ? inv * inv * sx + 2 * inv * tParam * cx + tParam * tParam * ex : sx + (ex - sx) * tParam;
            const by = isFlight ? inv * inv * sy + 2 * inv * tParam * cy + tParam * tParam * ey : (sy + ey) / 2 - 12;
            const tx = isFlight ? 2 * inv * (cx - sx) + 2 * tParam * (ex - cx) : ex - sx;
            const ty = isFlight ? 2 * inv * (cy - sy) + 2 * tParam * (ey - cy) : ey - sy;
            const tLen = Math.hypot(tx, ty) || 1;
            return { bx, by, nx: -ty / tLen, ny: tx / tLen };
          };
          let lx = (sx + ex) / 2;
          let ly = (sy + ey) / 2;
          let foundSpot = false;
          for (const tCand of compact || !useTransit ? [] : [0.42, 0.30, 0.56, 0.22, 0.68]) {
            const { bx, by, nx, ny } = evalAt(tCand);
            for (const nOff of [0, -28, 28, -48, 48]) {
              const candX = Math.min(W - pillW / 2 - 12, Math.max(pillW / 2 + 12, bx + nx * nOff));
              const candY = Math.min(H - 28, Math.max(22, by + ny * nOff));
              const hitsPin = overlaps(candX, candY, pillW / 2 + 5, 16);
              const hitsBadge = placedBadges.some(
                (prev) => Math.abs(candX - prev.x) < (pillW + prev.w) / 2 + 8 && Math.abs(candY - prev.y) < 28,
              );
              if (!hitsPin && !hitsBadge) {
                lx = candX;
                ly = candY;
                foundSpot = true;
                break;
              }
            }
            if (foundSpot) break;
          }
          if (foundSpot) placedBadges.push({ x: lx, y: ly, w: pillW });
          const pathD = isFlight
            ? `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${ex.toFixed(1)} ${ey.toFixed(1)}`
            : `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`;

          return (
            <g
              key={`${seq}-${i}`}
              className="map-leg-group"
              data-focused={isFocused ? "true" : undefined}
              style={{ opacity: isDimmed ? 0.26 : 1 }}
            >
              {/* Soft halo underneath arc so it reads sharply on street & dark raster tiles */}
              <path
                d={pathD}
                fill="none"
                stroke="var(--surface)"
                strokeWidth={isFocused ? 6.2 : 5}
                strokeOpacity={isTileMode ? 0.72 : 0.32}
                strokeLinecap="round"
              />
              <path
                d={pathD}
                fill="none"
                stroke={trackStroke}
                strokeWidth={isFocused ? 3.6 : 2.6}
                strokeDasharray={isFocused ? undefined : "8 5"}
                strokeOpacity={isFocused ? 1 : 0.92}
                strokeLinecap="round"
              />
              {/* Mid-arc directional plane / chevron glyph */}
              {dist > 95 && (
                <g transform={`translate(${mx.toFixed(1)}, ${my.toFixed(1)}) rotate(${midDeg.toFixed(1)})`}>
                  {isFlight ? (
                    <path
                      d="M 7 0 L -2 -5.5 L -0.5 -1.4 L -6 -1.4 L -7.5 -3.6 L -8.6 -3.6 L -7.4 0 L -8.6 3.6 L -7.5 3.6 L -6 1.4 L -0.5 1.4 L -2 5.5 Z"
                      fill={trackStroke}
                      stroke="var(--surface)"
                      strokeWidth="1.2"
                      strokeLinejoin="round"
                    />
                  ) : (
                    <polygon
                      points="5,0 -3,-4 -1.5,0 -3,4"
                      fill={trackStroke}
                      stroke="var(--surface)"
                      strokeWidth="1.1"
                    />
                  )}
                </g>
              )}
              {/* Crisp destination arrival arrowhead */}
              {dist > origR + destR + 10 && (
                <g transform={`translate(${tipX.toFixed(1)}, ${tipY.toFixed(1)}) rotate(${arrDeg.toFixed(1)})`}>
                  <polygon
                    points="0,0 -11,-5.2 -8.2,0 -11,5.2"
                    fill={trackStroke}
                    stroke="var(--surface)"
                    strokeWidth="1.35"
                    strokeLinejoin="round"
                  />
                </g>
              )}
              {/* Interactive sequence + flight badge pill */}
              {foundSpot && <g
                className="map-leg-pill"
                role="button"
                tabIndex={0}
                aria-label={`${seq} · ${shortBadge}`}
                aria-pressed={isFocused}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelectLeg(isFocused ? null : seq); }
                }}
                style={{ cursor: "pointer" }}
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectLeg(isFocused ? null : seq);
                }}
              >
                <rect
                  x={lx - pillW / 2}
                  y={ly - 12}
                  width={pillW}
                  height={24}
                  rx={8}
                  fill="var(--surface)"
                  stroke={isFocused ? trackStroke : "var(--border2)"}
                  strokeWidth={isFocused ? 1.8 : 1.2}
                />
                <circle
                  cx={lx - pillW / 2 + 12}
                  cy={ly}
                  r={8.5}
                  fill={trackStroke}
                />
                <text
                  x={lx - pillW / 2 + 12}
                  y={ly + 3.8}
                  textAnchor="middle"
                  fill="var(--accent-ink)"
                  fontSize="11"
                  fontWeight="800"
                  fontFamily="var(--mono)"
                >
                  {seq}
                </text>
                <text
                  x={lx - pillW / 2 + 25}
                  y={ly + 4.2}
                  textAnchor="start"
                  fill="var(--text)"
                  fontSize="12.2"
                  fontWeight="700"
                  fontFamily="var(--mono)"
                >
                  {shortBadge}
                </text>
              </g>}
            </g>
          );
        })}

        {/* Airport / Spot Pins */}
        {pins.map(({ stop: st, x, y, gx, gy }, idx) => {
          const label = labels.get(st.id);
          const pinText = st.kind === "transit" && st.badge ? st.badge : String(idx + 1);
          const radius = st.kind === "transit" ? 21 : 15;
          return (
            <g
              key={st.id}
              className="map-pin"
              data-stop-id={st.id}
              data-lat={st.lat}
              data-lon={st.lon}
              role="button"
              tabIndex={0}
              aria-label={`${b(st.title)} · ${st.local_address}`}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelectStop(st); }
              }}
              onClick={(e) => {
                e.stopPropagation();
                onSelectStop(st);
              }}
              style={{ cursor: "pointer" }}
            >
              {Math.hypot(gx - x, gy - y) > 6 && (
                <>
                  <line x1={gx} y1={gy} x2={x} y2={y} stroke="var(--accent)" strokeWidth="1.4" strokeOpacity="0.7" strokeDasharray="3 2" />
                  <circle cx={gx} cy={gy} r="3.6" fill="var(--accent)" stroke="var(--surface)" strokeWidth="1.2" />
                </>
              )}
              <circle cx={x} cy={y} r={radius + 2.5} fill="var(--surface)" fillOpacity={isTileMode ? 0.55 : 0.25} />
              <circle cx={x} cy={y} r={radius} fill={st.kind === "stay" ? "var(--amber)" : "var(--accent)"} stroke="var(--surface)" strokeWidth="2.5" />
              <text x={x} y={y + 4.5} textAnchor="middle" fill="var(--accent-ink)" fontSize="12" fontWeight="700" fontFamily="var(--mono)">
                {pinText}
              </text>
              {label && <text
                x={label.tx}
                y={label.ty + labelSize * 0.35}
                textAnchor="middle"
                fill="var(--text)"
                fontSize={labelSize}
                fontWeight="650"
                paintOrder="stroke"
                stroke="var(--surface)"
                strokeWidth="5.5"
                strokeLinejoin="round"
              >
                {label.text}
              </text>}
            </g>
          );
        })}

        {/* Scale Bar HUD */}
        {scaleBar && (
          <g className="map-hud" transform={`translate(18, ${H - 32})`}>
            <rect x="-6" y="-14" width={scaleBar.px + 62} height="24" rx="6" className="map-hud-bg" />
            <path d={`M 0 0 L 0 4 L ${scaleBar.px} 4 L ${scaleBar.px} 0`} fill="none" stroke="currentColor" strokeWidth="1.5" />
            <text x={scaleBar.px + 8} y="4" className="map-grat-txt">{scaleBar.label}</text>
          </g>
        )}

        {/* Compass Rose HUD */}
        {!isTileMode && (
          <g className="map-hud" transform={`translate(${W - 34}, 30)`}>
            <circle cx="0" cy="0" r="14" className="map-hud-bg" />
            <polygon points="0,-9 3.5,2 0,0 -3.5,2" fill="var(--accent)" />
            <text x="0" y="10" textAnchor="middle" className="map-grat-txt" fontWeight="700">N</text>
          </g>
        )}
      </svg>

      {/* Interactive Zoom / Reset Controls in Tile Modes */}
      {isTileMode && (
        <div className="map-zoom-ctrl">
          <button
            type="button"
            className="map-ctrl-btn"
            aria-label={t("mapZoomIn")}
            title={t("mapZoomIn")}
            onClick={() => setVp((cur) => ({ ...cur, zoom: Math.min(16, cur.zoom + 1) }))}
          >
            <Plus size={14} strokeWidth={2} />
          </button>
          <button
            type="button"
            className="map-ctrl-btn"
            aria-label={t("mapZoomOut")}
            title={t("mapZoomOut")}
            onClick={() => setVp((cur) => ({ ...cur, zoom: Math.max(2, cur.zoom - 1) }))}
          >
            <Minus size={14} strokeWidth={2} />
          </button>
          <button
            type="button"
            className="map-ctrl-btn"
            aria-label={t("mapResetView")}
            title={t("mapResetView")}
            onClick={() => setVp(initialVp)}
          >
            <RotateCcw size={13} strokeWidth={2} />
          </button>
        </div>
      )}

      {isTileMode && (
        <div className="map-attrib">
          {mapStyle === "amap" ? "© 高德地图 / Esri" : "© Esri World Basemap"}
        </div>
      )}
    </div>
    {!useTransit && legs.length > 0 && (
      <div className="map-route-choices">
        {legs.map((leg, i) => {
          const seq = leg.seq ?? i + 1;
          const start = stops.findIndex(s => s.id === leg.from_id) + 1;
          const end = stops.findIndex(s => s.id === leg.to_id) + 1;
          const selected = activeLegSeq === seq;
          const distance = `${Number(leg.distance_km.toFixed(1))} km`;
          return <button type="button" className="chip pick tnum" key={seq}
            data-on={selected} aria-pressed={selected}
            aria-label={`${b(leg.from_title)} → ${b(leg.to_title)} · ${distance}`}
            onClick={() => onSelectLeg(selected ? null : seq)}>
            <strong>{start} → {end}</strong> {distance}
          </button>;
        })}
      </div>
    )}
  </>);
}
