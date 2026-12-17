import { useEffect, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { CURRENT_VERSION, RELEASES, type ReleaseVisualId } from "../releases";
import type { Cabin, Locale } from "../types";
import { MascotAvatar } from "./MascotAvatar";

export interface ReleaseProps {
  onViewed?: () => void;
  onClose: () => void;
  locale: Locale;
  t: (key: string, vars?: Record<string, string | number>) => string;
  buildRev?: string;
  onJumpCabin?: (cabin: Cabin) => void;
}

function ReleaseVisualStage({ visual, locale }: { visual: ReleaseVisualId; locale: Locale }) {
  const zh = locale === "zh";
  switch (visual) {
    case "photo_queue":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="14" className="rn-panel" />
          {[1, 0.7, 0.38].map((progress, i) => (
            <g key={i} transform={`translate(${33 + i * 102} 24)`}>
              <rect width="84" height="72" rx="13" className="rn-card-surface" />
              <rect width="84" height="72" rx="13" fill="none" stroke="currentColor" opacity=".15" />
              <rect width="84" height="72" rx="13" fill="none" stroke="var(--accent)" strokeWidth="3"
                strokeLinecap="round" pathLength="100" strokeDasharray={`${progress * 100} 100`} />
              <circle cx={22 + i * 10} cy="20" r="7" className="rn-pill-accent" opacity=".7" />
              <path d="M7 54 30 31 47 48 58 37 77 55V60Q77 65 71 65H13Q7 65 7 60Z" className="rn-pill-accent" opacity=".4" />
              <circle cx="78" cy="6" r="9" className="rn-card-surface" />
              <path d="m75 3 6 6m-6 0 6-6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </g>
          ))}
          <text x="33" y="126" className="rn-txt-sm">{zh ? "把这几张票据放到本次出行" : "Save these receipts to this trip"}</text>
        </svg>
      );
    case "navi_task_receipt":
    case "calendar_access":
    case "flight_transfer":
    case "expense_receipt":
    case "push_receipt": {
      const [title, source, detail, outcome] = {
        navi_task_receipt: zh ? ["Navi", "整理周报", "明早留半小时", "已排入日程 · 09:30 – 10:00"] : ["Navi", "Weekly report", "Block 30 minutes tomorrow morning", "Scheduled · 09:30 – 10:00"],
        calendar_access: zh ? ["他人行程", "提议时段", "共享权限已变更", "请重新选择成员"] : ["Shared calendar", "Propose a time", "Sharing permissions changed", "Choose a member again"],
        flight_transfer: zh ? ["改签核对", "17:00   机场接驳", "17:10   航班到达", "接驳早于到达 10 分钟"] : ["Flight change", "17:00   Airport shuttle", "17:10   Flight arrival", "Shuttle leaves 10 minutes before arrival"],
        expense_receipt: zh ? ["账本", "车费   JPY 1,300", "重新连接后核对回执", "已入账 · 共 1 笔"] : ["Ledger", "Taxi   JPY 1,300", "Checked receipt after reconnecting", "Recorded · 1 entry"],
        push_receipt: zh ? ["通知回执", "电脑   浏览器已接受", "手机   显示失败", "检查手机通知权限"] : ["Notification receipts", "Desktop   Accepted by browser", "Phone   Display failed", "Check phone notification settings"],
      }[visual];
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="14" className="rn-panel" />
          <text x="30" y="35" className="rn-txt-bold">{title}</text>
          <rect x="28" y="46" width="304" height="58" rx="9" className="rn-card-surface" />
          <text x="43" y="69" className="rn-txt-bold">{source}</text>
          <text x="43" y="90" className="rn-txt-sm">{detail}</text>
          <circle cx="36" cy="125" r="4" className="rn-pill-accent" />
          <text x="49" y="129" className="rn-mono-accent">{outcome}</text>
        </svg>
      );
    }
    case "ledger_entry_split":
    case "ledger_personal_report": {
      const split = visual === "ledger_entry_split";
      const heading = split ? (zh ? "晚餐 · 小雨付款" : "Dinner · Paid by Rain") : (zh ? "小雨的个人报表" : "Rain’s statement");
      const labels = split ? (zh ? ["小雨", "阿宁", "合计"] : ["Rain", "Ning", "Total"])
        : (zh ? ["实际付款", "个人承担", "待收"] : ["Paid", "Your share", "Due to you"]);
      const amounts = split ? ["120.00", "60.00", "180.00"] : ["180.00", "120.00", "60.00"];
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <text x="30" y="35" className="rn-txt-bold">{heading}</text>
          <text x="328" y="35" textAnchor="end" className="rn-mono-accent">{split ? (zh ? "编辑分摊" : "Edit split") : (zh ? "只读" : "Read only")}</text>
          <rect x="30" y="45" width="300" height="58" rx="8" className="rn-card-surface" />
          {labels.map((label, i) => (
            <g key={label} transform={`translate(0 ${[67, 89, 127][i]})`}>
              <text x="44" className={i === 2 ? "rn-txt-bold" : "rn-txt-sm"}>{label}</text>
              <text x="315" textAnchor="end" className={i === 2 ? "rn-mono-accent" : "rn-txt-sm"}>CNY {amounts[i]}</text>
            </g>
          ))}
        </svg>
      );
    }
    case "trip_tab_layout":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <rect x="30" y="22" width="100" height="21" rx="10" className="rn-pill-accent" />
          <text x="80" y="36" textAnchor="middle" className="rn-pill-txt">{zh ? "全部同行人" : "All travelers"}</text>
          {(zh ? ["总览", "存根", "备忘", "地图", "账本"] : ["Overview", "Vault", "Memos", "Map", "Ledger"]).map((label, i) => (
            <text key={label} x={57 + i * 61} y="65" textAnchor="middle" className={i === 0 ? "rn-mono-accent" : "rn-txt-sm"}>{label}</text>
          ))}
          <rect x="36" y="71" width="42" height="2" rx="1" className="rn-accent-fill" />
          <rect x="30" y="83" width="300" height="51" rx="8" className="rn-card-surface" />
          <text x="44" y="103" className="rn-mono-accent">08:30 – 09:00</text>
          <text x="44" y="122" className="rn-txt-bold">{zh ? "京都站 · 在中央入口集合" : "Kyoto Station · Meet at the central entrance"}</text>
        </svg>
      );
    case "local_chat_draft":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <text x="30" y="36" className="rn-txt-bold">{zh ? "私人收件箱" : "Private inbox"}</text>
          <text x="328" y="36" textAnchor="end" className="rn-mono-accent">{zh ? "已暂存到本机" : "Saved on this device"}</text>
          <rect x="30" y="48" width="300" height="80" rx="8" className="rn-card-surface" />
          <text x="44" y="74" className="rn-txt-bold">{zh ? "帮我整理京都的住宿和车票…" : "Organize my hotel and tickets for Kyoto…"}</text>
          <rect x="44" y="90" width="104" height="23" rx="6" className="rn-card-tint" />
          <text x="96" y="105" textAnchor="middle" className="rn-txt-sm">{zh ? "京都车票.pdf" : "Kyoto-ticket.pdf"}</text>
          <text x="315" y="105" textAnchor="end" className="rn-mono-accent">{zh ? "继续编辑" : "Resume draft"}</text>
        </svg>
      );
    case "resume_pdf":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <rect x="30" y="26" width="300" height="104" rx="9" className="rn-card-surface" />
          <text x="46" y="51" className="rn-txt-bold">{zh ? "行程单.pdf" : "Itinerary.pdf"}</text>
          <text x="314" y="51" textAnchor="end" className="rn-mono-accent">3 / 9 MiB</text>
          {Array.from({ length: 9 }, (_, i) => (
            <rect key={i} x={46 + i * 30} y="65" width="26" height="10" rx="3"
              className={i < 3 ? "rn-accent-fill" : "rn-card-tint"} />
          ))}
          <text x="46" y="106" className="rn-txt">{zh ? "已保留上传进度" : "Progress saved"}</text>
          <rect x="196" y="89" width="118" height="25" rx="8" className="rn-pill-accent" />
          <text x="255" y="106" textAnchor="middle" className="rn-pill-txt">{zh ? "重选文件续传" : "Reselect file"}</text>
        </svg>
      );
    case "phone_trip_navigation": {
      const labels = zh ? ["总览", "存根", "备忘", "地图", "账本", "同行人"] : ["Overview", "Vault", "Memos", "Map", "Ledger", "Travelers"];
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <rect x="29" y="27" width="302" height="46" rx="8" className="rn-card-surface" />
          <text x="48" y="55" className="rn-txt-bold">{zh ? "行程凭证网盘" : "Trip Document Vault"}</text>
          <rect x="29" y="92" width="302" height="38" rx="6" className="rn-card-surface" />
          {labels.map((label, index) => (
            <text key={label} x={54 + index * 50} y="115" textAnchor="middle"
              className={index === 1 ? "rn-mono-accent" : "rn-mono-sm"}>{label}</text>
          ))}
          <rect x="94" y="121" width="20" height="2" rx="1" className="rn-accent-fill" />
        </svg>
      );
    }
    case "companion_record_lookup":
    case "debt_repayments": {
      const debt = visual === "debt_repayments";
      const rows = debt
        ? (zh ? ["垫付", "已还", "未还"] : ["Advanced", "Repaid", "Outstanding"])
        : (zh ? ["查找任务", "核对目标项目", "确认移动"] : ["Find task", "Check destination", "Confirm move"]);
      const values = debt ? ["1,200.00", "300.00", "900.00"]
        : (zh ? ["项目简报", "春季计划", "已完成"] : ["Project brief", "Spring plan", "Done"]);
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          {rows.map((label, index) => (
            <g key={label} transform={`translate(26 ${22 + index * 39})`}>
              <rect width="308" height="33" rx="6" className={index === 2 ? "rn-card-tint" : "rn-card-surface"} />
              <text x="14" y="21" className="rn-txt-bold">{label}</text>
              <text x="294" y="21" textAnchor="end" className="rn-mono-accent">{values[index]}</text>
            </g>
          ))}
        </svg>
      );
    }
    case "triage_current_duties":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <text x="32" y="36" className="rn-txt-bold">{zh ? "待你确认" : "Needs Your Review"}</text>
          <rect x="30" y="48" width="300" height="34" rx="7" className="rn-card-surface" />
          <circle cx="47" cy="65" r="5" className="rn-accent-fill" />
          <text x="62" y="69" className="rn-txt">{zh ? "Roam · 行程住宿提醒" : "Roam · Missing Stay"}</text>
          <rect x="30" y="91" width="300" height="34" rx="7" className="rn-card-surface" />
          <circle cx="47" cy="108" r="5" className="rn-accent-fill" />
          <text x="62" y="112" className="rn-txt">{zh ? "Navi · 今日专注建议" : "Navi · Focus Time Today"}</text>
        </svg>
      );
    case "coop_ai_flights_merge_track":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <rect x="30" y="28" width="138" height="26" rx="7" className="rn-card-tint" />
            <text x="99" y="45" textAnchor="middle" className="rn-mono-sm">{zh ? "帮我添加 B 的机票" : "Add B's flights"}</text>
            <rect x="30" y="60" width="138" height="38" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="99" y="76" textAnchor="middle" className="rn-txt-bold">{zh ? "待确认 · 2 段航班" : "Confirm · 2 flights"}</text>
            <text x="99" y="90" textAnchor="middle" className="rn-mono-sm">{zh ? "归属 B 个人支线" : "Assigned to B"}</text>
            <rect x="30" y="104" width="138" height="24" rx="6" className="rn-card-tint" />
            <text x="99" y="120" textAnchor="middle" className="rn-mono-sm">{zh ? "联网时也能出确认卡" : "Works with web search"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="184" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <rect x="192" y="28" width="62" height="40" rx="7" className="rn-card-tint" />
            <text x="223" y="46" textAnchor="middle" className="rn-mono-sm">{zh ? "个人行程" : "Personal"}</text>
            <text x="223" y="59" textAnchor="middle" className="rn-mono-sm">{zh ? "7 项" : "7 items"}</text>
            <path d="M 256 48 L 270 48" stroke="var(--accent)" strokeWidth="2" />
            <polygon points="276,48 268,44 268,52" fill="var(--accent)" />
            <rect x="278" y="28" width="52" height="40" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="304" y="46" textAnchor="middle" className="rn-mono-sm">{zh ? "共享" : "Shared"}</text>
            <text x="304" y="59" textAnchor="middle" className="rn-mono-sm">{zh ? "行程" : "trip"}</text>
            <rect x="192" y="78" width="138" height="22" rx="6" className="rn-card-tint" />
            <text x="261" y="93" textAnchor="middle" className="rn-mono-sm">{zh ? "按日期对齐 · 跳过重复" : "Date-aligned · dedup"}</text>
            <rect x="192" y="106" width="138" height="22" rx="6" className="rn-card-tint" />
            <text x="261" y="121" textAnchor="middle" className="rn-mono-sm">{zh ? "原行程进垃圾站可恢复" : "Original kept in Trash"}</text>
          </g>
        </svg>
      );

    case "vault_visibility_toggle":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <rect x="22" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
          <rect x="30" y="30" width="26" height="22" rx="5" fill="#c44536" fillOpacity="0.18" />
          <text x="43" y="45" textAnchor="middle" className="rn-mono-sm">PDF</text>
          <text x="112" y="45" textAnchor="middle" className="rn-txt-bold">{zh ? "机票行程单" : "Flight ticket"}</text>
          <rect x="30" y="62" width="74" height="20" rx="10" fill="var(--accent)" fillOpacity="0.14" />
          <text x="67" y="76" textAnchor="middle" className="rn-mono-sm">{zh ? "同行共享" : "Shared"}</text>
          <text x="99" y="112" textAnchor="middle" className="rn-mono-sm">{zh ? "全部同行人可查阅" : "Visible to all"}</text>
          <rect x="184" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
          <rect x="192" y="30" width="26" height="22" rx="5" className="rn-card-tint" />
          <text x="205" y="45" textAnchor="middle" className="rn-mono-sm">IMG</text>
          <text x="274" y="45" textAnchor="middle" className="rn-txt-bold">{zh ? "护照照片" : "Passport"}</text>
          <rect x="192" y="62" width="86" height="20" rx="10" className="rn-card-tint" />
          <text x="235" y="76" textAnchor="middle" className="rn-mono-sm">{zh ? "仅自己可见" : "Only me"}</text>
          <text x="261" y="112" textAnchor="middle" className="rn-mono-sm">{zh ? "上传者一键切换" : "Uploader toggles"}</text>
        </svg>
      );

    case "trip_shared_spine_split_tracks":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <rect x="29" y="27" width="46" height="18" rx="9" fill="var(--accent)" fillOpacity="0.16" stroke="var(--accent)" strokeOpacity="0.45" />
            <text x="52" y="39" textAnchor="middle" className="rn-mono-sm">{zh ? "全部" : "All"}</text>
            <rect x="79" y="27" width="44" height="18" rx="9" fill="#2563eb" fillOpacity="0.15" />
            <text x="101" y="39" textAnchor="middle" className="rn-mono-sm">Simon</text>
            <rect x="127" y="27" width="42" height="18" rx="9" fill="#d97706" fillOpacity="0.16" />
            <text x="148" y="39" textAnchor="middle" className="rn-mono-sm">Lin</text>
            <rect x="29" y="51" width="140" height="24" rx="6" className="rn-card-tint" />
            <circle cx="38" cy="63" r="3.5" fill="#2563eb" />
            <text x="104" y="67" textAnchor="middle" className="rn-mono-sm">{zh ? "HGH → CTS · 个人航班" : "HGH → CTS · Track A"}</text>
            <rect x="29" y="79" width="140" height="24" rx="6" className="rn-card-tint" />
            <circle cx="38" cy="91" r="3.5" fill="#d97706" />
            <text x="104" y="95" textAnchor="middle" className="rn-mono-sm">{zh ? "PVG → CTS · 旅伴航班" : "PVG → CTS · Track B"}</text>
            <rect x="29" y="107" width="140" height="22" rx="6" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.36" />
            <text x="99" y="121" textAnchor="middle" className="rn-mono-sm">{zh ? "连住第1–4天 · 全员共住" : "Day 1–4 Hotel · Shared"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="184" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <text x="261" y="38" textAnchor="middle" className="rn-txt-bold">{zh ? "双层行前准备清单" : "Dual Packing Lists"}</text>
            <rect x="192" y="47" width="138" height="36" rx="7" fill="var(--accent)" fillOpacity="0.13" stroke="var(--accent)" strokeOpacity="0.35" />
            <text x="261" y="62" textAnchor="middle" className="rn-txt-bold">{zh ? "公共必带 · 全员可见" : "Shared Group Gear"}</text>
            <text x="261" y="75" textAnchor="middle" className="rn-mono-sm">{zh ? "插线板 / 泡澡垫 · 可认领" : "Wi-Fi / Adapter · Co-check"}</text>
            <rect x="192" y="90" width="138" height="36" rx="7" className="rn-card-tint" />
            <text x="261" y="105" textAnchor="middle" className="rn-txt-bold">{zh ? "个人行李 · 各自生成" : "My Personal Luggage"}</text>
            <text x="261" y="118" textAnchor="middle" className="rn-mono-sm">{zh ? "证件 · 衣物 · 天气专属" : "Private Smart Packing"}</text>
          </g>
        </svg>
      );

    case "convergence_dual_corridor_map":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <path d="M 46 50 Q 98 28 146 72" fill="none" stroke="#2563eb" strokeWidth="2.4" strokeDasharray="5 3" />
            <path d="M 46 98 Q 98 114 146 72" fill="none" stroke="#d97706" strokeWidth="2.4" strokeDasharray="5 3" />
            <circle cx="46" cy="50" r="13.5" fill="#2563eb" />
            <text x="46" y="52.6" textAnchor="middle" fill="#ffffff" fontSize="7.4" fontWeight="700" fontFamily="var(--mono)">HGH</text>
            <circle cx="46" cy="98" r="13.5" fill="#d97706" />
            <text x="46" y="100.6" textAnchor="middle" fill="#ffffff" fontSize="7.4" fontWeight="700" fontFamily="var(--mono)">PVG</text>
            <circle cx="146" cy="72" r="15" fill="var(--accent)" />
            <text x="146" y="74.8" textAnchor="middle" fill="var(--accent-ink)" fontSize="8" fontWeight="700" fontFamily="var(--mono)">CTS</text>
            <text x="99" y="129" textAnchor="middle" className="rn-mono-sm">{zh ? "双色航线走廊 · 目的地汇合" : "Dual Flight Corridors"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="184" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <rect x="192" y="28" width="138" height="44" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="261" y="44" textAnchor="middle" className="rn-txt-bold">{zh ? "CTS 抵达汇合 · 差 45m" : "Converge at CTS · 45m"}</text>
            <text x="261" y="60" textAnchor="middle" className="rn-mono-sm">{zh ? "15:50 先到 · 共赴日航酒店" : "15:50 & 16:35 → Shared Stay"}</text>
            <rect x="192" y="79" width="138" height="22" rx="6" className="rn-card-tint" />
            <text x="261" y="94" textAnchor="middle" className="rn-mono-sm">{zh ? "按人查漏 · 零跨人误报" : "Per-Traveler Gap Radar"}</text>
            <rect x="192" y="106" width="138" height="22" rx="6" className="rn-card-tint" />
            <text x="261" y="121" textAnchor="middle" className="rn-mono-sm">{zh ? "个人日程表纯净隔离" : "Personal Calendar Isolation"}</text>
          </g>
        </svg>
      );

    case "pwa_offline_vault_pack":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <rect x="30" y="28" width="138" height="32" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="99" y="42" textAnchor="middle" className="rn-txt-bold">{zh ? "本机持久文件桶" : "Local File Vault"}</text>
            <text x="99" y="54" textAnchor="middle" className="rn-mono-sm">{zh ? "离线已就绪 3/3 份" : "Offline 3/3 Ready"}</text>
            <rect x="30" y="68" width="138" height="26" rx="6" className="rn-card-tint" />
            <rect x="36" y="73" width="24" height="16" rx="4" fill="#c44536" fillOpacity="0.2" />
            <text x="48" y="84" textAnchor="middle" className="rn-mono-sm">PDF</text>
            <text x="114" y="85" textAnchor="middle" className="rn-mono-sm">{zh ? "机票 · 本机已缓存" : "Ticket · Cached"}</text>
            <rect x="30" y="100" width="138" height="24" rx="6" className="rn-card-tint" />
            <text x="99" y="116" textAnchor="middle" className="rn-mono-sm">{zh ? "Blob 秒开 · 原生分享" : "Blob View · Share"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="184" y="20" width="154" height="116" rx="10" className="rn-card-surface" />
            <text x="261" y="39" textAnchor="middle" className="rn-txt-bold">{zh ? "一键打包整趟行程" : "1-Click Trip Pack"}</text>
            <rect x="192" y="48" width="138" height="24" rx="6" className="rn-card-tint" />
            <text x="261" y="64" textAnchor="middle" className="rn-mono-sm">{zh ? "日程 + 路线图 + 备忘录" : "Schedule + Map + Memo"}</text>
            <rect x="192" y="78" width="138" height="24" rx="6" fill="var(--accent)" fillOpacity="0.13" />
            <text x="261" y="94" textAnchor="middle" className="rn-mono-sm">{zh ? "跨版本升级持久保留" : "Survives App Updates"}</text>
            <text x="261" y="120" textAnchor="middle" className="rn-mono-sm">{zh ? "退出登录自动安全擦除" : "Auto-wipe on Logout"}</text>
          </g>
        </svg>
      );

    case "airplane_mode_cold_boot":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="152" height="116" rx="10" className="rn-card-surface" />
            <rect x="30" y="28" width="136" height="32" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="98" y="42" textAnchor="middle" className="rn-txt-bold">{zh ? "飞行模式 · 冷启动" : "Airplane Cold Boot"}</text>
            <text x="98" y="54" textAnchor="middle" className="rn-mono-sm">{zh ? "免白屏 · 免退回登录" : "No Login Kickout"}</text>
            <rect x="30" y="68" width="65" height="24" rx="6" className="rn-card-tint" />
            <text x="62.5" y="84" textAnchor="middle" className="rn-mono-sm">{zh ? "出行舱" : "Trips"}</text>
            <rect x="101" y="68" width="65" height="24" rx="6" className="rn-card-tint" />
            <text x="133.5" y="84" textAnchor="middle" className="rn-mono-sm">{zh ? "账本舱" : "Ledgers"}</text>
            <text x="98" y="116" textAnchor="middle" className="rn-mono-sm">{zh ? "八大舱位快照全可读" : "All 8 Cabins Readable"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="182" y="20" width="156" height="116" rx="10" className="rn-card-surface" />
            <text x="260" y="39" textAnchor="middle" className="rn-txt-bold">{zh ? "状态感知 · 自动重连" : "Smart Sync & Resume"}</text>
            <rect x="192" y="48" width="136" height="24" rx="6" className="rn-card-tint" />
            <circle cx="204" cy="60" r="4" fill="var(--accent)" />
            <text x="266" y="64" textAnchor="middle" className="rn-mono-sm">{zh ? "顶栏离线模式提示" : "Offline Mode Pill"}</text>
            <rect x="192" y="78" width="136" height="46" rx="6" className="rn-card-tint" />
            <text x="260" y="96" textAnchor="middle" className="rn-txt-bold">{zh ? "断网自动省电静默" : "Zero Background Noise"}</text>
            <text x="260" y="113" textAnchor="middle" className="rn-mono-sm">{zh ? "恢复信号即刻刷新云端" : "Auto-sync when online"}</text>
          </g>
        </svg>
      );

    case "connections_orbit_graph":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="160" height="116" rx="10" className="rn-card-surface" />
            <circle cx="102" cy="78" r="26" fill="none" stroke="var(--accent)" strokeOpacity="0.38" strokeWidth="1.2" />
            <circle cx="102" cy="78" r="44" fill="none" stroke="currentColor" strokeOpacity="0.16" strokeWidth="1.1" strokeDasharray="3 3" />
            <line x1="102" y1="78" x2="126" y2="62" stroke="var(--accent)" strokeOpacity="0.6" strokeWidth="1.4" strokeDasharray="2 2" />
            <circle cx="102" cy="78" r="10" fill="var(--accent)" fillOpacity="0.18" stroke="var(--accent)" strokeWidth="1.6" />
            <text x="102" y="81" textAnchor="middle" className="rn-txt-bold">{zh ? "你" : "You"}</text>
            <circle cx="126" cy="62" r="7.5" className="rn-card-tint" stroke="var(--accent)" strokeWidth="1.6" />
            <text x="126" y="65" textAnchor="middle" className="rn-mono-sm">L</text>
            <circle cx="77" cy="92" r="7.5" className="rn-card-tint" stroke="var(--accent)" strokeWidth="1.6" />
            <text x="77" y="95" textAnchor="middle" className="rn-mono-sm">A</text>
            <circle cx="64" cy="56" r="7.5" className="rn-card-tint" stroke="currentColor" strokeOpacity="0.55" strokeWidth="1.3" strokeDasharray="2.5 2" />
            <text x="64" y="59" textAnchor="middle" className="rn-mono-sm">C</text>
            <circle cx="141" cy="96" r="7.5" className="rn-card-tint" stroke="currentColor" strokeOpacity="0.55" strokeWidth="1.3" strokeDasharray="2.5 2" />
            <text x="141" y="99" textAnchor="middle" className="rn-mono-sm">K</text>
            <text x="102" y="130" textAnchor="middle" className="rn-mono-sm">{zh ? "同心星轨 · 好友与外部关系网" : "Concentric Orbit Network"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="190" y="20" width="148" height="116" rx="10" className="rn-card-surface" />
            <rect x="198" y="28" width="132" height="32" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="264" y="42" textAnchor="middle" className="rn-txt-bold">{zh ? "专属加友与注册邀请" : "Personal Friend Link"}</text>
            <text x="264" y="54" textAnchor="middle" className="rn-mono-sm">/?friend=...&amp;invite</text>
            <rect x="198" y="68" width="132" height="26" rx="6" className="rn-card-tint" />
            <text x="264" y="85" textAnchor="middle" className="rn-mono-sm">{zh ? "外部档案绑定后自动升级" : "Auto-merge on signup"}</text>
            <rect x="198" y="100" width="132" height="24" rx="6" className="rn-card-tint" />
            <text x="264" y="116" textAnchor="middle" className="rn-mono-sm">{zh ? "时区 · 偏好 · 30天垃圾站" : "TZ · Prefs · 30d Trash"}</text>
          </g>
        </svg>
      );

    case "cross_cabin_network_picker":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="152" height="116" rx="10" className="rn-card-surface" />
            <text x="98" y="38" textAnchor="middle" className="rn-txt-bold">{zh ? "跨舱一键点选同路人" : "1-Tap Cabin Picker"}</text>
            <rect x="30" y="48" width="64" height="22" rx="11" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="62" y="62" textAnchor="middle" className="rn-mono-sm">+ @lin</text>
            <rect x="100" y="48" width="66" height="22" rx="11" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="133" y="62" textAnchor="middle" className="rn-mono-sm">+ @alex</text>
            <rect x="30" y="76" width="136" height="22" rx="11" className="rn-card-tint" strokeDasharray="3 2" />
            <text x="98" y="90" textAnchor="middle" className="rn-mono-sm">{zh ? "+ 陈静 · 外部成员" : "+ Mei · External"}</text>
            <text x="98" y="119" textAnchor="middle" className="rn-mono-sm">{zh ? "出行 · 账本 · 工作 · 日程" : "Trips · Ledger · Work · TZ"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="182" y="20" width="156" height="116" rx="10" className="rn-card-surface" />
            <rect x="190" y="28" width="140" height="24" rx="6" className="rn-card-tint" />
            <text x="200" y="44" className="rn-mono-sm">@avery</text>
            <rect x="190" y="60" width="140" height="66" rx="8" fill="var(--accent)" fillOpacity="0.13" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="260" y="79" textAnchor="middle" className="rn-txt-bold">{zh ? "未注册账号智能引导" : "Smart External Fallback"}</text>
            <text x="260" y="96" textAnchor="middle" className="rn-mono-sm">{zh ? "一键存入联络舱关系网" : "Save to Connections"}</text>
            <text x="260" y="113" textAnchor="middle" className="rn-mono-sm">{zh ? "并复制免注册同行链接" : "& Copy Co-op Link"}</text>
          </g>
        </svg>
      );

    case "agent_pdf_gdrive_vault":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="152" height="116" rx="10" className="rn-card-surface" />
            <rect x="30" y="28" width="136" height="32" rx="7" className="rn-card-tint" />
            <rect x="36" y="34" width="26" height="20" rx="4" fill="#c44536" fillOpacity="0.18" />
            <text x="49" y="47" textAnchor="middle" className="rn-mono-sm">PDF</text>
            <text x="114" y="42" textAnchor="middle" className="rn-txt-bold">{zh ? "机票 / 酒店单" : "Ticket PDF"}</text>
            <text x="114" y="54" textAnchor="middle" className="rn-mono-sm">NH959 · KIX-PVG</text>
            <rect x="30" y="68" width="136" height="28" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.38" />
            <text x="98" y="86" textAnchor="middle" className="rn-txt-bold">{zh ? "Roam 自动提取入舱" : "Auto-extracted"}</text>
            <rect x="30" y="102" width="136" height="24" rx="6" className="rn-card-tint" />
            <text x="98" y="118" textAnchor="middle" className="rn-mono-sm">{zh ? "关联行程卡 · 凭证存根" : "Linked Voucher Stub"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="182" y="20" width="156" height="116" rx="10" className="rn-card-surface" />
            <text x="260" y="39" textAnchor="middle" className="rn-txt-bold">{zh ? "本机网盘 + Drive 备份" : "Local Vault + Drive"}</text>
            <rect x="192" y="48" width="136" height="24" rx="6" className="rn-card-tint" />
            <text x="260" y="64" textAnchor="middle" className="rn-mono-sm">{zh ? "本机直连预览 · 880+ GB" : "Fast Local · 880+ GB"}</text>
            <rect x="192" y="78" width="136" height="24" rx="6" fill="var(--accent)" fillOpacity="0.13" />
            <text x="260" y="94" textAnchor="middle" className="rn-mono-sm">{zh ? "Google Drive 自动双写" : "Google Drive Sync"}</text>
            <text x="260" y="120" textAnchor="middle" className="rn-mono-sm">{zh ? "在线预览 · 下载 · 垃圾站" : "Preview · Download · Trash"}</text>
          </g>
        </svg>
      );

    case "trip_coop_vault_memo":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="152" height="116" rx="10" className="rn-card-surface" />
            <rect x="30" y="28" width="136" height="32" rx="7" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="98" y="42" textAnchor="middle" className="rn-txt-bold">{zh ? "免注册同行共享" : "Zero-Signup Co-op"}</text>
            <text x="98" y="54" textAnchor="middle" className="rn-mono-sm">/?trip_coop=...</text>
            <rect x="30" y="68" width="65" height="24" rx="6" className="rn-card-tint" />
            <text x="62.5" y="84" textAnchor="middle" className="rn-mono-sm">{zh ? "同行共编" : "Co-edit"}</text>
            <rect x="101" y="68" width="65" height="24" rx="6" className="rn-card-tint" />
            <text x="133.5" y="84" textAnchor="middle" className="rn-mono-sm">{zh ? "口令保护" : "Passcode"}</text>
            <text x="98" y="115" textAnchor="middle" className="rn-mono-sm">{zh ? "旅伴可传 PDF · 改备忘" : "Guests upload & edit"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="182" y="20" width="156" height="116" rx="10" className="rn-card-surface" />
            <text x="260" y="39" textAnchor="middle" className="rn-txt-bold">{zh ? "待办清单 · 共享备忘录" : "Trip Todos & Memo"}</text>
            <rect x="192" y="48" width="136" height="22" rx="5" className="rn-card-tint" />
            <circle cx="203" cy="59" r="4" fill="var(--accent)" />
            <text x="214" y="63" className="rn-mono-sm">{zh ? "预订机场接送 / 保险" : "Airport transfer"}</text>
            <rect x="192" y="76" width="136" height="48" rx="6" className="rn-card-tint" />
            <text x="202" y="93" className="rn-txt-bold">{zh ? "# 民宿门锁与集合点" : "# Check-in & Notes"}</text>
            <text x="202" y="111" className="rn-mono-sm">{zh ? "密码 #4512 · 11:00 退房" : "Code #4512 · 11:00 out"}</text>
          </g>
        </svg>
      );

    case "android_gesture_bar_fusion":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="150" height="116" rx="10" className="rn-card-surface" />
            <text x="97" y="40" textAnchor="middle" className="rn-txt-bold">{zh ? "外屏底栏 · 同色贴合" : "Cover Dock · Seamless"}</text>
            <text x="97" y="56" textAnchor="middle" className="rn-mono-sm">{zh ? "告别底部残留绿条" : "No green bottom bar"}</text>
            <rect x="32" y="70" width="130" height="32" rx="6" className="rn-card-tint" />
            <circle cx="52" cy="86" r="4" fill="var(--accent)" />
            <circle cx="82" cy="86" r="4" fill="currentColor" opacity="0.28" />
            <circle cx="112" cy="86" r="4" fill="currentColor" opacity="0.28" />
            <circle cx="142" cy="86" r="4" fill="currentColor" opacity="0.28" />
            <rect x="32" y="104" width="130" height="20" rx="5" className="rn-card-tint" />
            <rect x="73" y="112" width="48" height="3.5" rx="1.75" fill="currentColor" opacity="0.72" />
          </g>
          <g className="rn-slide-b">
            <rect x="182" y="20" width="156" height="116" rx="10" className="rn-card-surface" />
            <rect x="190" y="28" width="140" height="36" rx="8" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <text x="260" y="43" textAnchor="middle" className="rn-txt-bold">{zh ? "动态 Manifest 主题色" : "Dynamic Manifest"}</text>
            <text x="260" y="57" textAnchor="middle" className="rn-mono-sm">theme_color === var(--bg)</text>
            <rect x="190" y="74" width="67" height="22" rx="6" className="rn-card-tint" />
            <text x="223.5" y="88" textAnchor="middle" className="rn-mono-sm">#131917</text>
            <rect x="263" y="74" width="67" height="22" rx="6" className="rn-card-tint" />
            <text x="296.5" y="88" textAnchor="middle" className="rn-mono-sm">#101114</text>
            <text x="260" y="118" textAnchor="middle" className="rn-mono-sm">{zh ? "重装桌面图标即可刷新底栏" : "Re-add icon refreshes OS bar"}</text>
          </g>
        </svg>
      );

    case "four_device_oppo_push":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="22" y="20" width="146" height="116" rx="10" className="rn-card-surface" />
            <rect x="22" y="20" width="24" height="116" rx="10" className="rn-card-tint" />
            <circle cx="34" cy="34" r="4.5" fill="var(--accent)" />
            <rect x="28" y="48" width="12" height="10" rx="3" fill="var(--accent)" fillOpacity="0.22" />
            <rect x="28" y="64" width="12" height="10" rx="3" fill="currentColor" opacity="0.18" />
            <rect x="28" y="80" width="12" height="10" rx="3" fill="currentColor" opacity="0.18" />
            <rect x="124" y="20" width="44" height="116" rx="10" className="rn-card-tint" />
            <text x="52" y="39" className="rn-txt-bold">{zh ? "折叠屏展开" : "Fold Split"}</text>
            <text x="52" y="54" className="rn-mono-sm">{zh ? "68px 栏+分屏" : "68px + chat"}</text>
            <rect x="52" y="66" width="66" height="24" rx="5" className="rn-card-tint" />
            <rect x="52" y="96" width="66" height="24" rx="5" className="rn-card-tint" />
            <text x="146" y="78" textAnchor="middle" className="rn-mono-sm">Navi</text>
          </g>
          <g className="rn-slide-b">
            <rect x="176" y="20" width="162" height="116" rx="10" className="rn-card-surface" />
            <rect x="184" y="28" width="146" height="38" rx="8" fill="var(--accent)" fillOpacity="0.14" stroke="var(--accent)" strokeOpacity="0.4" />
            <circle cx="195" cy="47" r="4.5" fill="var(--accent)" />
            <text x="205" y="43" className="rn-txt-bold">{zh ? "OPPO 本机通知就绪" : "Direct Push Ready"}</text>
            <text x="205" y="58" className="rn-mono-sm">{zh ? "免 FCM · 系统直连" : "Zero-FCM System"}</text>
            <text x="257" y="83" textAnchor="middle" className="rn-mono-sm">{zh ? "PC · iPhone · 安卓 · 折叠屏" : "PC · iPhone · Android · Fold"}</text>
            <rect x="184" y="93" width="71" height="16" rx="8" className="rn-card-tint" />
            <text x="219.5" y="104" textAnchor="middle" className="rn-mono-sm">{zh ? "顶部 0 黑边" : "0px Top Gap"}</text>
            <rect x="259" y="93" width="71" height="16" rx="8" className="rn-card-tint" />
            <text x="294.5" y="104" textAnchor="middle" className="rn-mono-sm">{zh ? "底栏同色贴合" : "Matched Bar"}</text>
            <text x="257" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "合上外屏自动切回底栏" : "Auto dock on cover"}</text>
          </g>
        </svg>
      );

    case "ios_scrolledge_compact":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="26" y="18" width="144" height="120" rx="14" className="rn-card-surface" />
            <rect x="74" y="24" width="48" height="11" rx="5.5" fill="currentColor" opacity="0.82" />
            <text x="38" y="53" className="rn-txt-bold">{zh ? "分诊台" : "Triage"}</text>
            <rect x="78" y="44" width="34" height="12" rx="6" className="rn-card-tint" />
            <text x="95" y="53" textAnchor="middle" className="rn-mono-sm">v0.12.2</text>
            <circle cx="138" cy="50" r="4" fill="none" stroke="currentColor" opacity="0.55" />
            <circle cx="152" cy="50" r="1.3" fill="currentColor" opacity="0.65" />
            <circle cx="156" cy="50" r="1.3" fill="currentColor" opacity="0.65" />
            <circle cx="160" cy="50" r="1.3" fill="currentColor" opacity="0.65" />
            <text x="38" y="74" className="rn-txt-bold">{zh ? "你好，无界首屏" : "Seamless Top"}</text>
            <text x="38" y="88" className="rn-mono-sm">{zh ? "整体上提 34pt · 静止零分割线" : "34pt lift · no static divider"}</text>
            <rect x="36" y="98" width="124" height="30" rx="7" className="rn-card-tint" />
            <text x="46" y="117" className="rn-mono-sm">{zh ? "下滑时平滑浮现 1px 顶边线" : "1px border fades in on scroll"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="184" y="18" width="150" height="120" rx="12" className="rn-card-surface" />
            <text x="196" y="36" className="rn-label">{zh ? "⋯ 快捷设置收纳" : "⋯ QUICK SETTINGS"}</text>
            <rect x="194" y="44" width="130" height="18" rx="5" className="rn-card-tint" />
            <text x="202" y="56" className="rn-mono-sm">{zh ? "六席伙伴 · 风格 · 深浅色" : "Companions · Skin · Theme"}</text>
            <rect x="194" y="66" width="130" height="18" rx="5" className="rn-card-tint" />
            <text x="202" y="78" className="rn-mono-sm">{zh ? "中 / EN 语言 · 退出登录" : "Language · Sign out"}</text>
            <rect x="194" y="92" width="130" height="36" rx="7" fill="var(--accent)" fillOpacity="0.13" />
            <text x="259" y="108" textAnchor="middle" className="rn-txt-bold">{zh ? "94pt 精准零虚化净空" : "94pt Zero-Blur Pocket"}</text>
            <text x="259" y="122" textAnchor="middle" className="rn-mono-sm">{zh ? "WebKit + CoreImage 实测通过" : "WebKit + CoreImage verified"}</text>
          </g>
        </svg>
      );

    case "premium_details_pass":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="24" y="20" width="150" height="26" rx="8" className="rn-card-surface" />
            <rect x="32" y="27" width="12" height="12" rx="3" fill="none" stroke="var(--accent)" />
            <path d="M32 31h12" stroke="var(--accent)" />
            <text x="52" y="37" className="rn-txt-bold">{zh ? "12月18日 周四" : "Thu, Dec 18"}</text>
            <rect x="24" y="54" width="34" height="40" rx="8" className="rn-card-surface" />
            <rect x="62" y="54" width="34" height="40" rx="8" className="rn-card-surface" />
            <rect x="100" y="54" width="34" height="40" rx="8" className="rn-card-surface" />
            <rect x="138" y="54" width="36" height="40" rx="8" className="rn-card-surface" />
            <rect x="33" y="61" width="16" height="16" rx="5" fill="var(--accent)" fillOpacity="0.16" />
            <rect x="71" y="61" width="16" height="16" rx="5" fill="var(--accent)" fillOpacity="0.16" />
            <rect x="109" y="61" width="16" height="16" rx="5" fill="var(--accent)" fillOpacity="0.16" />
            <rect x="148" y="61" width="16" height="16" rx="5" fill="var(--accent)" fillOpacity="0.16" />
            <text x="99" y="110" textAnchor="middle" className="rn-mono-sm">{zh ? "CNY JPY USD EUR HKD · 更多" : "CNY JPY USD EUR HKD · More"}</text>
            <text x="99" y="128" textAnchor="middle" className="rn-mono-sm">{zh ? "餐饮 · 交通 · 住宿 · 门票" : "Dining · Transit · Stay"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="186" y="20" width="148" height="52" rx="8" className="rn-card-surface" stroke="var(--ok, #2e9e6b)" strokeWidth="1.5" />
            <text x="198" y="40" className="rn-txt-bold">{zh ? "批准 · 卡片优雅退场" : "Approve · graceful exit"}</text>
            <text x="198" y="58" className="rn-mono-sm">{zh ? "待你确认  3" : "Awaiting you  3"}</text>
            <rect x="186" y="80" width="148" height="56" rx="8" className="rn-card-tint" />
            <rect x="194" y="88" width="132" height="14" rx="5" fill="var(--accent)" fillOpacity="0.16" />
            <rect x="194" y="88" width="3" height="14" rx="1.5" fill="var(--accent)" />
            <text x="204" y="98" className="rn-mono-sm">{zh ? "侧栏滑动指示条" : "Sliding rail indicator"}</text>
            <text x="198" y="124" className="rn-mono-sm">{zh ? "命令面板分组 · 手机收起操作" : "Grouped palette · phone menu"}</text>
          </g>
        </svg>
      );

    case "share_sheet_live":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="24" y="20" width="196" height="30" rx="8" className="rn-card-surface" />
            <circle cx="36" cy="35" r="4" fill="var(--accent)" />
            <text x="48" y="39" className="rn-txt-bold">{zh ? "开启对外进展链接" : "Public progress link"}</text>
            <rect x="186" y="27" width="26" height="16" rx="8" fill="var(--accent)" />
            <circle cx="204" cy="35" r="6" fill="#ffffff" />
            <rect x="24" y="56" width="196" height="20" rx="6" className="rn-card-tint" />
            <text x="34" y="70" className="rn-mono-sm">{zh ? "orbit.app/?project=…   复制  打开" : "orbit.app/?project=…   Copy  Open"}</text>
            <rect x="24" y="82" width="196" height="54" rx="8" className="rn-card-surface" />
            <text x="34" y="98" className="rn-mono-sm">{zh ? "统计指标与进度条" : "Metrics & progress"}</text>
            <text x="34" y="113" className="rn-mono-sm">{zh ? "待办任务" : "Backlog tasks"}</text>
            <text x="34" y="128" className="rn-mono-sm">{zh ? "访问口令 · 已设置" : "Passcode · set"}</text>
            <rect x="192" y="90" width="20" height="11" rx="5.5" fill="var(--accent)" />
            <rect x="192" y="105" width="20" height="11" rx="5.5" fill="var(--accent)" />
          </g>
          <g className="rn-slide-b">
            <rect x="230" y="20" width="106" height="116" rx="8" className="rn-card-tint" />
            <text x="240" y="34" className="rn-mono-sm">{zh ? "访客看到的样子" : "Visitor preview"}</text>
            <rect x="240" y="42" width="86" height="84" rx="6" className="rn-card-surface" />
            <text x="248" y="58" className="rn-txt-bold">{zh ? "项目进展" : "Project"}</text>
            <rect x="248" y="66" width="70" height="14" rx="3" className="rn-card-tint" />
            <rect x="248" y="86" width="70" height="4" rx="2" className="rn-card-tint" />
            <rect x="248" y="86" width="46" height="4" rx="2" fill="var(--accent)" />
            <rect x="248" y="98" width="52" height="5" rx="2.5" className="rn-card-tint" />
            <rect x="248" y="109" width="40" height="5" rx="2.5" className="rn-card-tint" />
          </g>
        </svg>
      );

    case "premium_light_motion":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <defs>
            <radialGradient id="rnSpot" cx="35%" cy="30%" r="60%">
              <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.28" />
              <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
            </radialGradient>
          </defs>
          <rect x="14" y="10" width="332" height="136" rx="12" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="26" y="24" width="150" height="70" rx="10" className="rn-card-surface" />
            <rect x="26" y="24" width="150" height="70" rx="10" fill="url(#rnSpot)" />
            <text x="38" y="44" className="rn-txt-bold">{zh ? "光影景深 · 悬停轻浮" : "Light, depth & lift"}</text>
            <text x="38" y="60" className="rn-mono-sm">{zh ? "鼠标跟随柔光" : "Pointer-follow glow"}</text>
            <rect x="38" y="70" width="64" height="16" rx="6" fill="var(--accent)" />
            <text x="70" y="81" textAnchor="middle" className="rn-pill-txt">{zh ? "主按钮" : "Primary"}</text>
          </g>
          <rect x="26" y="104" width="150" height="30" rx="8" className="rn-card-tint" />
          <rect x="30" y="108" width="48" height="22" rx="6" className="rn-card-surface" />
          <text x="54" y="123" textAnchor="middle" className="rn-mono-sm">{zh ? "看板" : "Board"}</text>
          <text x="102" y="123" textAnchor="middle" className="rn-mono-sm">{zh ? "列表" : "List"}</text>
          <text x="150" y="123" textAnchor="middle" className="rn-mono-sm">{zh ? "时间线" : "Timeline"}</text>
          <g className="rn-slide-b">
            <rect x="188" y="24" width="146" height="110" rx="10" className="rn-card-surface" />
            <text x="200" y="42" className="rn-label">{zh ? "双色导航图标" : "DUOTONE ICONS"}</text>
            <rect x="200" y="52" width="26" height="26" rx="7" fill="var(--accent)" fillOpacity="0.16" />
            <rect x="205" y="58" width="5" height="14" rx="1.2" fill="var(--accent)" fillOpacity="0.5" stroke="var(--accent)" />
            <rect x="212" y="58" width="5" height="9" rx="1.2" fill="none" stroke="var(--accent)" />
            <rect x="219" y="58" width="5" height="11" rx="1.2" fill="none" stroke="var(--accent)" />
            <circle cx="248" cy="65" r="10" fill="var(--accent)" fillOpacity="0.12" stroke="currentColor" opacity="0.6" />
            <path d="M268 72l14-6-4 12-3-4z" fill="var(--accent)" fillOpacity="0.12" stroke="currentColor" opacity="0.6" />
            <text x="200" y="100" className="rn-mono-sm">{zh ? "弹性弹窗 · 列表逐条入场" : "Spring modals · stagger"}</text>
            <text x="200" y="118" className="rn-mono-sm">{zh ? "遵循「减少动态效果」" : "Respects Reduce Motion"}</text>
          </g>
        </svg>
      );

    case "task_detail_two_column":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="10" className="rn-panel" />
          <rect x="24" y="18" width="312" height="16" rx="4" className="rn-card-tint" />
          <text x="32" y="29" className="rn-mono-sm">{zh ? "Prism V2 / M1 / #128" : "Prism V2 / M1 / #128"}</text>
          <text x="328" y="29" textAnchor="end" className="rn-mono-sm">{zh ? "3/9  ↑ ↓  全屏  链接  ⋯" : "3/9  ↑ ↓  Expand  Link  ⋯"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="40" width="206" height="98" rx="6" className="rn-card-surface" />
            <text x="34" y="57" className="rn-txt-bold">{zh ? "写下本周最重要的一件事" : "Write this week's top priority"}</text>
            <text x="34" y="73" className="rn-mono-sm">{zh ? "描述 · 点击即编辑 · 自动保存" : "Description · click to edit · autosave"}</text>
            <rect x="34" y="82" width="186" height="5" rx="2.5" className="rn-card-tint" />
            <rect x="34" y="82" width="74" height="5" rx="2.5" fill="var(--accent)" />
            <text x="34" y="101" className="rn-mono-sm">{zh ? "子任务 2/5   + 添加 · AI 拆解" : "Subtasks 2/5   + Add · AI"}</text>
            <rect x="34" y="110" width="186" height="20" rx="5" className="rn-card-tint" />
            <text x="42" y="123" className="rn-mono-sm">{zh ? "写评论…            ⌘↵ 发送" : "Write a comment…      ⌘↵ send"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="236" y="40" width="100" height="98" rx="6" className="rn-card-tint" />
            <text x="244" y="56" className="rn-mono-sm">{zh ? "状态  ● 进行中" : "Status  ● Doing"}</text>
            <text x="244" y="71" className="rn-mono-sm">{zh ? "优先级  P0" : "Priority  P0"}</text>
            <text x="244" y="86" className="rn-mono-sm">{zh ? "里程碑  ◆ M1" : "Milestone  ◆ M1"}</text>
            <text x="244" y="101" className="rn-mono-sm">{zh ? "截止  12月18日" : "Due  Dec 18"}</text>
            <rect x="244" y="112" width="84" height="18" rx="5" className="rn-pill-accent" />
            <text x="286" y="125" textAnchor="middle" className="rn-pill-txt">{zh ? "开始专注" : "Focus"}</text>
          </g>
        </svg>
      );

    case "minimal_geist_skin":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="10" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "LINEAR / GEIST 简约精工" : "LINEAR / GEIST MINIMAL"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="140" height="36" rx="6" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "1px 纯平表面 · 无重阴影" : "Flat 1px · Zero Bevel"}</text>
            <text x="34" y="67" className="rn-mono-accent">{zh ? "#fafafa / #101114 清晰层级" : "#fafafa / #101114 Steps"}</text>
          </g>
          <rect x="24" y="82" width="140" height="24" rx="6" className="rn-card-tint" />
          <text x="94" y="98" textAnchor="middle" className="rn-mono-sm">{zh ? "幽灵顶栏 · 静音侧边栏" : "Quiet Topbar & Rail"}</text>
          <rect x="24" y="114" width="140" height="22" rx="6" className="rn-pill-accent" />
          <text x="94" y="129" textAnchor="middle" className="rn-pill-txt">{zh ? "单色几何徽章 · 零暖米色" : "Monochrome · Zero Beige"}</text>

          <rect x="184" y="10" width="162" height="136" rx="10" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "双色调办公美学" : "DUAL OFFICE PALETTES"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="6" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "曜石精工 · 温润纸感" : "Graphite · Warm Stone"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "8px/6px 统一几何圆角" : "Unified 8px / 6px Radii"}</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="6" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "去六色糖果霓虹" : "Zero Neon Candy Badges"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "公司大屏专业演示" : "Office & Exec Ready"}</text>
        </svg>
      );

    case "work_linear_workspace":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="10" className="rn-panel" />
          <text x="26" y="28" className="rn-label">{zh ? "单屏高密度工作区 · 80%+ 视口直达任务" : "SINGLE-SCREEN WORKSPACE · 80%+ VIEWPORT FOR TASKS"}</text>
          <rect x="24" y="36" width="312" height="20" rx="5" className="rn-card-tint" />
          <text x="32" y="49" className="rn-mono-sm">{zh ? "所有项目  [Orbit]  + 新建项目          [分享进展] [周报] [设置]" : "All  [Orbit]  + New Project              [Share] [Report] [Settings]"}</text>
          <rect x="24" y="60" width="312" height="18" rx="5" className="rn-card-surface" />
          <text x="32" y="72" className="rn-mono-accent">{zh ? "进展正常  ◆ M1 公开版 60%  ◆ M2 回归 100%  + 新建里程碑" : "On Track  ◆ M1 Launch 60%  ◆ M2 QA 100%  + Milestone"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="84" width="73" height="54" rx="6" className="rn-card-tint" />
            <rect x="29" y="94" width="63" height="18" rx="4" className="rn-card-surface" />
            <rect x="29" y="116" width="63" height="16" rx="4" className="rn-card-surface" />
            <rect x="103" y="84" width="73" height="54" rx="6" className="rn-card-tint" />
            <rect x="108" y="94" width="63" height="18" rx="4" className="rn-card-surface" />
            <rect x="108" y="116" width="63" height="16" rx="4" className="rn-card-surface" />
            <rect x="182" y="84" width="73" height="54" rx="6" className="rn-card-tint" />
            <rect x="187" y="94" width="63" height="20" rx="4" className="rn-card-surface" />
            <rect x="261" y="84" width="75" height="54" rx="6" className="rn-card-tint" />
            <rect x="266" y="94" width="65" height="20" rx="4" className="rn-card-surface" />
          </g>
        </svg>
      );

    case "project_exec_portal":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="10" className="rn-panel" />
          <text x="26" y="28" className="rn-label">{zh ? "1080PX 高管/客户级对外进展门户 ?project=" : "1080PX EXECUTIVE STATUS PORTAL ?project="}</text>
          <rect x="24" y="36" width="312" height="26" rx="6" className="rn-card-surface" />
          <rect x="24" y="36" width="4" height="26" rx="2" fill="var(--ok, #16a34a)" />
          <text x="36" y="52" className="rn-txt-bold">{zh ? "置顶最新进展播报 · 进展正常" : "Pinned Latest Status Update · On Track"}</text>
          <g className="rn-slide-b">
            <rect x="24" y="68" width="204" height="70" rx="6" className="rn-card-surface" />
            <text x="34" y="84" className="rn-txt-bold">{zh ? "连通式里程碑路线图 + 交付清单" : "Connected Roadmap & Deliverables"}</text>
            <rect x="34" y="94" width="184" height="6" rx="3" className="rn-card-tint" />
            <rect x="34" y="94" width="128" height="6" rx="3" fill="var(--accent)" />
            <text x="34" y="116" className="rn-mono-sm">{zh ? "P0 核心交互重构 · 进行与评审中" : "P0 Core Overhaul · Active & Review"}</text>
            <text x="34" y="130" className="rn-mono-sm">{zh ? "P1 客户门户发布 · 已完成交付" : "P1 Client Portal · Completed"}</text>
          </g>
          <rect x="234" y="68" width="102" height="70" rx="6" className="rn-card-tint" />
          <text x="244" y="85" className="rn-mono-accent">{zh ? "交付总览 68%" : "Overview 68%"}</text>
          <rect x="244" y="93" width="54" height="5" rx="2.5" fill="var(--ok, #16a34a)" />
          <rect x="300" y="93" width="26" height="5" rx="2.5" fill="var(--accent)" />
          <text x="244" y="114" className="rn-mono-sm">{zh ? "上海 · UTC+8" : "Shanghai · UTC+8"}</text>
          <text x="244" y="128" className="rn-mono-sm">{zh ? "支持打印 / 暗色" : "Print & Dark Ready"}</text>
        </svg>
      );

    case "e2e_hygiene_single_version":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "占位符与单点版本号" : "CLEAN UI · SINGLE BADGE"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="140" height="36" rx="8" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "保留 30 天 · 剩余 30 天" : "Keep 30 days · 30d left"}</text>
            <text x="34" y="67" className="rn-mono-accent">{zh ? "静态校验 + 卡片排版修复" : "Static Guard + Card UI"}</text>
          </g>
          <rect x="24" y="82" width="140" height="24" rx="7" className="rn-card-tint" />
          <text x="94" y="98" textAnchor="middle" className="rn-mono-sm">{zh ? ">900px 左侧栏 · <=900px 顶栏" : ">900px Rail · <=900px Top"}</text>
          <rect x="24" y="114" width="140" height="22" rx="7" className="rn-pill-accent" />
          <text x="94" y="129" textAnchor="middle" className="rn-pill-txt">{zh ? "任意视口仅 1 处版本号" : "1 Version Pill Everywhere"}</text>

          <rect x="184" y="10" width="162" height="136" rx="14" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "全平台浏览器 E2E 门禁" : "FULL BROWSER E2E GATE"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "7 舱 + 5 对外门户全测" : "7 Cabins + 5 Guest Portals"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "4 视口 · 0 报错 · 0 溢出" : "4 Viewports · 0 Errors"}</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "里程碑说明 + Esc 关窗" : "Milestone Desc + Esc Fix"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "真实交互端到端通过" : "Real Playwright Verified"}</text>
        </svg>
      );

    case "live_wallclock_sync":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "整分对齐实时走时" : "MINUTE-BOUNDARY TICK"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="140" height="36" rx="8" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "上海 15:06 · 东京 16:06" : "SHA 15:06 · TYO 16:06"}</text>
            <text x="34" y="67" className="rn-mono-accent">{zh ? "整分 :00 自动推进 · 零滞后" : ":00 Boundary · Zero Drift"}</text>
          </g>
          <rect x="24" y="82" width="140" height="24" rx="7" className="rn-card-tint" />
          <text x="94" y="98" textAnchor="middle" className="rn-mono-sm">{zh ? "时间轴红线 .now 实时下移" : "Timeline .now Live Marker"}</text>
          <rect x="24" y="114" width="140" height="22" rx="7" className="rn-pill-accent" />
          <text x="94" y="129" textAnchor="middle" className="rn-pill-txt">{zh ? "顶栏 / 日程 / 协作者全同步" : "Topbar · Schedule · Peers"}</text>

          <rect x="184" y="10" width="162" height="136" rx="14" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "亮屏唤醒 · 跨日自愈" : "WAKEUP & ROLLOVER"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "iOS PWA 切回秒级校准" : "Instant Foreground Sync"}</text>
            <text x="204" y="72" className="rn-mono-accent">visibilitychange · focus</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "跨午夜自动重载今日日程" : "Auto Midnight Rollover"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "离线不卡死 · IANA 实时算" : "Client IANA Live Engine"}</text>
        </svg>
      );

    case "work_linear_portal":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "工作舱 · 三视图与里程碑" : "WORK · 3-VIEW & MILESTONES"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="140" height="32" rx="8" className="rn-card-surface" />
            <text x="34" y="53" className="rn-txt-bold">{zh ? "看板 · 列表 · 时间线" : "Board · List · Timeline"}</text>
            <text x="34" y="64" className="rn-mono-accent">{zh ? "健康度绿灯 · 预估 30m" : "On Track · Est. 30m"}</text>
          </g>
          <rect x="24" y="78" width="140" height="24" rx="7" className="rn-card-tint" />
          <rect x="30" y="87" width="74" height="6" rx="3" fill="var(--ok, #16a34a)" />
          <rect x="106" y="87" width="30" height="6" rx="3" fill="var(--accent)" />
          <rect x="138" y="87" width="20" height="6" rx="3" fill="var(--border2)" />
          <rect x="24" y="110" width="140" height="24" rx="7" className="rn-pill-accent" />
          <text x="94" y="126" textAnchor="middle" className="rn-pill-txt">{zh ? "里程碑进度与项目删除" : "Milestones & Safe Delete"}</text>

          <rect x="184" y="10" width="162" height="136" rx="14" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "对外进展门户 ?project=" : "SHARE PORTAL ?project="}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "免登录只读进展数据" : "Read-Only Live Progress"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "口令保护 · 维度开关" : "Passcode · Privacy Toggles"}</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "Bento 指标 + 更新流" : "Bento KPIs + Updates"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "一键复制 · 随时撤销" : "1-Click Copy · Revocable"}</text>
        </svg>
      );

    case "universal_trash_30d":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "全 7 舱 30 天垃圾站" : "30-DAY UNIVERSAL TRASH"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="140" height="36" rx="8" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "项目 / 任务 / 行程 / 账本" : "Projects / Tasks / Trips"}</text>
            <text x="34" y="66" className="rn-mono-accent">{zh ? "7 / 14 / 30 / 90 天保留" : "7 / 14 / 30 / 90d Retention"}</text>
          </g>
          <rect x="24" y="82" width="140" height="24" rx="7" className="rn-card-tint" />
          <text x="94" y="98" textAnchor="middle" className="rn-mono-sm">{zh ? "快照归档 · 一键原位恢复" : "Snapshot · 1-Click Restore"}</text>
          <rect x="24" y="114" width="140" height="22" rx="7" className="rn-pill-accent" />
          <text x="94" y="129" textAnchor="middle" className="rn-pill-txt">{zh ? "删除即时「撤销」轻提示" : "Instant Undo Toast"}</text>

          <rect x="184" y="10" width="162" height="136" rx="14" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "全平台筛选与选项记忆" : "PLATFORM UI CACHE"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "跨舱切换状态零丢失" : "Zero Reset Across Cabins"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "重置筛选 -> 持久保持" : "Filter Reset -> Persisted"}</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "按账号隔离本地缓存" : "Per-User Local Storage"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "工作 / 日程 / 出行 / 账本" : "Work / Sched / Trips / Book"}</text>
        </svg>
      );

    case "minimal_precision_skin":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="160" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "曜石精工 · PRECISION" : "PRECISION GRAPHITE"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="40" width="140" height="40" rx="8" fill="#0b0c0f" stroke="rgba(255,255,255,0.14)" />
            <text x="34" y="57" fill="#f4f4f6" fontSize="11" fontWeight="600">{zh ? "Linear / Vercel 极简克制" : "Linear / Vercel Monochrome"}</text>
            <text x="34" y="71" fill="#818cf8" fontSize="9.5" fontFamily="monospace">#0b0c0f · #818cf8</text>
          </g>
          <rect x="24" y="88" width="140" height="46" rx="8" fill="#faf8f5" stroke="rgba(28,25,23,0.14)" />
          <text x="34" y="107" fill="#1c1917" fontSize="11" fontWeight="600">{zh ? "温润纸感 · Warm Stone" : "Warm Stone · Attio / Notion"}</text>
          <text x="34" y="122" fill="#9a5233" fontSize="9.5" fontFamily="monospace">#faf8f5 · #9a5233</text>

          <rect x="184" y="10" width="162" height="136" rx="14" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "矢量图标 + 分诊台去噪" : "VECTOR BADGES & TRIAGE"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "Lucide 席位角色徽章" : "Crisp Lucide Role Icons"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "告别灰方块单字母" : "No More Gray Letter Boxes"}</text>
          </g>
          <rect x="194" y="92" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="110" textAnchor="middle" className="rn-txt-bold">{zh ? "移除六席横条更清爽" : "6-Crew Banner Removed"}</text>
          <text x="265" y="125" textAnchor="middle" className="rn-mono-sm">{zh ? "对话舱随时直连伙伴" : "Chat Anytime in Copilot"}</text>
        </svg>
      );

    case "ios_swipe_dismiss_clean":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Clean Swipe-Right Slide-Out (0 Snap-back) */}
          <rect x="14" y="10" width="158" height="136" rx="16" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "右划单调离场 · 零回弹" : "MONOTONIC SWIPE EXIT"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="138" height="36" rx="8" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "105% 离场 -> display: none" : "105% Exit -> display: none"}</text>
            <text x="34" y="67" className="rn-mono-accent">{zh ? "卸载 <dh-companion> 图层" : "Unmount GPU CALayer"}</text>
          </g>
          <rect x="24" y="82" width="138" height="26" rx="7" className="rn-card-tint" />
          <text x="93" y="99" textAnchor="middle" className="rn-mono-sm">{zh ? "contain: paint · 刷新顶栏" : "contain: paint · Flush Top"}</text>
          <rect x="24" y="114" width="138" height="24" rx="7" className="rn-pill-accent" />
          <text x="93" y="130" textAnchor="middle" className="rn-pill-txt">{zh ? "无头像残留 · 0 闪烁" : "Zero Ghost · Zero Flash"}</text>

          {/* Right: WebKit 0..160pt Pixel Diff Audit */}
          <rect x="184" y="10" width="162" height="136" rx="12" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "WEBKIT 零残留审计" : "WEBKIT REMNANT GATE"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "退出前后顶部像素比对" : "Before vs After Swipe"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "0..160pt @3x · 误差 0.0" : "0..160pt @3x · 0.0 Diff"}</text>
          </g>
          <rect x="194" y="94" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="112" textAnchor="middle" className="rn-txt-bold">{zh ? "102pt 净空 + 零色差" : "102pt Clear + 0 Tint"}</text>
          <text x="265" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "iOS 26 独立 PWA 验证" : "iOS 26 PWA Verified"}</text>
        </svg>
      );

    case "ios26_real_device_102pt":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: iPhone Real-Device 102pt Clear Zone + Unified var(--bg) */}
          <rect x="14" y="10" width="156" height="136" rx="18" className="rn-panel" />
          <rect x="20" y="16" width="144" height="54" rx="12" className="rn-card-surface" />
          <rect x="69" y="20" width="46" height="8" rx="4" fill="var(--text)" opacity="0.88" />
          <text x="92" y="40" textAnchor="middle" className="rn-mono-accent">{zh ? "0..102pt 纯净 var(--bg)" : "0..102pt Pure var(--bg)"}</text>
          <text x="92" y="54" textAnchor="middle" className="rn-mono-sm">{zh ? "与 body / theme-color 同色" : "0 Delta vs body & meta"}</text>
          <line x1="20" y1="70" x2="164" y2="70" stroke="var(--accent)" strokeWidth="1" strokeDasharray="3 2" />
          <g className="rn-slide-a">
            <rect x="22" y="76" width="140" height="28" rx="7" className="rn-card-tint" />
            <text x="30" y="90" className="rn-txt-bold">{zh ? "y >= 106pt 锐利清晰" : "y >= 106pt Razor Sharp"}</text>
            <text x="30" y="100" className="rn-mono-sm">{zh ? "顶栏 · 更新日志 · 交流舱" : "Topbar · Modal · Copilot"}</text>
          </g>
          <rect x="22" y="110" width="140" height="26" rx="7" className="rn-pill-accent" />
          <text x="92" y="127" textAnchor="middle" className="rn-pill-txt">{zh ? "零虚化 · 零深色雾感" : "Zero Blur · Zero Vignette"}</text>

          {/* Right: Real-Device Calibrated 102pt CoreImage Gate */}
          <rect x="182" y="10" width="164" height="136" rx="12" className="rn-panel" />
          <text x="194" y="30" className="rn-label">{zh ? "真机 102pt 像素门禁" : "102PT TELEMETRY GATE"}</text>
          <g className="rn-slide-b">
            <rect x="192" y="40" width="144" height="44" rx="8" className="rn-card-surface" />
            <text x="202" y="57" className="rn-txt-bold">{zh ? "极简深色更新日志校验" : "Minimal Dark Modal Audit"}</text>
            <text x="202" y="72" className="rn-mono-accent">{zh ? "0..306px @3x · 9 场景" : "0..306px @3x · 9 States"}</text>
          </g>
          <rect x="192" y="92" width="144" height="44" rx="8" className="rn-card-tint" />
          <text x="264" y="111" textAnchor="middle" className="rn-txt-bold">{zh ? "mean < 1.0 · max < 5.0" : "mean < 1.0 · max < 5.0"}</text>
          <text x="264" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "CSS 加载顺序修正" : "CSS Import Order Fixed"}</text>
        </svg>
      );

    case "ledger_collab_multicurrency":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Multi-Currency Collaborative Ledger Cabin */}
          <rect x="14" y="10" width="166" height="136" rx="14" className="rn-panel" />
          <text x="26" y="30" className="rn-label">{zh ? "独立账本舱 · 15 币种" : "LEDGER CABIN · 15 FX"}</text>
          <g className="rn-slide-a">
            <rect x="24" y="38" width="146" height="36" rx="8" className="rn-card-surface" />
            <text x="34" y="54" className="rn-txt-bold">{zh ? "日常 + 行程双向同步" : "Daily + Trip 2-Way Sync"}</text>
            <text x="34" y="67" className="rn-mono-accent">CNY · JPY · USD · EUR · GBP</text>
          </g>
          <rect x="24" y="82" width="70" height="24" rx="6" className="rn-card-tint" />
          <text x="59" y="97" textAnchor="middle" className="rn-txt-sm">{zh ? "语音记一笔" : "Voice Log"}</text>
          <rect x="100" y="82" width="70" height="24" rx="6" className="rn-card-tint" />
          <text x="135" y="97" textAnchor="middle" className="rn-txt-sm">{zh ? "拍小票记账" : "Snap Receipt"}</text>
          <rect x="24" y="112" width="146" height="24" rx="6" className="rn-pill-accent" />
          <text x="97" y="127" textAnchor="middle" className="rn-pill-txt">{zh ? "AA / 份数 / 金额 / 代付" : "Equal / Shares / Exact"}</text>

          {/* Right: Hybrid Members & Settle Up */}
          <rect x="192" y="10" width="154" height="136" rx="14" className="rn-panel" />
          <text x="204" y="30" className="rn-label">{zh ? "混合协作与一键结清" : "HYBRID COLLAB & SETTLE"}</text>
          <g className="rn-slide-b">
            <rect x="202" y="40" width="134" height="44" rx="8" className="rn-card-surface" />
            <text x="212" y="57" className="rn-txt-bold">{zh ? "免注册同行人 + 共享链接" : "Virtual + ?ledger= Link"}</text>
            <text x="212" y="72" className="rn-mono-sm">{zh ? "可选口令 · 访客可记账" : "Passcode · Guest write"}</text>
          </g>
          <rect x="202" y="94" width="134" height="42" rx="8" className="rn-card-tint" />
          <text x="269" y="112" textAnchor="middle" className="rn-txt-bold">{zh ? "最小转账路径" : "Min-Transfer Settle"}</text>
          <text x="269" y="126" textAnchor="middle" className="rn-mono-accent">Alex -&gt; Avery · CNY 240</text>
        </svg>
      );

    case "voice_camera_composer":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Screenshot 3 style Chat Image & Voice/Camera Composer */}
          <rect x="14" y="10" width="164" height="136" rx="14" className="rn-panel" />
          <g className="rn-slide-a">
            <rect x="122" y="18" width="44" height="36" rx="8" className="rn-card-tint" />
            <text x="144" y="40" textAnchor="middle" className="rn-mono-sm">74x74</text>
            <rect x="52" y="58" width="114" height="24" rx="10" className="rn-pill-accent" />
            <text x="109" y="73" textAnchor="middle" className="rn-pill-txt">{zh ? "图片在气泡上方" : "Thumb above bubble"}</text>
          </g>
          <rect x="22" y="90" width="148" height="48" rx="10" className="rn-card-surface" />
          <rect x="28" y="96" width="24" height="20" rx="5" className="rn-card-tint" />
          <circle cx="52" cy="96" r="5" fill="var(--text)" opacity="0.85" />
          <text x="28" y="130" className="rn-mono-sm">{zh ? "相册 · 相机 · 联网" : "Photo · Cam · Web"}</text>
          <circle cx="142" cy="126" r="7" className="rn-card-tint" />
          <circle cx="160" cy="126" r="8" className="rn-pill-accent" />
          <text x="160" y="129" textAnchor="middle" className="rn-pill-txt">^</text>

          {/* Right: Symmetric 6-Col Grid & Unread-Only Badge */}
          <rect x="190" y="10" width="156" height="136" rx="14" className="rn-panel" />
          <text x="202" y="30" className="rn-label">{zh ? "6 列等宽 · 徽标去重" : "6-COL GRID · CLEAN BADGE"}</text>
          <g className="rn-slide-b">
            <rect x="200" y="38" width="42" height="18" rx="5" className="rn-card-surface" />
            <rect x="247" y="38" width="42" height="18" rx="5" className="rn-card-surface" />
            <rect x="294" y="38" width="42" height="18" rx="5" className="rn-card-surface" />
            <rect x="200" y="61" width="65" height="18" rx="5" className="rn-card-tint" />
            <rect x="271" y="61" width="65" height="18" rx="5" className="rn-card-tint" />
          </g>
          <rect x="200" y="88" width="136" height="48" rx="8" className="rn-card-surface" />
          <text x="210" y="106" className="rn-txt-bold">{zh ? "gpt-4o-transcribe" : "gpt-4o-transcribe"}</text>
          <text x="210" y="122" className="rn-mono-accent">{zh ? "语音转写 + 零重复红点" : "Voice STT + Unread-Only"}</text>
        </svg>
      );

    case "ios26_simulator_zero_blur":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: iPhone 16 Pro Continuous Solid Top Chrome (0..78pt Clear) */}
          <rect x="14" y="10" width="154" height="136" rx="18" className="rn-panel" />
          <rect x="20" y="16" width="142" height="48" rx="12" className="rn-card-surface" />
          <rect x="68" y="20" width="46" height="8" rx="4" fill="var(--text)" opacity="0.88" />
          <text x="91" y="40" textAnchor="middle" className="rn-mono-sm">{zh ? "0..78pt 纯净实色净空" : "0..78pt Solid Safe Zone"}</text>
          <text x="30" y="57" className="rn-txt-bold">{zh ? "更新日志 · 全屏零虚化" : "Full-Screen · 0 Blur"}</text>
          <line x1="20" y1="64" x2="162" y2="64" stroke="var(--border2)" strokeWidth="1" />
          <g className="rn-slide-a">
            <rect x="22" y="72" width="138" height="30" rx="7" className="rn-card-tint" />
            <text x="30" y="85" className="rn-txt-sm">{zh ? "顶栏 / 交流舱 / 弹窗" : "Topbar / Copilot / Modal"}</text>
            <text x="30" y="97" className="rn-mono-accent">{zh ? "无边框侵入 · 零色差" : "Zero halo · Seamless"}</text>
          </g>
          <rect x="22" y="108" width="138" height="28" rx="7" className="rn-pill-accent" />
          <text x="91" y="125" textAnchor="middle" className="rn-pill-txt">{zh ? "PageColorSampler 通过" : "PageColorSampler OK"}</text>

          {/* Right: WebKit 27.2 + CoreImage iOS 26 Compositor Audit */}
          <rect x="184" y="10" width="162" height="136" rx="12" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "IOS 26 模拟器像素审计" : "IOS 26 SIMULATOR AUDIT"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "WebKit 27.2 + CoreImage" : "WebKit 27.2 + CoreImage"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "402x874 @3x · 6 大场景" : "402x874 @3x · 6 States"}</text>
          </g>
          <rect x="194" y="94" width="142" height="42" rx="8" className="rn-card-tint" />
          <text x="265" y="112" textAnchor="middle" className="rn-txt-bold">{zh ? "顶部虚化误差 < 1.0" : "Top Blur Delta < 1.0"}</text>
          <text x="265" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "与纯色原生顶栏一致" : "Native-grade clarity"}</text>
        </svg>
      );

    case "webkit_solid_topbar":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: iPhone Dynamic Island + Solid Status Cap + Unified Topbar */}
          <rect x="14" y="10" width="154" height="136" rx="18" className="rn-panel" />
          <rect x="20" y="16" width="142" height="40" rx="12" className="rn-card-surface" />
          <rect x="68" y="20" width="46" height="8" rx="4" fill="var(--text)" opacity="0.88" />
          <text x="30" y="48" className="rn-txt-bold">{zh ? "分诊台" : "Triage"}</text>
          <rect x="74" y="38" width="32" height="13" rx="6" className="rn-pill-accent" />
          <text x="90" y="47" textAnchor="middle" className="rn-mono-sm">v0.8.2</text>
          <circle cx="132" cy="44" r="5" className="rn-card-tint" />
          <circle cx="148" cy="44" r="5" className="rn-card-tint" />
          <line x1="20" y1="56" x2="162" y2="56" stroke="var(--border2)" strokeWidth="1" />
          <g className="rn-slide-a">
            <rect x="22" y="64" width="138" height="32" rx="7" className="rn-card-tint" />
            <text x="30" y="78" className="rn-txt-sm">{zh ? "全宽吸顶 · 实色顶帽" : "Full-Width Fixed Cap"}</text>
            <text x="30" y="90" className="rn-mono-sm">{zh ? "width: 100% · 零塌缩" : "width: 100% · 0 blur"}</text>
          </g>
          <rect x="22" y="104" width="138" height="32" rx="7" className="rn-card-surface" />
          <text x="30" y="118" className="rn-txt-sm">{zh ? "统一 --surface-raised" : "Unified Header Chrome"}</text>
          <text x="30" y="130" className="rn-mono-accent">{zh ? "顶栏与交流舱零色差" : "Seamless across Copilot"}</text>

          {/* Right: Real Apple WebKit Engine Verification */}
          <rect x="184" y="10" width="162" height="136" rx="12" className="rn-panel" />
          <text x="196" y="30" className="rn-label">{zh ? "真实 WEBKIT 门禁校验" : "REAL WEBKIT GATE"}</text>
          <g className="rn-slide-b">
            <rect x="194" y="40" width="142" height="44" rx="8" className="rn-card-surface" />
            <text x="204" y="57" className="rn-txt-bold">{zh ? "Playwright WebKit" : "Playwright WebKit"}</text>
            <text x="204" y="72" className="rn-mono-accent">{zh ? "393x852 · 灵动岛实测" : "393x852 · Safe-Area"}</text>
          </g>
          <rect x="194" y="94" width="142" height="42" rx="8" className="rn-pill-accent" />
          <text x="265" y="112" textAnchor="middle" className="rn-pill-txt">{zh ? "iOS 26 采样规范通过" : "iOS 26 Cap Verified"}</text>
          <text x="265" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "top:0 · alpha=1.0 · 100vh" : "top:0 · alpha=1.0 · 100vh"}</text>
        </svg>
      );

    case "ios_appshell_polish":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Crisp App-Shell Header & Instant Send / Photo */}
          <rect x="12" y="10" width="160" height="136" rx="16" className="rn-panel" />
          <rect x="68" y="16" width="48" height="8" rx="4" fill="var(--text)" opacity="0.86" />
          <rect x="20" y="30" width="144" height="22" rx="6" className="rn-card-surface" />
          <text x="28" y="44" className="rn-mono-accent">{zh ? "返回" : "Back"}</text>
          <text x="92" y="44" textAnchor="middle" className="rn-txt-bold">{zh ? "锐利顶栏 · 零虚化" : "Crisp Header · 0 Blur"}</text>
          <g className="rn-slide-a">
            <rect x="20" y="58" width="144" height="36" rx="6" className="rn-card-tint" />
            <text x="28" y="73" className="rn-txt-sm">{zh ? "固定 App-Shell 视口" : "Locked App-Shell"}</text>
            <text x="28" y="86" className="rn-mono-sm">{zh ? "实色防闪烁 · 无蒙板丢失" : "Solid chrome · 0 flash"}</text>
          </g>
          <rect x="20" y="102" width="144" height="34" rx="8" className="rn-card-surface" />
          <rect x="26" y="109" width="24" height="20" rx="5" className="rn-card-tint" />
          <text x="38" y="122" textAnchor="middle" className="rn-mono-sm">IMG</text>
          <rect x="56" y="109" width="44" height="20" rx="10" className="rn-card-tint" />
          <text x="78" y="122" textAnchor="middle" className="rn-mono-sm">{zh ? "联网" : "Web"}</text>
          <rect x="108" y="109" width="50" height="20" rx="10" className="rn-accent-fill" />
          <text x="133" y="122" textAnchor="middle" className="rn-pin-code">{zh ? "即刻发" : "Send"}</text>

          {/* Right: Clean Single-Layer Swipe & Sync Guard */}
          <rect x="186" y="10" width="162" height="136" rx="12" className="rn-panel" />
          <text x="198" y="30" className="rn-label">{zh ? "单层右滑 · 状态防闪回" : "CLEAN SWIPE · SYNC LOCK"}</text>
          <g className="rn-slide-b">
            <rect x="196" y="40" width="142" height="42" rx="8" className="rn-card-surface" />
            <path d="M 206 61 L 236 61" className="rn-flow-line" />
            <polygon points="236,57 244,61 236,65" className="rn-accent-fill" />
            <text x="252" y="57" className="rn-txt-bold">{zh ? "单层顺滑退出" : "1-Layer Dismiss"}</text>
            <text x="252" y="72" className="rn-mono-sm">{zh ? "不再触发三层叠屏" : "No history collision"}</text>
          </g>
          <rect x="196" y="92" width="142" height="42" rx="8" className="rn-pill-accent" />
          <text x="267" y="110" textAnchor="middle" className="rn-pill-txt">{zh ? "皮肤切换序锁保护" : "Skin Sync Epoch Guard"}</text>
          <text x="267" y="124" textAnchor="middle" className="rn-mono-sm">{zh ? "稳态不闪回" : "Zero stale overwrite"}</text>
        </svg>
      );

    case "minimal_skin_ios_dock":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Minimal Office Desktop */}
          <rect x="12" y="12" width="182" height="132" rx="10" className="rn-panel" />
          <text x="24" y="30" className="rn-label">{zh ? "简约办公 · 多端同步" : "MINIMAL OFFICE · SYNC"}</text>
          <rect x="22" y="38" width="162" height="20" rx="5" className="rn-card-surface" />
          <rect x="28" y="43" width="10" height="10" rx="3" className="rn-accent-fill" />
          <text x="44" y="52" className="rn-txt-bold">{zh ? "无卡通 · 中性灰蓝" : "Clean Slate · 0 Mascots"}</text>
          <g className="rn-slide-a">
            <rect x="22" y="65" width="78" height="36" rx="6" className="rn-card-surface" />
            <rect x="29" y="73" width="18" height="18" rx="5" className="rn-card-tint" />
            <text x="38" y="85" textAnchor="middle" className="rn-mono-accent">N</text>
            <text x="53" y="81" className="rn-txt-bold">Navi</text>
            <text x="53" y="93" className="rn-mono-sm">{zh ? "总管" : "Lead"}</text>
            <rect x="106" y="65" width="78" height="36" rx="6" className="rn-card-surface" />
            <rect x="113" y="73" width="18" height="18" rx="5" className="rn-card-tint" />
            <text x="122" y="85" textAnchor="middle" className="rn-mono-accent">F</text>
            <text x="137" y="81" className="rn-txt-bold">Forge</text>
            <text x="137" y="93" className="rn-mono-sm">{zh ? "研发" : "Dev"}</text>
          </g>
          <rect x="22" y="109" width="162" height="24" rx="6" className="rn-pill-accent" />
          <text x="103" y="124" textAnchor="middle" className="rn-pill-txt">{zh ? "云端多端保存 · 支持本机固定" : "Cloud Sync + Workstation Pin"}</text>

          {/* Right: Redesigned Mobile Copilot (Zero Top Blur, Zero Bottom Void) */}
          <rect x="206" y="12" width="142" height="132" rx="16" className="rn-panel" />
          <rect x="256" y="18" width="42" height="8" rx="4" fill="var(--text)" opacity="0.86" />
          <rect x="214" y="34" width="126" height="20" rx="5" className="rn-card-surface" />
          <text x="221" y="47" className="rn-mono-accent">{zh ? "返回" : "Back"}</text>
          <text x="277" y="47" textAnchor="middle" className="rn-txt-bold">Navi · sol</text>
          <path d="M 328 41 L 334 47 M 334 41 L 328 47" stroke="var(--text)" strokeWidth="1.4" strokeLinecap="round" />
          <rect x="214" y="58" width="126" height="16" rx="4" className="rn-card-tint" />
          <text x="277" y="69" textAnchor="middle" className="rn-mono-sm">{zh ? "全宽三栏模式 · 零虚化" : "Full-Width Modes · Crisp"}</text>
          <g className="rn-slide-b">
            <rect x="214" y="80" width="96" height="18" rx="5" className="rn-card-surface" />
            <rect x="248" y="102" width="92" height="16" rx="5" className="rn-accent-fill" />
          </g>
          <rect x="214" y="122" width="126" height="16" rx="5" className="rn-card-surface" />
          <text x="277" y="133" textAnchor="middle" className="rn-mono-accent">{zh ? "贴底输入 · 零空白" : "Bottom-Flush · 0 Gap"}</text>
        </svg>
      );

    case "web_search_ios_kbd":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: Copilot Live Web Search card */}
          <rect x="12" y="12" width="166" height="132" rx="12" className="rn-panel" />
          <text x="24" y="30" className="rn-label">{zh ? "实时联网检索 · 附来源" : "LIVE WEB SEARCH"}</text>
          <rect x="22" y="38" width="146" height="22" rx="7" className="rn-pill-accent" />
          <circle cx="34" cy="49" r="4" className="rn-accent-fill" />
          <text x="44" y="53" className="rn-pill-txt">{zh ? "联网已开启 · 实时查证" : "Web ON · Live grounding"}</text>
          <g className="rn-slide-a">
            <rect x="22" y="68" width="146" height="32" rx="7" className="rn-card-surface" />
            <text x="30" y="81" className="rn-txt-bold">{zh ? "新千岁降雪预报 & MM578" : "CTS Snow & MM578 Status"}</text>
            <text x="30" y="94" className="rn-mono-accent">{zh ? "引用来源：jma.go.jp · flypeach" : "Sources: jma.go.jp · flypeach"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="22" y="108" width="68" height="22" rx="11" className="rn-card-tint" />
            <text x="56" y="122" textAnchor="middle" className="rn-mono-sm">jma.go.jp</text>
            <rect x="96" y="108" width="72" height="22" rx="11" className="rn-card-tint" />
            <text x="132" y="122" textAnchor="middle" className="rn-mono-sm">flypeach.com</text>
          </g>

          {/* Right: iOS PWA Safe Header + Keyboard Lock + Swipe-Right Back */}
          <rect x="190" y="12" width="158" height="132" rx="16" className="rn-panel" />
          <rect x="246" y="18" width="46" height="9" rx="4.5" fill="var(--text)" opacity="0.86" />
          <rect x="200" y="33" width="138" height="22" rx="6" className="rn-card-surface" />
          <rect x="205" y="37" width="38" height="14" rx="7" className="rn-pill-accent" />
          <text x="224" y="47" textAnchor="middle" className="rn-pill-txt">{zh ? "返回" : "Back"}</text>
          <text x="269" y="47" textAnchor="middle" className="rn-txt-bold">Roam</text>
          <circle cx="326" cy="44" r="7" className="rn-card-tint" />
          <path d="M 323 41 L 329 47 M 329 41 L 323 47" stroke="var(--text)" strokeWidth="1.4" strokeLinecap="round" />

          <g className="rn-slide-a">
            <rect x="200" y="62" width="138" height="22" rx="6" className="rn-card-tint" />
            <path d="M 210 73 L 236 73" className="rn-flow-line" />
            <polygon points="236,70 242,73 236,76" className="rn-accent-fill" />
            <text x="250" y="76" className="rn-mono-accent">{zh ? "右滑返回上一级" : "Swipe-right back"}</text>
          </g>

          <rect x="200" y="90" width="138" height="20" rx="6" className="rn-card-surface" />
          <text x="208" y="103" className="rn-mono-sm">{zh ? "输入框贴合键盘 · 零穿帮" : "Pinned to keyboard · 0 bleed"}</text>
          <rect x="200" y="114" width="138" height="22" rx="5" className="rn-card-tint" />
          <text x="269" y="128" textAnchor="middle" className="rn-mono-sm">Q W E R T Y · iOS KBD</text>
        </svg>
      );

    case "mobile_fold_island":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          {/* Left: iPhone Dynamic Island standalone screen */}
          <rect x="12" y="10" width="124" height="136" rx="18" className="rn-panel" />
          <rect x="52" y="16" width="44" height="10" rx="5" fill="var(--text)" opacity="0.88" />
          <rect x="20" y="32" width="108" height="16" rx="5" className="rn-card-tint" />
          <text x="27" y="43" className="rn-txt-bold">{zh ? "日程 · 7 列月历" : "7-Col Month"}</text>
          <g className="rn-slide-a">
            {[0, 1, 2, 3, 4, 5, 6].map((c) => (
              <rect key={c} x={20 + c * 15.4} y="54" width="13" height="14" rx="3" className={c === 3 ? "rn-accent-fill" : "rn-card-surface"} />
            ))}
            {[0, 1, 2, 3, 4, 5, 6].map((c) => (
              <rect key={`r2-${c}`} x={20 + c * 15.4} y="72" width="13" height="14" rx="3" className={c === 5 ? "rn-trip-block" : "rn-card-surface"} />
            ))}
          </g>
          <rect x="20" y="92" width="108" height="28" rx="6" className="rn-card-surface" />
          <text x="27" y="104" className="rn-mono-accent">{zh ? "当日议程" : "Day Agenda"}</text>
          <text x="27" y="115" className="rn-mono-sm">09:30 · Deep Focus</text>
          <rect x="52" y="136" width="44" height="4" rx="2" fill="var(--border2)" />

          {/* Right: Dual-Fold unfolded inner split screen */}
          <rect x="148" y="10" width="200" height="136" rx="14" className="rn-panel" />
          <line x1="248" y1="12" x2="248" y2="144" stroke="var(--border2)" strokeWidth="1" strokeDasharray="3 3" />
          <text x="158" y="28" className="rn-label">{zh ? "双折叠 · 展开内屏" : "DUAL-FOLD INNER"}</text>
          <rect x="156" y="36" width="40" height="42" rx="6" className="rn-card-surface" />
          <rect x="200" y="36" width="40" height="42" rx="6" className="rn-card-surface" />
          <rect x="156" y="84" width="84" height="48" rx="6" className="rn-card-tint" />
          <text x="164" y="102" className="rn-txt-sm">{zh ? "双列看板" : "2-Col Grid"}</text>
          <text x="164" y="118" className="rn-mono-sm">{zh ? "三列伙伴" : "3-Col Crew"}</text>
          <g className="rn-slide-b">
            <rect x="256" y="20" width="84" height="114" rx="8" className="rn-card-surface" />
            <rect x="263" y="28" width="70" height="16" rx="4" className="rn-pill-accent" />
            <text x="298" y="39" textAnchor="middle" className="rn-pill-txt">{zh ? "右侧分屏交流舱" : "Split Copilot"}</text>
            <rect x="263" y="50" width="54" height="18" rx="5" className="rn-card-tint" />
            <rect x="279" y="74" width="54" height="18" rx="5" className="rn-accent-fill" />
            <rect x="263" y="112" width="70" height="14" rx="5" className="rn-card-tint" />
          </g>
        </svg>
      );

    case "pwa_push_ingest":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="156" height="128" rx="14" className="rn-panel" />
          <rect x="68" y="22" width="44" height="6" rx="3" fill="var(--border2)" />
          <g className="rn-slide-a">
            <rect x="22" y="38" width="136" height="44" rx="9" className="rn-card-surface" />
            <circle cx="38" cy="60" r="10" className="rn-accent-fill" />
            <circle cx="45" cy="51" r="5" fill="var(--danger)" />
            <text x="45" y="54" textAnchor="middle" fill="#fff" fontSize="7" fontWeight="700">2</text>
            <text x="56" y="56" className="rn-txt-bold">{zh ? "Orbit 锁屏推送" : "Orbit Lock Push"}</text>
            <text x="56" y="70" className="rn-mono-sm">{zh ? "Roam 已导入 CA725" : "Roam imported CA725"}</text>
          </g>
          <rect x="22" y="92" width="64" height="36" rx="8" className="rn-pill-accent" />
          <text x="54" y="114" textAnchor="middle" className="rn-pill-txt">iOS PWA</text>
          <rect x="94" y="92" width="64" height="36" rx="8" className="rn-card-tint" />
          <text x="126" y="114" textAnchor="middle" className="rn-mono-sm">Android</text>

          <rect x="180" y="14" width="168" height="128" rx="10" className="rn-panel" />
          <text x="192" y="34" className="rn-label">{zh ? "跨应用快捷导入" : "QUICK SHARE INGEST"}</text>
          <g className="rn-slide-b">
            <rect x="190" y="44" width="148" height="28" rx="7" className="rn-card-surface" />
            <text x="200" y="62" className="rn-txt-sm">{zh ? "安卓：系统「分享 → Orbit」" : "Android: OS Share Sheet"}</text>
          </g>
          <rect x="190" y="78" width="148" height="28" rx="7" className="rn-card-surface" />
          <text x="200" y="96" className="rn-txt-sm">{zh ? "iOS：快捷指令 + 拍照剪贴板" : "iOS: Shortcut + Clipboard"}</text>
          <rect x="190" y="112" width="148" height="20" rx="6" className="rn-pill-accent" />
          <text x="264" y="126" textAnchor="middle" className="rn-pill-txt">{zh ? "自动分流：行程 / 账本 / 金库" : "Auto: Trip / Ledger / Vault"}</text>
        </svg>
      );

    case "clean_companion_triage":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="162" height="128" rx="10" className="rn-panel" />
          <text x="24" y="34" className="rn-label">{zh ? "六席伙伴 · 灵动国漫" : "COMPANIONS · CEL"}</text>
          <rect x="22" y="44" width="142" height="36" rx="8" className="rn-card-surface" />
          <circle cx="42" cy="62" r="11" className="rn-accent-fill" />
          <text x="60" y="60" className="rn-txt-bold">Navi</text>
          <text x="60" y="73" className="rn-mono-sm">{zh ? "德文卷毛猫" : "Devon Rex"}</text>
          <g className="rn-slide-a">
            {[0, 1, 2, 3, 4].map((c) => (
              <circle key={c} cx={34 + c * 28} cy="108" r="10" className={c === 1 ? "rn-accent-fill" : "rn-card-surface"} />
            ))}
          </g>
          <rect x="186" y="14" width="162" height="128" rx="10" className="rn-panel" />
          <text x="198" y="34" className="rn-label">{zh ? "分诊台 · 清爽文案" : "TRIAGE · REFINED"}</text>
          <rect x="196" y="44" width="142" height="42" rx="8" className="rn-card-surface" />
          <text x="206" y="60" className="rn-mono-sm">{zh ? "待确认" : "Pending"}</text>
          <text x="206" y="78" className="rn-txt-bold">2</text>
          <g className="rn-slide-b">
            <rect x="196" y="96" width="142" height="34" rx="8" className="rn-pill-accent" />
            <text x="267" y="117" textAnchor="middle" className="rn-pill-txt">{zh ? "2 项待你确认" : "2 awaiting confirmation"}</text>
          </g>
        </svg>
      );

    case "hybrid_arrow_map":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="8" y="10" width="344" height="106" rx="10" className="map-ocean" />
          <path d="M 16 116 L 16 28 L 88 28 L 96 58 L 86 82 L 74 116 Z" className="map-land" />
          <path d="M 162 84 L 186 78 L 222 68 L 246 72 L 254 58 L 244 46 L 230 56 L 204 70 L 172 74 Z" className="map-land" />
          <path d="M 244 42 L 266 36 L 284 26 L 296 34 L 278 46 L 252 48 Z" className="map-land" />
          <path d="M 74 88 Q 130 54 186 72" className="rn-arc-path" />
          <polygon points="189,73 179,68 181,73 178,77" className="rn-accent-fill" />
          <path d="M 202 68 Q 236 46 260 40" className="rn-arc-path rn-arc-delay-1" />
          <polygon points="262,39 252,37 255,41 254,46" className="rn-accent-fill" />
          <path d="M 242 74 Q 152 108 78 92" className="rn-arc-path rn-arc-delay-2" />
          <polygon points="75,91 85,89 82,93 84,97" className="rn-accent-fill" />
          <rect x="108" y="54" width="54" height="16" rx="6" className="rn-card-surface" />
          <circle cx="116" cy="62" r="6" className="rn-accent-fill" />
          <text x="116" y="65" textAnchor="middle" className="rn-pin-code">1</text>
          <text x="126" y="65" className="rn-mono-sm">CA725</text>
          <rect x="206" y="32" width="54" height="16" rx="6" className="rn-card-surface" />
          <circle cx="214" cy="40" r="6" className="rn-accent-fill" />
          <text x="214" y="43" textAnchor="middle" className="rn-pin-code">2</text>
          <text x="224" y="43" className="rn-mono-sm">MM111</text>
          <circle cx="68" cy="90" r="8" className="rn-accent-fill" />
          <text x="68" y="93" textAnchor="middle" className="rn-pin-code">HGH</text>
          <circle cx="196" cy="74" r="8" className="rn-accent-fill" />
          <text x="196" y="77" textAnchor="middle" className="rn-pin-code">KIX</text>
          <circle cx="268" cy="38" r="8.5" className="rn-accent-fill" />
          <text x="268" y="41" textAnchor="middle" className="rn-pin-code">CTS</text>
          <rect x="8" y="122" width="106" height="24" rx="6" className="rn-pill-accent" />
          <text x="61" y="137" textAnchor="middle" className="rn-pill-txt">{zh ? "实景 / 高德 / 矢量" : "Live / AMap / Vector"}</text>
          <rect x="122" y="122" width="112" height="24" rx="6" className="rn-card-surface" />
          <text x="178" y="137" textAnchor="middle" className="rn-mono-sm">{zh ? "240+ 机场 + 地理编码" : "240+ Hubs + Geocode"}</text>
          <rect x="242" y="122" width="110" height="24" rx="6" className="rn-card-tint" />
          <text x="297" y="137" textAnchor="middle" className="rn-mono-sm">Google / {zh ? "高德导航" : "AMap"}</text>
        </svg>
      );

    case "forge_rendered_report":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="12" width="332" height="132" rx="10" className="rn-panel" />
          <text x="28" y="32" className="rn-txt-bold">{zh ? "本周工作回顾（过去 7 天）" : "Weekly Work Review (Last 7d)"}</text>
          <line x1="28" y1="39" x2="332" y2="39" stroke="var(--border2)" strokeWidth="1" />
          <g className="rn-slide-a">
            <circle cx="34" cy="56" r="3" className="rn-accent-fill" />
            <text x="44" y="60" className="rn-txt-sm">{zh ? "已完成 3 项 · 进行中 2 项 · 累计专注 165 分钟" : "3 shipped · 2 active · 165m deep focus logged"}</text>
          </g>
          <g className="rn-slide-b">
            <circle cx="34" cy="78" r="3" className="rn-accent-fill" />
            <text x="44" y="82" className="rn-txt-sm">{zh ? "下周优先：推进核心交付并完成架构评审" : "Next focus: ship core milestone & architecture review"}</text>
          </g>
          <rect x="28" y="106" width="84" height="24" rx="7" className="rn-pill-accent" />
          <text x="70" y="121" textAnchor="middle" className="rn-pill-txt">{zh ? "存入复盘" : "Save Journal"}</text>
          <rect x="120" y="106" width="84" height="24" rx="7" className="rn-card-surface" />
          <text x="162" y="121" textAnchor="middle" className="rn-mono-sm">{zh ? "复制文本" : "Copy text"}</text>
          <rect x="212" y="106" width="116" height="24" rx="7" className="rn-card-tint" />
          <text x="270" y="121" textAnchor="middle" className="rn-mono-sm">{zh ? "复制 Markdown" : "Copy Markdown"}</text>
        </svg>
      );

    case "geo_corridor_map":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="8" y="10" width="344" height="106" rx="10" className="map-ocean" />
          <path d="M 16 116 L 16 28 L 88 28 L 96 58 L 86 82 L 74 116 Z" className="map-land" />
          <path d="M 162 84 L 186 78 L 222 68 L 246 72 L 254 58 L 244 46 L 230 56 L 204 70 L 172 74 Z" className="map-land" />
          <path d="M 244 42 L 266 36 L 284 26 L 296 34 L 278 46 L 252 48 Z" className="map-land" />
          <path d="M 68 90 Q 124 64 196 74" className="rn-arc-path" />
          <path d="M 196 74 Q 236 56 268 38" className="rn-arc-path rn-arc-delay-1" />
          <path d="M 268 38 Q 272 58 242 68" className="rn-arc-path rn-arc-delay-2" />
          <path d="M 242 68 Q 152 106 68 90" className="rn-arc-path rn-arc-delay-3" />
          <circle cx="68" cy="90" r="8" className="rn-accent-fill" />
          <text x="68" y="93" textAnchor="middle" className="rn-pin-code">HGH</text>
          <circle cx="196" cy="74" r="8" className="rn-accent-fill" />
          <text x="196" y="77" textAnchor="middle" className="rn-pin-code">KIX</text>
          <circle cx="268" cy="38" r="8.5" className="rn-accent-fill" />
          <text x="268" y="41" textAnchor="middle" className="rn-pin-code">CTS</text>
          <circle cx="242" cy="68" r="8" className="rn-accent-fill" />
          <text x="242" y="71" textAnchor="middle" className="rn-pin-code">NRT</text>
          <rect x="8" y="122" width="168" height="24" rx="6" className="rn-card-surface" />
          <text x="16" y="137" className="rn-mono-accent">D1 · CA725</text>
          <text x="78" y="137" className="rn-txt-sm">{zh ? "杭州 → 大阪 · 1466km" : "HGH → KIX · 1466km"}</text>
          <rect x="184" y="122" width="168" height="24" rx="6" className="rn-card-surface" />
          <text x="192" y="137" className="rn-mono-accent">D1 · MM111</text>
          <text x="256" y="137" className="rn-txt-sm">{zh ? "大阪 → 札幌 · 1083km" : "KIX → CTS · 1083km"}</text>
        </svg>
      );

    case "schedule_month_zh":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="10" y="10" width="340" height="28" rx="8" className="rn-panel" />
          <text x="22" y="28" className="rn-txt-bold">{zh ? "上海 UTC+8 · 00:10" : "Shanghai UTC+8 · 00:10"}</text>
          <text x="152" y="28" className="rn-mono-sm">{zh ? "伦敦 UTC+0 · 16:10" : "London UTC+0 · 16:10"}</text>
          <rect x="280" y="15" width="62" height="18" rx="6" className="rn-accent-fill" />
          <text x="311" y="27" textAnchor="middle" className="rn-pin-code">{zh ? "月视图" : "Month"}</text>

          <rect x="10" y="44" width="340" height="102" rx="10" className="rn-panel" />
          {[0, 1, 2, 3, 4, 5, 6].map((col) => (
            <g key={col}>
              <rect x={18 + col * 46.5} y="54" width="42" height="40" rx="5" className={col === 2 ? "rn-trip-block" : "rn-card-surface"} />
              <text x={24 + col * 46.5} y="67" className="rn-mono-sm">{7 + col}</text>
              {col >= 4 && <rect x={22 + col * 46.5} y="73" width="34" height="14" rx="3" className="rn-pill-accent" />}
              <rect x={18 + col * 46.5} y="98" width="42" height="40" rx="5" className="rn-card-surface" />
              <text x={24 + col * 46.5} y="111" className="rn-mono-sm">{14 + col}</text>
              {col === 0 && <rect x={22 + col * 46.5} y="117" width="34" height="14" rx="3" className="rn-pill-accent" />}
            </g>
          ))}
        </svg>
      );

    case "trips_radar_ledger":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="164" height="128" rx="10" className="rn-panel" />
          <text x="24" y="32" className="rn-label">{zh ? "出行排雷雷达" : "TRANSFER RADAR"}</text>
          <g className="rn-slide-a">
            <rect x="22" y="42" width="144" height="40" rx="7" className="rn-card-surface" />
            <rect x="22" y="42" width="3" height="40" rx="1.5" fill="var(--warn)" />
            <text x="32" y="57" className="rn-txt-bold">{zh ? "跨机场中转紧迫" : "Cross-airport tight"}</text>
            <text x="32" y="72" className="rn-mono-sm">NRT → HND · 150m &lt; 240m</text>
          </g>
          <g className="rn-slide-b">
            <rect x="22" y="90" width="144" height="40" rx="7" className="rn-card-surface" />
            <rect x="22" y="90" width="3" height="40" rx="1.5" className="rn-accent-fill" />
            <text x="32" y="105" className="rn-txt-bold">{zh ? "行程 .ics 导出" : "Itinerary .ics"}</text>
            <text x="32" y="120" className="rn-mono-accent">{zh ? "一键写入系统日历" : "Export to Calendar"}</text>
          </g>

          <rect x="184" y="14" width="164" height="128" rx="10" className="rn-panel" />
          <text x="196" y="32" className="rn-label">{zh ? "同行账本 · 按人分摊" : "CUSTOM SPLIT LEDGER"}</text>
          <rect x="194" y="42" width="144" height="54" rx="7" className="rn-card-surface" />
          <text x="204" y="58" className="rn-txt-bold">{zh ? "札幌拉面 · JPY 4,800" : "Ramen · JPY 4,800"}</text>
          <rect x="204" y="68" width="44" height="16" rx="8" className="rn-pill-accent" />
          <text x="226" y="79" textAnchor="middle" className="rn-pill-txt">Alex</text>
          <rect x="254" y="68" width="44" height="16" rx="8" className="rn-pill-accent" />
          <text x="276" y="79" textAnchor="middle" className="rn-pill-txt">Lin</text>
          <rect x="194" y="104" width="144" height="26" rx="7" className="rn-pill-accent" />
          <text x="266" y="120" textAnchor="middle" className="rn-pill-txt">{zh ? "Roam 小票智能记账" : "Roam Smart Receipt"}</text>
        </svg>
      );

    case "copilot_omni_crud":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="166" height="128" rx="10" className="rn-card-surface" />
          <rect x="22" y="24" width="146" height="24" rx="7" className="rn-panel" />
          <text x="32" y="40" className="rn-mono-accent">⌘K  CA725 / iCloud+</text>
          <g className="rn-slide-a">
            <rect x="22" y="56" width="146" height="22" rx="6" className="rn-pill-accent" />
            <text x="30" y="70" className="rn-pill-txt">{zh ? "出行 · CA725 HGH→KIX" : "Trips · CA725 HGH→KIX"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="22" y="84" width="146" height="22" rx="6" className="rn-card-tint" />
            <text x="30" y="98" className="rn-txt-sm">{zh ? "生活 · iCloud+ 2TB" : "Life · iCloud+ 2TB"}</text>
          </g>
          <rect x="22" y="112" width="146" height="20" rx="6" className="rn-card-tint" />
          <text x="30" y="125" className="rn-mono-sm">{zh ? "↑↓ 选择 · Enter 直达" : "↑↓ Select · Enter jump"}</text>

          <rect x="186" y="14" width="162" height="128" rx="10" className="rn-panel" />
          <text x="198" y="32" className="rn-label">{zh ? "生活订阅看板" : "SUBSCRIPTION BURN"}</text>
          <rect x="196" y="42" width="68" height="44" rx="7" className="rn-card-surface" />
          <text x="206" y="58" className="rn-mono-sm">{zh ? "月均" : "Monthly"}</text>
          <text x="206" y="76" className="rn-txt-bold">¥168</text>
          <rect x="270" y="42" width="68" height="44" rx="7" className="rn-card-surface" />
          <text x="280" y="58" className="rn-mono-sm">{zh ? "年化" : "Annual"}</text>
          <text x="280" y="76" className="rn-txt-bold">¥2,016</text>
          <rect x="196" y="96" width="142" height="34" rx="7" className="rn-card-surface" />
          <text x="206" y="111" className="rn-txt-sm">{zh ? "6 项 Copilot 读写可撤回" : "6 Reversible CRUD Actions"}</text>
          <text x="206" y="124" className="rn-mono-accent">{zh ? "改/删行程 · 记账 · 打卡" : "Trip · Expense · Habit"}</text>
        </svg>
      );

    case "schedule_drag_ics":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="168" height="128" rx="10" className="rn-panel" />
          <text x="24" y="32" className="rn-label">{zh ? "拖拽平移 · 拉伸时长" : "DRAG MOVE & RESIZE"}</text>
          <text x="24" y="56" className="rn-mono-sm">09:00</text>
          <text x="24" y="88" className="rn-mono-sm">10:00</text>
          <text x="24" y="120" className="rn-mono-sm">11:00</text>
          <g className="rn-slide-a">
            <rect x="64" y="46" width="104" height="46" rx="7" className="rn-trip-block" />
            <rect x="64" y="46" width="3" height="46" rx="1.5" className="rn-accent-fill" />
            <text x="74" y="64" className="rn-txt-bold">{zh ? "核心架构评审" : "Architecture Deep"}</text>
            <text x="74" y="78" className="rn-mono-sm">09:15–10:30 · 15m snap</text>
            <rect x="92" y="88" width="48" height="3" rx="1.5" className="rn-accent-fill" />
          </g>

          <rect x="188" y="14" width="160" height="128" rx="10" className="rn-panel" />
          <text x="200" y="32" className="rn-label">{zh ? "Tempo 重排预览 · 周报" : "REFLOW DIFF & REPORT"}</text>
          <rect x="198" y="42" width="140" height="40" rx="7" className="rn-card-surface" />
          <text x="208" y="57" className="rn-mono-sm">10:00–11:00 → 14:00–15:00</text>
          <text x="208" y="72" className="rn-mono-accent">{zh ? "先对照差异，再应用" : "Preview diff before apply"}</text>
          <rect x="198" y="90" width="140" height="40" rx="7" className="rn-card-surface" />
          <text x="208" y="106" className="rn-txt-bold">{zh ? "Forge 周报 · 45/60m" : "Forge Report · 45/60m"}</text>
          <text x="208" y="120" className="rn-mono-sm">{zh ? "实际专注自动汇入看板" : "Actual focus rolled up"}</text>
        </svg>
      );

    case "proactive_heartbeat":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="336" height="128" rx="10" className="rn-panel" />
          <text x="26" y="34" className="rn-label">{zh ? "主动值守心跳 · 每 10 分钟巡检" : "PROACTIVE HEARTBEAT · EVERY 10M"}</text>
          <path d="M 26 74 L 96 74 L 112 52 L 128 96 L 144 62 L 158 74 L 334 74" className="rn-arc-path" />
          <g className="rn-slide-a">
            <rect x="26" y="98" width="96" height="32" rx="7" className="rn-card-surface" />
            <text x="36" y="112" className="rn-code">Roam</text>
            <text x="36" y="124" className="rn-mono-sm">{zh ? "转机/住宿预警" : "Trip risks"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="132" y="98" width="96" height="32" rx="7" className="rn-card-surface" />
            <text x="142" y="112" className="rn-code">Forge</text>
            <text x="142" y="124" className="rn-mono-sm">{zh ? "停滞任务巡检" : "Stalled tasks"}</text>
          </g>
          <rect x="238" y="98" width="96" height="32" rx="7" className="rn-card-surface" />
          <text x="248" y="112" className="rn-code">Iggy</text>
          <text x="248" y="124" className="rn-mono-sm">{zh ? "疲劳与晚间打卡" : "Rhythm & habits"}</text>
        </svg>
      );

    case "smart_booking_llm":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="136" height="128" rx="10" className="rn-panel" />
          <text x="24" y="32" className="rn-label">{zh ? "订单截图 / 粘贴文本" : "SCREENSHOT / TEXT"}</text>
          <rect x="22" y="42" width="116" height="58" rx="7" className="rn-card-surface" />
          <rect x="30" y="52" width="52" height="8" rx="4" className="rn-card-tint" />
          <rect x="30" y="66" width="96" height="7" rx="3.5" className="rn-card-tint" />
          <rect x="30" y="80" width="76" height="7" rx="3.5" className="rn-card-tint" />
          <rect x="22" y="42" width="46" height="58" rx="7" className="rn-shimmer" />
          <rect x="22" y="110" width="116" height="22" rx="6" className="rn-pill-accent" />
          <text x="80" y="124" textAnchor="middle" className="rn-pill-txt">{zh ? "Roam · 视觉大模型" : "Roam · Vision LLM"}</text>

          <path d="M 154 78 L 182 78" className="rn-flow-line" />
          <polygon points="182,74 190,78 182,82" className="rn-accent-fill" />

          <rect x="196" y="14" width="152" height="128" rx="10" className="rn-panel" />
          <text x="208" y="32" className="rn-label">{zh ? "已识别 · 联程多段草稿" : "PARSED · MULTI-LEG"}</text>
          <g className="rn-slide-a">
            <rect x="206" y="40" width="132" height="32" rx="7" className="rn-card-surface" />
            <text x="214" y="54" className="rn-code">CA725</text>
            <text x="256" y="54" className="rn-txt-sm">HGH → KIX</text>
            <text x="214" y="66" className="rn-mono-sm">08:00 SHA → 11:15 TYO</text>
          </g>
          <g className="rn-slide-b">
            <rect x="206" y="78" width="132" height="32" rx="7" className="rn-card-surface" />
            <text x="214" y="92" className="rn-code">MM111</text>
            <text x="256" y="92" className="rn-txt-sm">KIX → CTS</text>
            <text x="214" y="104" className="rn-mono-sm">13:55 TYO → 15:50 TYO</text>
          </g>
          <rect x="206" y="116" width="132" height="18" rx="6" className="rn-accent-fill" />
          <text x="272" y="128" textAnchor="middle" className="rn-pin-code">{zh ? "一键确认写入（2 项）" : "Add 2 items to trip"}</text>
        </svg>
      );

    case "booking_editor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="214" height="128" rx="10" className="rn-card-surface" />
          <text x="28" y="34" className="rn-label">{zh ? "登机牌 · 可直接编辑或删除" : "BOARDING PASS · EDIT / DELETE"}</text>
          <text x="28" y="60" className="rn-txt-bold">HGH → KIX</text>
          <rect x="116" y="47" width="46" height="16" rx="5" className="rn-pill-accent" />
          <text x="139" y="58" textAnchor="middle" className="rn-pill-txt">CA725</text>
          <text x="28" y="80" className="rn-mono-accent">08:00 SHA → 11:15 TYO</text>
          <line x1="22" y1="98" x2="220" y2="98" stroke="var(--border2)" strokeWidth="1" strokeDasharray="4 3" />
          <text x="28" y="118" className="rn-mono-sm">{zh ? "杭州萧山 T4 → 大阪关西 T1" : "Hangzhou T4 → Osaka T1"}</text>
          <g className="rn-slide-a">
            <rect x="166" y="106" width="22" height="22" rx="6" className="rn-pill-accent" />
            <text x="177" y="120" textAnchor="middle" className="rn-pill-txt">{zh ? "改" : "Ed"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="194" y="106" width="22" height="22" rx="6" fill="var(--danger-bg)" stroke="var(--danger)" strokeOpacity="0.45" strokeWidth="1" />
            <text x="205" y="120" textAnchor="middle" fill="var(--danger)" fontSize="8.5" fontWeight="700">{zh ? "删" : "Rm"}</text>
          </g>

          <path d="M 234 78 L 256 78" className="rn-flow-line" />
          <rect x="262" y="24" width="84" height="48" rx="8" className="rn-panel" />
          <text x="304" y="45" textAnchor="middle" className="rn-txt-bold">{zh ? "周/日日程" : "Schedule"}</text>
          <text x="304" y="60" textAnchor="middle" className="rn-mono-accent">{zh ? "实时同步" : "Live sync"}</text>
          <rect x="262" y="84" width="84" height="48" rx="8" className="rn-panel" />
          <text x="304" y="105" textAnchor="middle" className="rn-txt-bold">{zh ? "航线地图" : "Route Map"}</text>
          <text x="304" y="120" textAnchor="middle" className="rn-mono-accent">{zh ? "自动重算" : "Auto-update"}</text>
        </svg>
      );

    case "flight_schedule":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="16" width="146" height="124" rx="10" className="rn-panel" />
          <text x="24" y="34" className="rn-label">{zh ? "出行舱 · 航班" : "TRIPS · FLIGHTS"}</text>
          <rect x="22" y="44" width="126" height="36" rx="7" className="rn-card-tint" />
          <text x="30" y="59" className="rn-code">CA725</text>
          <text x="72" y="59" className="rn-txt-sm">{zh ? "杭州 → 大阪" : "HGH → KIX"}</text>
          <text x="30" y="73" className="rn-mono-sm">08:00 SHA → 11:15 TYO</text>
          <rect x="22" y="88" width="126" height="36" rx="7" className="rn-card-tint" />
          <text x="30" y="103" className="rn-code">MM111</text>
          <text x="72" y="103" className="rn-txt-sm">{zh ? "大阪 → 札幌" : "KIX → CTS"}</text>
          <text x="30" y="117" className="rn-mono-sm">13:55–15:50 TYO</text>

          <path d="M 164 78 L 196 78" className="rn-flow-line" />
          <polygon points="196,74 204,78 196,82" className="rn-accent-fill" />

          <rect x="210" y="16" width="138" height="124" rx="10" className="rn-panel" />
          <text x="222" y="33" className="rn-txt-bold">{zh ? "周五 12/11" : "Fri Dec 11"}</text>
          <rect x="290" y="21" width="48" height="16" rx="5" className="rn-pill-accent" />
          <text x="314" y="32" textAnchor="middle" className="rn-pill-txt">250m</text>
          <rect x="220" y="42" width="118" height="18" rx="5" className="rn-trip-bar" />
          <text x="228" y="54" className="rn-trip-txt">{zh ? "日本札幌 · D1" : "Sapporo · D1"}</text>

          <g className="rn-slide-a">
            <rect x="220" y="66" width="118" height="30" rx="6" className="rn-trip-block" />
            <rect x="220" y="66" width="3" height="30" rx="1.5" className="rn-cyan-fill" />
            <text x="229" y="79" className="rn-mono-sm">08:00–10:15 SHA</text>
            <text x="229" y="91" className="rn-txt-sm">CA725 · HGH → KIX</text>
          </g>
          <g className="rn-slide-b">
            <rect x="220" y="102" width="118" height="30" rx="6" className="rn-trip-block" />
            <rect x="220" y="102" width="3" height="30" rx="1.5" className="rn-cyan-fill" />
            <text x="229" y="115" className="rn-mono-sm">12:55–14:50 SHA</text>
            <text x="229" y="127" className="rn-txt-sm">MM111 · KIX → CTS</text>
          </g>
        </svg>
      );

    case "flight_corridor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <defs>
            <pattern id="rnMapGrid" width="24" height="24" patternUnits="userSpaceOnUse">
              <path d="M 24 0 L 0 0 0 24" fill="none" stroke="currentColor" strokeOpacity="0.08" strokeWidth="1" />
            </pattern>
          </defs>
          <rect x="8" y="10" width="344" height="136" rx="10" className="rn-panel" />
          <rect x="8" y="10" width="344" height="136" rx="10" fill="url(#rnMapGrid)" />

          <path d="M 58 118 Q 112 72 178 96" className="rn-arc-path" />
          <path d="M 178 96 Q 222 52 288 38" className="rn-arc-path rn-arc-delay-1" />
          <path d="M 288 38 Q 312 68 266 94" className="rn-arc-path rn-arc-delay-2" />
          <path d="M 266 94 Q 168 144 58 118" className="rn-arc-path rn-arc-delay-3" />

          <text x="112" y="78" textAnchor="middle" className="rn-mono-accent">CA725</text>
          <text x="220" y="54" textAnchor="middle" className="rn-mono-accent">MM111</text>
          <text x="308" y="72" textAnchor="middle" className="rn-mono-sm">MM578</text>
          <text x="166" y="135" textAnchor="middle" className="rn-mono-sm">CA146</text>

          <g className="rn-pin-pulse">
            <circle cx="58" cy="118" r="10" className="rn-accent-fill" />
            <text x="58" y="121" textAnchor="middle" className="rn-pin-code">HGH</text>
          </g>
          <circle cx="178" cy="96" r="10" className="rn-accent-fill" />
          <text x="178" y="99" textAnchor="middle" className="rn-pin-code">KIX</text>
          <circle cx="288" cy="38" r="11" className="rn-accent-fill" />
          <text x="288" y="41" textAnchor="middle" className="rn-pin-code">CTS</text>
          <circle cx="266" cy="94" r="10" className="rn-accent-fill" />
          <text x="266" y="97" textAnchor="middle" className="rn-pin-code">NRT</text>

          <rect x="20" y="20" width="96" height="20" rx="6" className="rn-pill-accent" />
          <text x="68" y="33" textAnchor="middle" className="rn-pill-txt">5,292 km · 4 legs</text>
        </svg>
      );

    case "editorial_chat":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="10" className="rn-panel" />
          <rect x="256" y="18" width="76" height="22" rx="11" className="rn-accent-fill" />
          <text x="294" y="33" textAnchor="middle" className="rn-pin-code">{zh ? "帮我录入吧" : "Import it"}</text>

          <circle cx="34" cy="54" r="8" className="rn-pill-accent" />
          <text x="48" y="57" className="rn-txt-bold">Navi</text>
          <text x="82" y="57" className="rn-mono-sm">{zh ? "总管秘书" : "Chief of Staff"}</text>

          <rect x="26" y="66" width="308" height="72" rx="9" className="rn-card-surface" />
          <rect x="26" y="66" width="308" height="22" rx="9" className="rn-plan-hd-bg" />
          <circle cx="38" cy="77" r="3.5" className="rn-accent-fill" />
          <text x="48" y="81" className="rn-mono-accent">{zh ? "已写入工作台 · 5 项" : "Applied to workspace · 5"}</text>

          <rect x="38" y="94" width="36" height="14" rx="4" className="rn-pill-accent" />
          <text x="56" y="104" textAnchor="middle" className="rn-pill-txt">CA725</text>
          <text x="80" y="104" className="rn-txt-sm">{zh ? "杭州萧山 → 大阪关西 · 08:00–11:15" : "HGH → KIX · 08:00–11:15"}</text>

          <rect x="38" y="114" width="72" height="17" rx="8.5" className="rn-pill-accent" />
          <text x="74" y="126" textAnchor="middle" className="rn-pill-txt">{zh ? "定位查看" : "Locate"}</text>
          <rect x="282" y="114" width="42" height="17" rx="6" className="rn-card-tint" />
          <text x="303" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "撤回" : "Undo"}</text>
          <rect x="26" y="66" width="60" height="72" rx="9" className="rn-shimmer" />
        </svg>
      );

    case "release_center":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="110" height="128" rx="10" className="rn-panel" />
          <rect x="24" y="24" width="66" height="10" rx="5" className="rn-card-tint" />
          <rect x="24" y="42" width="84" height="8" rx="4" className="rn-card-tint" />
          <rect x="24" y="56" width="72" height="8" rx="4" className="rn-card-tint" />
          <rect x="22" y="106" width="94" height="26" rx="8" className="rn-card-surface" />
          <circle cx="34" cy="119" r="3.5" className="rn-accent-fill" />
          <text x="44" y="123" className="rn-mono-accent">{CURRENT_VERSION}</text>

          <rect x="138" y="14" width="208" height="128" rx="10" className="rn-card-surface" />
          <rect x="150" y="26" width="54" height="18" rx="9" className="rn-accent-fill" />
          <text x="177" y="38" textAnchor="middle" className="rn-pin-code">{CURRENT_VERSION}</text>
          <text x="212" y="39" className="rn-txt-bold">{zh ? "版本更新说明" : "What's New"}</text>
          <rect x="150" y="54" width="88" height="44" rx="7" className="rn-card-tint" />
          <rect x="246" y="54" width="88" height="44" rx="7" className="rn-card-tint" />
          <rect x="150" y="108" width="184" height="20" rx="6" className="rn-pill-accent" />
          <text x="242" y="121" textAnchor="middle" className="rn-pill-txt">{zh ? "图文并茂 · 每次发布自动提醒" : "Visual notes on every release"}</text>
        </svg>
      );

    case "virtual_cursor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="332" height="128" rx="10" className="rn-panel" />
          <rect x="14" y="14" width="332" height="3" className="rn-stream-bar" />
          <rect x="28" y="32" width="86" height="92" rx="8" className="rn-card-tint" />
          <rect x="38" y="46" width="66" height="16" rx="5" className="rn-pill-accent" />
          <text x="71" y="57" textAnchor="middle" className="rn-pill-txt">{zh ? "出行舱" : "Trips"}</text>
          <rect x="128" y="32" width="204" height="92" rx="8" className="rn-card-surface" />
          <rect x="142" y="48" width="176" height="28" rx="6" className="rn-card-tint" />
          <rect x="142" y="84" width="128" height="10" rx="5" className="rn-card-tint" />

          <circle cx="226" cy="62" r="14" className="rn-ripple" />
          <g className="rn-cursor-glide">
            <path d="M 222 58 L 238 66 L 230 69 L 227 77 Z" className="rn-accent-fill" />
            <rect x="242" y="64" width="76" height="18" rx="9" className="rn-card-surface" />
            <text x="280" y="76" textAnchor="middle" className="rn-mono-accent">Navi · Click</text>
          </g>
        </svg>
      );

    case "multi_flight_import":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="16" y="20" width="108" height="116" rx="10" className="rn-panel" />
          <text x="70" y="40" textAnchor="middle" className="rn-label">{zh ? "订单截图" : "SCREENSHOT"}</text>
          <rect x="28" y="50" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="28" y="70" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="28" y="90" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="20" y="44" width="100" height="3" rx="1.5" className="rn-scan-line" />

          <path d="M 132 78 L 158 78" className="rn-flow-line" />
          <rect x="166" y="20" width="178" height="116" rx="10" className="rn-card-surface" />
          <text x="178" y="39" className="rn-txt-bold">{zh ? "札幌往返 · 12/11–12/14" : "Sapporo · Dec 11–14"}</text>
          <rect x="178" y="49" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="61" className="rn-mono-sm">1. create_trip (Asia/Tokyo)</text>
          <rect x="178" y="73" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="85" className="rn-mono-sm">2–3. CA725 · MM111 (Day 1)</text>
          <rect x="178" y="97" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="109" className="rn-mono-sm">4–5. MM578 · CA146 (Day 4)</text>
        </svg>
      );

    case "companions_cast":
      return (
        <div className="rn-cast-stage" aria-hidden="true">
          <div className="rn-cast-item">
            <MascotAvatar animal="devon" artStyle="cel" variant="full" pose="sit" shape="floating" name="Navi" size={76} ring={false} />
            <span>Navi</span>
          </div>
          <div className="rn-cast-item">
            <MascotAvatar animal="bengal" artStyle="cel" variant="full" pose="work" shape="floating" name="Roam" size={76} ring={false} />
            <span>Roam</span>
          </div>
          <div className="rn-cast-item">
            <MascotAvatar animal="iggy" artStyle="cel" variant="full" pose="sit" shape="floating" name="Iggy" size={76} ring={false} />
            <span>Iggy</span>
          </div>
        </div>
      );

    case "delegation_portal":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="16" y="16" width="328" height="124" rx="10" className="rn-panel" />
          <rect x="28" y="28" width="112" height="22" rx="7" className="rn-pill-accent" />
          <text x="84" y="42" textAnchor="middle" className="rn-pill-txt">{zh ? "仅闲忙 + 城市时区" : "Free/Busy + City"}</text>
          <rect x="150" y="28" width="90" height="22" rx="7" className="rn-card-tint" />
          <text x="195" y="42" textAnchor="middle" className="rn-mono-sm">{zh ? "口令保护" : "Passcode"}</text>
          <rect x="28" y="62" width="146" height="64" rx="8" className="rn-card-surface" />
          <text x="40" y="80" className="rn-txt-bold">{zh ? "忙碌时段（已脱敏）" : "Busy (Redacted)"}</text>
          <text x="40" y="98" className="rn-mono-sm">09:30–10:30 · 14:00–16:00</text>
          <text x="40" y="114" className="rn-mono-accent">{zh ? "空闲：10:30–14:00" : "Free: 10:30–14:00"}</text>
          <rect x="186" y="62" width="146" height="64" rx="8" className="rn-card-surface" />
          <text x="198" y="80" className="rn-txt-bold">{zh ? "外部排期提议" : "Guest Proposal"}</text>
          <text x="198" y="98" className="rn-mono-sm">{zh ? "进入分诊台待你确认" : "Queued in Triage"}</text>
          <rect x="198" y="105" width="76" height="14" rx="4" className="rn-pill-accent" />
          <text x="236" y="115" textAnchor="middle" className="rn-pill-txt">{zh ? "批准并排入" : "Approve"}</text>
        </svg>
      );
  }
}

