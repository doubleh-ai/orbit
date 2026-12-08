import type { Bi, Cabin } from "./types";

export const CURRENT_VERSION = "v0.5.3";
export const SEEN_RELEASE_KEY = "orbit.seen_release";

export type ReleaseVisualId =
  | "smart_booking_llm"
  | "booking_editor"
  | "flight_schedule"
  | "flight_corridor"
  | "editorial_chat"
  | "release_center"
  | "virtual_cursor"
  | "multi_flight_import"
  | "companions_cast"
  | "delegation_portal";

export interface ReleaseFeature {
  id: string;
  tag: Bi;
  title: Bi;
  summary: Bi;
  points: { zh: string[]; en: string[] };
  visual: ReleaseVisualId;
  animated: boolean;
  jumpCabin?: Cabin;
}

export interface ReleaseEntry {
  version: string;
  date: string;
  headline: Bi;
  intro: Bi;
  features: ReleaseFeature[];
}

export const RELEASES: ReleaseEntry[] = [
  {
    version: "v0.5.3",
    date: "2026-12-08",
    headline: {
      zh: "航线走廊多机场精准识别 · 移动端防重叠排布与顶栏徽章修复",
      en: "Accurate Multi-Airport Corridor Parsing & Mobile Map Polish",
    },
    intro: {
      zh: "修复「北京大兴 / 东京羽田 / 上海虹桥」等多机场城市被前缀误拆成同城短途线的问题，补齐国内与东亚 30+ 常用机场，并全面升级手机端航线走廊地图的防重叠排布与顶栏版本号显示。",
      en: "Fixes multi-airport city mis-parsing (e.g. Beijing Daxing, Tokyo Haneda, Shanghai Hongqiao), adds 30+ Chinese and regional airports, and upgrades mobile flight corridor legibility and topbar badge rendering.",
    },
    features: [
      {
        id: "multi-airport-corridor",
        tag: { zh: "航线引擎", en: "Corridor Engine" },
        title: { zh: "多机场城市精准消歧 · 补齐国内与日韩 30+ 常用机场", en: "Multi-Airport Disambiguation & 30+ Domestic/Regional Hubs" },
        summary: {
          zh: "按航线箭头与精准机场名优先解析起降端，不再将「东京羽田 → 北京大兴」误判为同城航段，且自动补全登机牌三字码与北海道目的地标题。",
          en: "Resolves origin and destination endpoints cleanly without prefix collisions, adds 30+ domestic/regional hubs, and displays accurate destination titles and IATA codes.",
        },
        points: {
          zh: [
            "修复「北京大兴 PKX / 首都 PEK」「东京羽田 HND / 成田 NRT」「上海虹桥 SHA / 浦东 PVG」等双机场城市前缀冲突",
            "新增武汉天河（WUH）、大连周水子（DLC）、西安、重庆、青岛、哈尔滨、函馆、冲绳等 30+ 常用机场及北海道、洞爷湖坐标",
            "已有航班登机牌即使标题未含英文三字码，也会自动推断并展示出发/到达 IATA 机场代码",
          ],
          en: [
            "Fixes prefix collisions across dual-airport metros (PKX/PEK, HND/NRT, SHA/PVG, CTU/TFU, ITM/KIX, GMP/ICN)",
            "Adds 30+ hubs including Wuhan (WUH), Dalian (DLC), Xi'an (XIY), Chongqing (CKG), Qingdao (TAO), Hakodate (HKD), and Hokkaido coordinates",
            "Boarding passes automatically infer and show origin/destination IATA codes even for Chinese-only titles",
          ],
        },
        visual: "flight_corridor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "mobile-corridor-ui",
        tag: { zh: "移动体验", en: "Mobile UX" },
        title: { zh: "同城双机场防碰撞间距 · 移动端清晰角标与顶栏修复", en: "Anti-Overlap Pin Spacing & Mobile Topbar Badge Fix" },
        summary: {
          zh: "地图投影新增最小视觉间距算法，让羽田/成田等近邻机场自动错开不叠字，航段角标与下方里程列表一目了然。",
          en: "Pin repulsion separates nearby metro airports like HND and NRT cleanly, paired with crisp flight-code pills, smart label placement, and a fixed mobile version badge.",
        },
        points: {
          zh: [
            "地图投影自动对近邻机场（如 HND 与 NRT）施加最小间距排斥，并智能上下错位机场名称与白边描边防遮挡",
            "航线弧线中点改用高对比度航班号胶囊，地图下方新增按天航段里程明细并去重机场出示卡",
            "修复窄屏手机端顶栏版本号胶囊文字被隐藏成空白椭圆的问题",
          ],
          en: [
            "Automatic pin separation prevents nearby airports (e.g. HND & NRT) from overlapping, with smart above/below halo labels",
            "Arc midpoints render crisp flight-code pills while a chronological leg strip below shows full mileage and deduplicated airport cards",
            "Fixes mobile topbar CSS selector so the version pill displays cleanly on narrow screens",
          ],
        },
        visual: "release_center",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.5.2",
    date: "2026-12-08",
    headline: {
      zh: "智能导入订单正式接入视觉大模型 · 联程多段一键批量提取",
      en: "Vision LLM Smart Booking Import & Multi-Leg Batch Extraction",
    },
    intro: {
      zh: "修复「智能导入订单」此前仅走本地正则与独立 Gemini Key 的问题，现已全面接入工作区已配置的统一多模态大模型网关，支持订单截图直读、剪贴板粘贴与多段联程航班批量核对写入。",
      en: "Smart Booking Import now connects directly to your configured multimodal LLM gateway instead of local regex fallbacks, supporting screenshot vision, clipboard paste, and multi-leg batch extraction.",
    },
    features: [
      {
        id: "smart-booking-llm",
        tag: { zh: "视觉大模型", en: "Vision LLM" },
        title: { zh: "接入统一多模态大模型网关 · 截图直读与透明状态提示", en: "Unified Multimodal Gateway & Transparent Engine Status" },
        summary: {
          zh: "直接复用管理台已配置的 OpenAI 兼容网关、Gemini 或 DeepSeek 模型，自动高清压缩大体积截图并补全三字码与起降双时区。",
          en: "Reuses your configured OpenAI-compatible, Gemini, or DeepSeek gateway with automatic screenshot compression, IATA enrichment, and dual-timezone detection.",
        },
        points: {
          zh: [
            "解析结果顶部实时标注当前识别模型名（如 gpt-6.2-sol），若预算触顶或网关不支持视觉则明确提示回退原因",
            "支持在输入框直接 Ctrl/Cmd+V 粘贴剪贴板截图，自动缩放高清大图并展示缩略图预览与移除按钮",
            "自动脱敏证件号、手机号与银行卡号，并纳入 Roam 的算力账本统计",
          ],
          en: [
            "Displays the exact model that parsed your booking, or the concrete fallback reason if vision or budget is unavailable",
            "Paste screenshots directly via Ctrl/Cmd+V with automatic client-side downscaling and thumbnail preview",
            "Redacts sensitive IDs, card numbers, and phone numbers while metering usage in Roam's FinOps ledger",
          ],
        },
        visual: "smart_booking_llm",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "batch-booking-drafts",
        tag: { zh: "批量导入", en: "Batch Import" },
        title: { zh: "单张联程 / 往返截图一次提取多段航程与住宿", en: "Multi-Leg & Round-Trip Batch Review in One Shot" },
        summary: {
          zh: "上传包含去程、中转、返程的多段机票截图或长确认单，Roam 会按时间顺序拆分出全部草稿卡片，逐条微调后一键批量写入。",
          en: "Upload a round-trip or connecting flight screenshot to extract every leg chronologically, tweak or drop individual cards, and commit all at once.",
        },
        points: {
          zh: [
            "单次最多提取 8–12 段航程、高铁、酒店或定时活动，自动按行程起始日期换算归属第几天与跨日偏移（+d）",
            "每张识别卡片均可独立修改类型、航班号、起降时间、非预设 IANA 时区与航站楼备注，或单点移除多余项",
            "一键「确认写入（N 项）」后同步刷新登机牌、周/日日程与航线走廊动线图",
          ],
          en: [
            "Extracts multiple flights, trains, stays, or activities with automatic trip day index and arrival day offset (+d)",
            "Edit any field or custom IANA timezone per card, or remove unwanted items before saving",
            "Batch-commit writes every confirmed booking and refreshes Schedule and Route Map immediately",
          ],
        },
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.5.1",
    date: "2026-12-08",
    headline: {
      zh: "航班票务一键删除与原地纠错 · 行程全生命周期管理",
      en: "Flight & Booking Edit/Delete Controls & Trip Management",
    },
    intro: {
      zh: "当截图识别或手动录入的航班、酒店、站点出现偏差时，现可直接原地微调字段或一键安全删除，并实时同步更新周/日日程与航线走廊动线图。",
      en: "Fix misrecognized flights or duplicate bookings directly in place or delete them cleanly, with instant sync to your schedule and route map.",
    },
    features: [
      {
        id: "booking-editor",
        tag: { zh: "出行舱", en: "Trips" },
        title: { zh: "航班 / 酒店 / 站点一键删除与原地纠错", en: "1-Click Delete & In-Place Edit for Flights & Stops" },
        summary: {
          zh: "每张登机牌卡片、酒店卡片、按天行程条目与准备清单均支持编辑和删除，修改后自动联动日程与动线图。",
          en: "Every boarding pass, stay card, itinerary stop, and packing item now supports quick edits and safe deletion.",
        },
        points: {
          zh: [
            "登机牌底部与右侧按天行程均提供「编辑」与「删除」按钮，支持微调航班号、航线、起降时间、时区、跨日偏移与航站楼备注",
            "删除航班或站点时会弹出二次确认，确认后同步从周/日日程和航线走廊地图中移除，不再残留错误航段",
            "准备清单条目支持单点快速清理，整段误建行程也支持所有者编辑日期或确认删除",
          ],
          en: [
            "Edit flight codes, routes, times, timezones, day offsets, and terminal notes directly from boarding passes or daily rows",
            "Confirmed deletion automatically clears the corresponding schedule block and flight corridor leg",
            "Packing items delete in one click, and trip owners can edit dates/timezones or delete mistakenly created trips",
          ],
        },
        visual: "booking_editor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "release-sync",
        tag: { zh: "实时联动", en: "Live Sync" },
        title: { zh: "修改即同步日程与航线图", en: "Instant Schedule & Route Map Recalculation" },
        summary: {
          zh: "无需手动刷新或重复录入，航班时间与航段删改后，忙碌时长、跨时区冲突与航程公里数即时重算。",
          en: "Editing or removing any flight leg immediately recalculates busy minutes, free slots, and corridor mileage.",
        },
        points: {
          zh: [
            "删除错误识别的航班后，周视图忙碌分钟与空闲时段立即恢复准确",
            "修正起降时间或时区后，日视图时间轴与出发日提示同步更新",
          ],
          en: [
            "Removing a wrong flight immediately frees its window in Week Matrix and free-slot discovery",
            "Adjusting departure/arrival times or timezones updates Day Timeline and local-time hints live",
          ],
        },
        visual: "flight_schedule",
        animated: true,
        jumpCabin: "schedule",
      },
    ],
  },
  {
    version: "v0.5.0",
    date: "2026-12-08",
    headline: {
      zh: "航旅日程贯通 · 航线走廊地图 · 全新丝滑交流舱",
      en: "Flights on Schedule, Flight Corridor Map & Editorial Copilot",
    },
    intro: {
      zh: "出行舱录入的航班现已自动同步到周/日日程与跨城航线图，交流舱也完成了轻盈化重构，并新增常驻版本号与图文更新中心。",
      en: "Recorded trip flights now project directly onto your Day & Week schedules and corridor map, alongside a redesigned Copilot stream and visual release center.",
    },
    features: [
      {
        id: "flight-schedule",
        tag: { zh: "日程与时区", en: "Schedule & TZ" },
        title: { zh: "航班与行程自动映射周 / 日日程", en: "Automatic Trip & Flight Schedule Projection" },
        summary: {
          zh: "在出行舱录入的航班与定时活动会自动换算到你的家乡时区，直接出现在周视图与日视图时间轴上。",
          en: "Timed flights and itinerary stops convert cleanly into your home timezone across both Week Matrix and Day Timeline.",
        },
        points: {
          zh: [
            "跨时区起降自动换算（如东京 13:55–15:50 映射为上海 12:55–14:50），并保留当地时间角标",
            "自动计入每日忙碌时长、空闲槽位与冲突检测，避免飞行途中被误排会议",
            "出行期间每日顶部显示可点击的行程条（如 日本札幌 · D1/D2），一键直达出行舱",
          ],
          en: [
            "Converts cross-timezone departures & arrivals into your home timezone with local-time hints",
            "Counts flight windows toward busy minutes, free-slot discovery, and conflict detection",
            "Shows clickable trip day banners (e.g. Sapporo · D1/D2) across every day of your trip",
          ],
        },
        visual: "flight_schedule",
        animated: true,
        jumpCabin: "schedule",
      },
      {
        id: "flight-corridor",
        tag: { zh: "出行舱", en: "Trips" },
        title: { zh: "跨城航线走廊动线地图", en: "Multi-City Flight Corridor Route Map" },
        summary: {
          zh: "即使行程中只录入了多段航班，动线地图也能自动绘制跨城弧线航路，不再出现空白画布。",
          en: "Even transit-only itineraries now render curved flight arcs with distances, durations, and airport cards.",
        },
        points: {
          zh: [
            "自动识别常见机场与城市坐标（如杭州 HGH、大阪 KIX、札幌 CTS、东京 NRT），以贝塞尔弧线绘制航路",
            "全部天数视图自动去重同城机场坐标，按天筛选可单独查看去程或返程航段",
            "包含酒店/景点时自动支持「城市动线 / 航线走廊」双视角切换，并新增札幌地标出示卡",
          ],
          en: [
            "Plots recognized airports with curved Bezier arcs, flight badges, distances, and durations",
            "Deduplicates shared hubs on All Days while keeping Day-by-Day outbound & return views crisp",
            "Supports City Route / Flight Corridor toggle when local stops exist, plus Sapporo driver cards",
          ],
        },
        visual: "flight_corridor",
        animated: true,
        jumpCabin: "trips",
      },
      {
        id: "editorial-chat",
        tag: { zh: "交流舱", en: "Copilot Dock" },
        title: { zh: "全新编辑流对话 UI 与一体化确认卡", en: "Editorial Chat Stream & Unified Plan Card" },
        summary: {
          zh: "告别多层嵌套边框与生硬纯文本块，把回执、清单与确认按钮整合为一张轻盈顺手的卡片。",
          en: "Replaces nested bordered widgets with an airy editorial stream, rich text formatting, and one unified change card.",
        },
        points: {
          zh: [
            "一体化变更卡 `.orbit-plan-card` 整合步骤预览、领域图标、确认写入、定位查看、回放与撤回",
            "新增轻量富文本渲染：自动美化要点列表、加粗重点、航班号胶囊与等宽时间段",
            "修复「继续？」「可以帮我录入吗？」等追问被误判为只读问答的问题，底部升级自适应圆角输入胶囊",
          ],
          en: [
            "Merges receipts, action badges, and step manifests into one tactile confirmation card",
            "Formats bullet lists, bold callouts, flight code pills, and tabular timestamps automatically",
            "Preserves actions on polite follow-ups ('Continue?', 'Can you import this?') with an auto-growing composer",
          ],
        },
        visual: "editorial_chat",
        animated: true,
        jumpCabin: "triage",
      },
      {
        id: "release-center",
        tag: { zh: "版本中心", en: "Release Center" },
        title: { zh: "界面常驻版本号与可视化更新日志", en: "Persistent Version Badge & Visual Changelog" },
        summary: {
          zh: "侧边栏、顶栏、登录页与 ⌘K 指令面板均可随时查看当前版本号与构建号，新版发布自动弹出图文说明。",
          en: "Always see your live semantic version & build hash, with an automatic What's New visual showcase on every upgrade.",
        },
        points: {
          zh: [
            "侧边栏与移动端顶栏常驻版本徽章（v0.5.0），未读新版自动点亮提示圆点",
            "每次上线新版本后首次打开自动弹出图文/动效更新日志，随时可回看历史版本",
            "支持在每项更新卡片内一键「前往体验」，直接跳转到对应功能舱",
          ],
          en: [
            "Persistent version pill in the sidebar, topbar, login screen, and Command Palette",
            "Automatically highlights detailed feature points with motion previews whenever Orbit updates",
            "Includes one-click 'Try it' shortcuts straight to each upgraded cabin",
          ],
        },
        visual: "release_center",
        animated: false,
      },
    ],
  },
  {
    version: "v0.4.0",
    date: "2026-12-08",
    headline: {
      zh: "毫秒级流式秒回 · Prism 虚拟鼠标演示 · 一键建程入舱",
      en: "Instant Streaming Replies, Guided Virtual Cursor & 1-Click Trip Import",
    },
    intro: {
      zh: "借鉴 Prism 交互标准，全面升级交流舱发送响应速度、跨舱虚拟指针演示以及从截图一键创建完整多航段行程的能力。",
      en: "Upgrades Copilot responsiveness to 0ms optimistic sends, adds a Prism-inspired guided virtual pointer, and supports atomic multi-flight trip creation.",
    },
    features: [
      {
        id: "virtual-cursor",
        tag: { zh: "协同动效", en: "Guided UX" },
        title: { zh: "0ms 乐观上屏流式对话 & 虚拟鼠标跟随", en: "0ms Streaming Chat & Guided Virtual Cursor" },
        summary: {
          zh: "回车瞬间上屏并开启 60fps 渐进打字机流式输出，支持「演示 / 极速」双模式跨舱自动点击引导。",
          en: "Messages appear immediately with 60fps typewriter streaming and optional guided virtual mouse walkthroughs.",
        },
        points: {
          zh: [
            "后端 SSE 增量解码 JSON 回复字段，搭配中止生成按钮与实时进度光带",
            "演示模式下虚拟指针平滑移动并触发双环点击水波纹，检测到手动滚轮或点击立即暂停礼让",
          ],
          en: [
            "Incremental SSE JSON reply streaming with instant Stop control and top shimmer bar",
            "Smooth virtual cursor with double-ring click ripples that pauses immediately on manual input",
          ],
        },
        visual: "virtual_cursor",
        animated: true,
        jumpCabin: "triage",
      },
      {
        id: "multi-flight-import",
        tag: { zh: "智能入舱", en: "Smart Ingest" },
        title: { zh: "订单截图直读与多航段一键建程", en: "Screenshot Vision & Atomic Multi-Flight Import" },
        summary: {
          zh: "粘贴航班截图后无需手动先建旅行，伙伴直接组装「新建行程 + 多段航班」整包草稿一键写入。",
          en: "Upload a flight screenshot and confirm one atomic bundle that creates the trip and every cross-timezone flight leg.",
        },
        points: {
          zh: [
            "新增 `create_trip` 动作与 `trip_id: new` 跨步骤自动绑定，支持完整日期与起降时区字段",
            "整包写入支持一键原子撤回，误操作可干净回滚",
          ],
          en: [
            "Atomic `create_trip` + `trip_id: new` chaining preserves dates, badges, and origin/destination timezones",
            "Full one-click undo cleanly reverses the entire imported trip bundle",
          ],
        },
        visual: "multi_flight_import",
        animated: true,
        jumpCabin: "trips",
      },
    ],
  },
  {
    version: "v0.3.0",
    date: "2026-12-07",
    headline: {
      zh: "六席全身动态萌宠伙伴 · 双轨日程共享门户",
      en: "Six Animated Companions & Dual-Track Schedule Sharing Portal",
    },
    intro: {
      zh: "确立 Orbit 轻松温暖的六席伙伴形象与右下角灵动伴飞体验，同时上线免登录口令保护的外部日程门户。",
      en: "Introduces Orbit's six full-body animated companions and privacy-tiered schedule sharing & task delegation.",
    },
    features: [
      {
        id: "companions-cast",
        tag: { zh: "六席伙伴", en: "Companions" },
        title: { zh: "六席全身动态立绘与右下角灵动栖息", en: "Full-Body Animated Companions & Corner Perch" },
        summary: {
          zh: "总管德文 Navi、蓝金 Tempo、小猎豹 Forge、豹猫 Roam、小灵缇 Iggy 与阿比 Scout 全员焕新。",
          en: "Devon Navi, Bluegold Tempo, Cheetah Forge, Bengal Roam, Iggy, and Aby Scout with live sit/walk/nap poses.",
        },
        points: {
          zh: [
            "登录舞台支持切换 6 位伙伴与乖巧坐姿 / 元气迈步 / 打盹猫团 / 摸摸头互动",
            "工作台右下角常驻动态栖息角，随时根据当前舱室低语提示并一键唤起交流舱",
          ],
          en: [
            "Interactive login playground with pose switching and pat reactions across all 6 companions",
            "Ambient bottom-right perch whispers cabin-aware cues and opens the Copilot dock in one tap",
          ],
        },
        visual: "companions_cast",
        animated: true,
        jumpCabin: "agents",
      },
      {
        id: "delegation-portal",
        tag: { zh: "隐私协同", en: "Delegation" },
        title: { zh: "双轨日程共享门户与受控委派", en: "Dual-Track Schedule Portal & Controlled Delegation" },
        summary: {
          zh: "支持按「仅闲忙 / 完整详情」档位安全分享你的日程，外部访客或成员的排期提议均须分诊台确认。",
          en: "Share free/busy or full availability via passcode-protected portal links; all proposals land in Triage for approval.",
        },
        points: {
          zh: [
            "服务端硬脱敏：闲忙模式下绝不泄露日程标题与私密行李清单",
            "支持一键重置门户链接、口令保护以及同实例成员独立授权",
          ],
          en: [
            "Server-side redaction guarantees private titles and packing checklists never leak in free/busy mode",
            "Supports instant link rotation, optional passcode lock, and per-member workspace grants",
          ],
        },
        visual: "delegation_portal",
        animated: false,
        jumpCabin: "schedule",
      },
    ],
  },
];
