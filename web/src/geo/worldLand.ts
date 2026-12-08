/** Offline-safe vector geographic basemap (high-detail East Asia + global coastlines). */

import type { GeoBbox } from "../types";

export interface LandPolygon {
  id: string;
  ring: [number, number][]; // [lon, lat]
}

export interface SeaLabel {
  zh: string;
  en: string;
  lon: number;
  lat: number;
  minSpan: number;
}

export const LAND_POLYGONS: LandPolygon[] = [
  // Mainland Eurasia / East Asia (high-resolution China, Korea, Russian Far East coastline)
  {
    id: "eurasia_east",
    ring: [
      [100.0, 56.0], [120.0, 56.0], [136.0, 55.0], [141.0, 53.5], [141.2, 51.4],
      [140.4, 49.0], [138.6, 46.2], [136.5, 44.3], [135.0, 43.3], [132.9, 42.8],
      [131.8, 43.1], [130.7, 42.3], // Primorye / Vladivostok
      [129.8, 41.0], [129.0, 39.8], [128.4, 38.8], [129.4, 37.0], [129.5, 35.4],
      [128.8, 34.9], [127.6, 34.7], [126.4, 34.4], [126.2, 35.8], [126.5, 37.3],
      [125.6, 37.9], [124.8, 38.7], [125.3, 39.5], [124.3, 39.9], // Korean Peninsula
      [123.0, 39.6], [121.6, 38.8], [121.1, 39.1], [122.1, 40.3], [121.0, 40.8],
      [119.6, 39.9], [118.0, 39.1], [117.7, 38.6], [118.9, 37.7], [120.4, 37.7],
      [122.6, 37.4], [122.2, 36.8], [120.4, 36.0], [119.3, 35.1], [119.6, 34.4], // Bohai & Shandong
      [120.6, 33.4], [121.6, 32.1], [121.9, 31.3], [121.8, 30.8], [120.6, 30.3],
      [121.6, 30.0], [122.1, 29.5], [121.6, 28.4], [120.8, 27.6], [120.1, 26.6], // Yangtze, Hangzhou Bay & Zhejiang
      [119.6, 25.6], [118.8, 24.8], [118.0, 24.4], [117.2, 23.6], [116.6, 23.2],
      [115.2, 22.7], [114.2, 22.3], [113.5, 22.1], [112.4, 21.6], [111.0, 21.3],
      [110.0, 20.3], [109.6, 21.4], [108.1, 21.5], [106.8, 20.8], [105.9, 19.6], // Fujian, Guangdong, Gulf of Tonkin
      [107.6, 16.5], [109.3, 13.8], [109.0, 11.4], [106.7, 10.3], [104.8, 8.7],
      [104.6, 10.3], [102.8, 11.7], [100.8, 13.4], [99.8, 11.6], [100.3, 9.2],
      [103.8, 1.3], [101.4, 2.8], [100.1, 5.4], [98.4, 8.2], [97.8, 14.5], // Indochina & Malay Peninsula
      [94.3, 16.2], [92.2, 21.0], [88.5, 22.0], [85.0, 19.5], [80.2, 13.0],
      [77.5, 8.1], [72.8, 19.0], [68.0, 23.5], [61.5, 25.2], [56.3, 26.0], // India & Arabian Sea
      [51.5, 25.5], [48.5, 30.0], [43.5, 12.6], [35.0, 29.5], [35.5, 36.5],
      [27.0, 36.5], [26.0, 40.5], [23.5, 37.5], [19.5, 40.5], [13.5, 45.5], // Middle East & Med
      [16.0, 41.0], [15.5, 38.0], [12.0, 42.0], [8.5, 44.3], [4.0, 43.3],
      [0.0, 39.0], [-5.5, 36.0], [-9.2, 38.7], [-9.0, 43.3], [-1.8, 43.4], // Italy & Iberia
      [-4.6, 48.4], [2.0, 51.0], [5.0, 53.0], [8.6, 54.0], [10.5, 57.5],
      [13.0, 55.5], [18.5, 54.6], [24.0, 57.0], [29.0, 60.0], [21.0, 64.0],
      [18.0, 69.0], [30.0, 70.0], [60.0, 70.0], [100.0, 72.0],
    ],
  },
  // Japan — Honshu (detailed: Tokyo Bay, Boso, Izu, Kii, Osaka Bay, Chugoku, Noto, Tohoku)
  {
    id: "japan_honshu",
    ring: [
      [140.9, 41.5], [141.4, 41.3], [141.6, 40.5], [142.0, 39.6], [141.7, 38.8],
      [141.0, 38.2], [141.0, 37.2], [140.7, 36.3], [140.8, 35.7], [140.4, 35.1],
      [139.8, 35.0], [139.8, 35.6], [139.5, 35.3], [139.0, 34.7], [138.6, 35.0],
      [138.2, 34.6], [137.1, 34.7], [136.8, 34.3], [135.8, 33.5], [135.1, 34.1],
      [135.4, 34.6], [134.8, 34.7], [133.9, 34.5], [132.5, 34.3], [131.0, 34.0],
      [130.9, 34.4], [131.8, 34.7], [132.8, 35.4], [134.3, 35.6], [135.6, 35.6],
      [136.5, 36.6], [137.2, 37.4], [137.0, 36.9], [138.2, 37.2], [139.1, 37.9],
      [139.9, 39.1], [139.8, 40.0], [140.2, 41.0],
    ],
  },
  // Japan — Hokkaido (detailed: Oshima, Shakotan, Ishikari/Sapporo, Wakkanai, Shiretoko, Nemuro, Erimo)
  {
    id: "japan_hokkaido",
    ring: [
      [141.6, 45.5], [142.8, 44.8], [144.3, 44.1], [145.3, 44.3], [145.5, 43.3],
      [144.4, 42.9], [143.4, 42.4], [143.2, 41.9], [142.3, 42.4], [141.5, 42.6],
      [140.9, 42.3], [141.1, 41.8], [140.3, 41.4], [139.9, 42.1], [140.2, 42.8],
      [140.5, 43.3], [141.3, 43.2], [141.6, 44.1], [141.6, 45.0],
    ],
  },
  // Japan — Kyushu
  {
    id: "japan_kyushu",
    ring: [
      [130.9, 33.9], [131.7, 33.5], [131.9, 32.8], [131.5, 31.8], [131.0, 31.1],
      [130.5, 31.2], [130.2, 31.7], [130.2, 32.5], [129.6, 33.2], [130.2, 33.6],
    ],
  },
  // Japan — Shikoku
  {
    id: "japan_shikoku",
    ring: [
      [134.6, 34.2], [134.7, 33.8], [134.1, 33.2], [133.5, 33.5], [132.9, 32.8],
      [132.3, 33.4], [132.8, 34.0], [133.8, 34.3],
    ],
  },
  // Taiwan
  {
    id: "taiwan",
    ring: [
      [121.6, 25.3], [122.0, 25.0], [121.7, 24.0], [121.3, 22.8], [120.8, 21.9],
      [120.3, 22.6], [120.1, 23.4], [120.6, 24.4], [121.1, 25.0],
    ],
  },
  // Hainan
  {
    id: "hainan",
    ring: [
      [110.3, 20.1], [111.0, 19.8], [110.5, 18.8], [109.6, 18.2], [108.7, 18.7],
      [108.7, 19.4], [109.5, 19.9],
    ],
  },
  // Sakhalin
  {
    id: "sakhalin",
    ring: [
      [142.8, 54.3], [143.3, 51.8], [144.3, 49.0], [143.4, 46.5], [142.1, 45.9],
      [141.8, 47.5], [142.0, 50.5], [141.9, 53.0],
    ],
  },
  // Philippines — Luzon & Mindanao
  {
    id: "luzon",
    ring: [
      [121.0, 18.5], [122.3, 18.2], [122.5, 16.5], [123.8, 13.8], [124.0, 12.6],
      [122.5, 13.5], [120.9, 14.0], [119.9, 15.8], [120.4, 17.6],
    ],
  },
  {
    id: "mindanao",
    ring: [
      [125.5, 9.8], [126.5, 8.0], [125.6, 5.6], [124.0, 6.2], [122.0, 7.0], [123.5, 8.5],
    ],
  },
  // Maritime SE Asia
  {
    id: "borneo",
    ring: [
      [117.0, 7.0], [119.2, 5.0], [117.8, 1.0], [116.0, -3.5], [111.5, -3.3], [109.0, 1.5], [114.5, 4.8],
    ],
  },
  {
    id: "sumatra",
    ring: [
      [95.3, 5.5], [99.0, 3.6], [104.5, -1.0], [105.8, -5.8], [103.5, -5.5], [98.5, 0.5],
    ],
  },
  {
    id: "java",
    ring: [[105.5, -6.1], [110.5, -6.8], [114.4, -7.8], [114.0, -8.7], [108.0, -7.7], [105.3, -6.8]],
  },
  // Great Britain & Ireland
  {
    id: "great_britain",
    ring: [
      [-5.0, 58.6], [-2.0, 57.6], [-1.5, 55.5], [1.7, 52.5], [1.4, 51.1],
      [-5.6, 50.1], [-4.8, 51.8], [-3.2, 54.0], [-5.8, 56.8],
    ],
  },
  {
    id: "ireland",
    ring: [[-8.2, 55.3], [-5.5, 54.5], [-6.2, 52.2], [-10.0, 51.6], [-10.0, 54.0]],
  },
  // Australia & New Zealand
  {
    id: "australia",
    ring: [
      [130.8, -12.4], [136.8, -12.2], [142.5, -10.8], [146.5, -19.0], [153.5, -28.0],
      [150.0, -37.5], [140.0, -38.0], [131.0, -32.0], [115.0, -34.2], [113.5, -22.0], [122.2, -17.9],
    ],
  },
  {
    id: "nz_north",
    ring: [[173.0, -34.5], [178.5, -37.7], [175.3, -41.5], [173.8, -39.2], [174.5, -36.8]],
  },
  {
    id: "nz_south",
    ring: [[174.0, -41.0], [173.0, -43.8], [168.5, -46.6], [166.5, -45.5], [171.2, -42.0]],
  },
  // North America (simplified continental outline)
  {
    id: "north_america",
    ring: [
      [-166.0, 66.0], [-140.0, 69.5], [-95.0, 69.0], [-65.0, 60.0], [-55.0, 47.0],
      [-70.0, 42.0], [-75.0, 35.0], [-80.5, 25.2], [-83.0, 30.0], [-97.0, 26.0],
      [-90.0, 21.0], [-83.0, 10.0], [-78.0, 8.5], [-85.0, 11.0], [-105.0, 20.0],
      [-117.0, 32.5], [-124.5, 40.5], [-125.0, 49.0], [-136.0, 58.0], [-152.0, 60.0],
    ],
  },
  // Africa & South America (simplified)
  {
    id: "africa",
    ring: [
      [-5.5, 35.8], [10.5, 37.0], [32.5, 31.2], [43.0, 12.5], [51.3, 11.8],
      [40.5, -10.5], [33.0, -26.0], [20.0, -34.8], [14.5, -22.5], [9.0, 4.0],
      [-17.4, 14.7], [-13.0, 28.0],
    ],
  },
  {
    id: "south_america",
    ring: [
      [-78.0, 9.0], [-62.0, 10.5], [-50.0, 0.0], [-35.0, -6.0], [-40.0, -22.0],
      [-54.0, -35.0], [-68.0, -54.0], [-75.0, -46.0], [-71.0, -18.0], [-81.0, -4.5],
    ],
  },
];