export function ReleaseHistory({ onViewed, onClose, locale, t, onJumpCabin }: ReleaseProps) {
  const [selected, setSelected] = useState(CURRENT_VERSION);
  useEffect(() => { onViewed?.(); }, [onViewed]);
  const entry = RELEASES.find((r) => r.version === selected) ?? RELEASES[0];
  return (
    <>
        <nav className="rn-tabs" aria-label={t("whatsNewTitle")}>
          {RELEASES.map((rel) => (
            <button
              key={rel.version}
              type="button"
              className="rn-tab"
              aria-pressed={rel.version === entry.version}
              onClick={() => setSelected(rel.version)}
            >
              <strong className="tnum">{rel.version}</strong>
              {rel.version === CURRENT_VERSION && <span className="rn-tab-latest">{t("whatsNewLatest")}</span>}
              <small className="tnum">{rel.date.slice(5)}</small>
            </button>
          ))}
        </nav>

        <div className="rn-body">
          <section className="rn-hero">
            <div className="rn-hero-top">
              <span className="rn-hero-ver tnum">{entry.version}</span>
              <time className="muted small tnum">{entry.date}</time>
            </div>
            <h3>{entry.headline[locale]}</h3>
            <p className="muted small">{entry.intro[locale]}</p>
          </section>

          <div className="rn-grid">
            {entry.features.map((feat) => (
              <article key={feat.id} className="rn-card">
                <div className="rn-visual">
                  <span className="rn-visual-tag">
                    {feat.animated ? t("whatsNewMotion") : t("whatsNewStatic")}
                  </span>
                  <ReleaseVisualStage visual={feat.visual} locale={locale} />
                </div>
                <div className="rn-card-body">
                  <div className="rn-card-top">
                    <span className="rn-feat-tag">{feat.tag[locale]}</span>
                    {onJumpCabin && feat.jumpCabin && (
                      <button
                        type="button"
                        className="rn-try-btn"
                        onClick={() => {
                          onClose();
                          onJumpCabin(feat.jumpCabin!);
                        }}
                      >
                        <span>{t("whatsNewTry")}</span>
                        <ArrowUpRight size={13} strokeWidth={1.8} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                  <h4>{feat.title[locale]}</h4>
                  <p className="rn-card-sum">{feat.summary[locale]}</p>
                  <ul className="rn-points">
                    {feat.points[locale].map((pt, idx) => (
                      <li key={idx}>{pt}</li>
                    ))}
                  </ul>
                </div>
              </article>
            ))}
          </div>
        </div>
    </>
  );
}