export const SEA_LABELS: SeaLabel[] = [
  { zh: "东海", en: "East China Sea", lon: 126.2, lat: 29.4, minSpan: 4.5 },
  { zh: "黄海", en: "Yellow Sea", lon: 123.5, lat: 35.8, minSpan: 4.5 },
  { zh: "日本海", en: "Sea of Japan", lon: 134.8, lat: 39.8, minSpan: 4.5 },
  { zh: "太平洋", en: "Pacific Ocean", lon: 144.8, lat: 33.8, minSpan: 6.0 },
  { zh: "南海", en: "South China Sea", lon: 114.0, lat: 16.0, minSpan: 8.0 },
];

export function projectGeo(lon: number, lat: number, bbox: GeoBbox): [number, number] {
  const w = bbox.width - 2 * bbox.pad_x;
  const h = bbox.height - 2 * bbox.pad_y;
  const x = bbox.pad_x + ((lon - bbox.min_lon) / Math.max(1e-6, bbox.max_lon - bbox.min_lon)) * w;
  const y = bbox.pad_y + (1 - (lat - bbox.min_lat) / Math.max(1e-6, bbox.max_lat - bbox.min_lat)) * h;
  return [x, y];
}

export function polygonPath(ring: [number, number][], bbox: GeoBbox): string {
  if (!ring.length) return "";
  let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
  for (const [lon, lat] of ring) {
    if (lon < minLon) minLon = lon;
    if (lon > maxLon) maxLon = lon;
    if (lat < minLat) minLat = lat;
    if (lat > maxLat) maxLat = lat;
  }
  const padLon = (bbox.max_lon - bbox.min_lon) * 0.25;
  const padLat = (bbox.max_lat - bbox.min_lat) * 0.25;
  if (maxLon < bbox.min_lon - padLon || minLon > bbox.max_lon + padLon || maxLat < bbox.min_lat - padLat || minLat > bbox.max_lat + padLat) {
    return "";
  }
  return (
    ring
      .map(([lon, lat], i) => {
        const [x, y] = projectGeo(lon, lat, bbox);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ") + " Z"
  );
}

export function graticuleSteps(spanDeg: number): number {
  const candidates = [0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30];
  for (const step of candidates) {
    if (spanDeg / step <= 6) return step;
  }
  return 30;
}

export function computeScaleBar(bbox: GeoBbox): { px: number; label: string } {
  const innerW = bbox.width - 2 * bbox.pad_x;
  const kmTotal = (bbox.max_lon - bbox.min_lon) * bbox.cos_lat * 111.32;
  const kmPerPx = kmTotal / Math.max(1, innerW);
  const targetKm = kmPerPx * 110;
  const steps = [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000];
  let chosen = steps[steps.length - 1];
  for (const s of steps) {
    if (s >= targetKm * 0.65) {
      chosen = s;
      break;
    }
  }
  const px = Math.max(36, Math.min(160, Math.round(chosen / Math.max(1e-6, kmPerPx))));
  const label = chosen < 1 ? `${Math.round(chosen * 1000)} m` : `${chosen} km`;
  return { px, label };
}
