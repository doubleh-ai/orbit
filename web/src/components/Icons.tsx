import type { ReactNode } from "react";

const Svg = ({ children, size = 20 }: { children: ReactNode; size?: number }) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {children}
  </svg>
);
/** Duotone nav icon: soft currentColor fill layer (opacity driven by CSS `.ic-fill`) under a 1.6 stroke. */
const NavSvg = ({ children, size = 20 }: { children: ReactNode; size?: number }) => (
  <svg className="nav-ic" viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {children}
  </svg>
);
type P = { size?: number };

export const OrbitMark = ({ size = 26 }: P) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M7.3 9.4L6.3 5.5c-.2-.8.6-1.3 1.3-.9l2.6 1.6a5.7 5.7 0 0 1 3.6 0l2.6-1.6c.7-.4 1.5.1 1.3.9l-1 3.9a5.6 5.6 0 1 1-9.4 0Z" fill="currentColor" fillOpacity="0.16" />
    <path d="M9.6 12.1c.4-.5 1-.5 1.4 0M13 12.1c.4-.5 1-.5 1.4 0" strokeWidth="1.5" />
    <path d="M4.2 14.8c-1.5-.3-2.3-1-2.1-1.9.3-1.5 4.7-2 9.9-1.1 5.2.9 9.2 2.9 8.9 4.4-.2.9-1.4 1.4-3.3 1.5" transform="rotate(-18 12 13)" />
    <path d="M19.6 3.1l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6Z" fill="currentColor" stroke="none" />
  </svg>
);
export const TriageIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <path className="ic-fill" d="M4 13h4.5l1 2.5h5l1-2.5H20v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z" />
    <path d="M4 13l2.2-7.2A2 2 0 018.1 4.4h7.8a2 2 0 011.9 1.4L20 13" />
    <path d="M4 13v5a2 2 0 002 2h12a2 2 0 002-2v-5h-4.5l-1 2.5h-5L8.5 13z" />
  </NavSvg>
);
export const ScheduleIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <circle className="ic-fill" cx="12" cy="12" r="8.5" />
    <circle cx="12" cy="12" r="8.5" />
    <path d="M12 7.5V12l3 2" />
    <path d="M12 3.5v1.4" />
  </NavSvg>
);
export const WorkIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <rect className="ic-fill" x="3.5" y="4" width="4.6" height="16" rx="1.2" />
    <rect x="3.5" y="4" width="4.6" height="16" rx="1.2" />
    <rect x="9.7" y="4" width="4.6" height="10" rx="1.2" />
    <rect x="15.9" y="4" width="4.6" height="13" rx="1.2" />
  </NavSvg>
);
export const TripIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <path className="ic-fill" d="M3 12.2l17.5-7.4-8.8 9.2z" />
    <path d="M3 12.2l17.5-7.4-4.8 14.4-4-5.2z" />
    <path d="M11.7 14l-.5 4" />
  </NavSvg>
);
export const LedgerIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <path className="ic-fill" d="M4 7.2A2.2 2.2 0 0 1 6.2 5h11.6A2.2 2.2 0 0 1 20 7.2v2.3H4z" />
    <rect x="4" y="5" width="16" height="14" rx="2.2" />
    <path d="M4 9.5h16" />
    <circle cx="15.8" cy="14.2" r="1.3" />
  </NavSvg>
);
export const LifeIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <path className="ic-fill" d="M12 20s-7-4.4-7-10a4 4 0 017-2.6A4 4 0 0119 10c0 5.6-7 10-7 10z" />
    <path d="M12 20s-7-4.4-7-10a4 4 0 017-2.6A4 4 0 0119 10c0 5.6-7 10-7 10z" />
    <path className="ic-pulse" d="M7.6 11.6h2l1.2-2.2 2 4 1.2-1.8h2.4" />
  </NavSvg>
);
export const ConnectionsIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <circle className="ic-fill" cx="9" cy="10" r="3.2" />
    <circle cx="9" cy="10" r="3.2" />
    <circle cx="17.2" cy="8.2" r="2.3" />
    <path d="M3.5 18.8c.6-2.9 2.7-4.6 5.5-4.6s4.9 1.7 5.5 4.6" />
    <path d="M15.2 13.2c2.3-.3 4.3.9 5.2 3.6" />
    <path d="M4.2 6.2a9.5 9.5 0 0 1 14.2-.5" strokeDasharray="2 2.2" />
  </NavSvg>
);
export const AgentsIcon = ({ size }: P) => (
  <NavSvg size={size}>
    <circle className="ic-fill" cx="8" cy="9" r="3" />
    <circle cx="8" cy="9" r="3" />
    <circle cx="17" cy="10" r="2.4" />
    <path d="M2.8 19c.5-3 2.6-4.8 5.2-4.8s4.7 1.8 5.2 4.8M15 14.6c2.7-.5 5.3.8 6.2 4" />
  </NavSvg>
);
export const SearchIcon = ({ size }: P) => <Svg size={size}><circle cx="11" cy="11" r="6.5" /><path d="M16 16l4 4" /></Svg>;
export const SunIcon = ({ size }: P) => <Svg size={size}><circle cx="12" cy="12" r="3.8" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4" /></Svg>;
export const MoonIcon = ({ size }: P) => <Svg size={size}><path d="M20 14.2A8 8 0 019.8 4 8 8 0 1020 14.2z" /></Svg>;
export const LockIcon = ({ size }: P) => <Svg size={size}><rect x="5" y="10.5" width="14" height="9.5" rx="2" /><path d="M8.5 10.5V8a3.5 3.5 0 017 0v2.5" /></Svg>;
export const UsersIcon = ({ size }: P) => <Svg size={size}><circle cx="9" cy="8.5" r="3.2" /><path d="M3 19.5c.6-3.3 3-5 6-5s5.4 1.7 6 5M16.5 5.8a3 3 0 010 5.4M18 14.8c1.8.6 2.9 2.2 3.2 4.4" /></Svg>;
export const CheckIcon = ({ size }: P) => <Svg size={size}><path d="M5 12.5l4.2 4.2L19 7" /></Svg>;
export const ClockIcon = ({ size }: P) => <Svg size={size}><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></Svg>;
export const ArrowRightIcon = ({ size }: P) => <Svg size={size}><path d="M5 12h14M13 6l6 6-6 6" /></Svg>;
export const UndoIcon = ({ size }: P) => <Svg size={size}><path d="M9 7L4.5 11.5 9 16M5 11.5h8.5a5.5 5.5 0 010 11" transform="translate(0 -3)" /></Svg>;
export const PlusIcon = ({ size }: P) => <Svg size={size}><path d="M12 5v14M5 12h14" /></Svg>;
export const RefreshIcon = ({ size }: P) => <Svg size={size}><path d="M19.5 8A8 8 0 006.2 6.2L4 8.5M4.5 16A8 8 0 0017.8 17.8L20 15.5M4 4v4.5h4.5M20 20v-4.5h-4.5" /></Svg>;
export const ShieldIcon = ({ size }: P) => <Svg size={size}><path d="M12 3l7 2.8v5.4c0 4.4-2.9 8-7 9.8-4.1-1.8-7-5.4-7-9.8V5.8z" /><path d="M9 12l2.2 2.2L15.2 10" /></Svg>;
export const GlobeIcon = ({ size }: P) => <Svg size={size}><circle cx="12" cy="12" r="8.5" /><path d="M3.5 12h17M12 3.5c2.4 2.4 3.6 5.2 3.6 8.5s-1.2 6.1-3.6 8.5c-2.4-2.4-3.6-5.2-3.6-8.5s1.2-6.1 3.6-8.5z" /></Svg>;
export const ChatIcon = ({ size }: P) => <Svg size={size}><path d="M4 5.5h16v10.5H10l-4.5 3.5V16H4z" /></Svg>;
export const FlagIcon = ({ size }: P) => <Svg size={size}><path d="M5.5 21V4.5M5.5 5h11l-2 3.7 2 3.7h-11" /></Svg>;
export const PaperclipIcon = ({ size }: P) => <Svg size={size}><path d="M19 11.5l-7 7a4.5 4.5 0 01-6.4-6.4l7.8-7.8a3 3 0 014.3 4.3l-7.8 7.7a1.5 1.5 0 01-2.1-2.1l7-7" /></Svg>;
export const BedIcon = ({ size }: P) => <Svg size={size}><path d="M3.5 18V6.5M3.5 14h17V18M3.5 14V11a2 2 0 012-2H12a3.5 3.5 0 013.5 3.5V14" /><circle cx="7.5" cy="11.5" r="1.4" /></Svg>;
export const MapPinIcon = ({ size }: P) => <Svg size={size}><path d="M12 21s6.5-5.6 6.5-11a6.5 6.5 0 10-13 0c0 5.4 6.5 11 6.5 11z" /><circle cx="12" cy="10" r="2.3" /></Svg>;
export const CopyIcon = ({ size }: P) => <Svg size={size}><rect x="8.5" y="8.5" width="11" height="11" rx="2" /><path d="M15.5 8.5V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7.5a2 2 0 002 2h2.5" /></Svg>;
export const LogoutIcon = ({ size }: P) => <Svg size={size}><path d="M14 4.5H7A2 2 0 005 6.5v11a2 2 0 002 2h7M10 12h10M17 8l3.5 4-3.5 4" /></Svg>;
export const CloseIcon = ({ size }: P) => <Svg size={size}><path d="M6 6l12 12M18 6L6 18" /></Svg>;
export const CloudIcon = ({ size }: P) => <Svg size={size}><path d="M7 18h10.5a3.5 3.5 0 00.5-6.95A5.5 5.5 0 007.3 9.2 3.8 3.8 0 007 18z" /></Svg>;
export const RadarIcon = ({ size }: P) => <Svg size={size}><circle cx="12" cy="12" r="8.5" /><circle cx="12" cy="12" r="4.2" /><path d="M12 12l5.8-5.8" /></Svg>;
export const ExternalIcon = ({ size }: P) => <Svg size={size}><path d="M14 5h5v5M19 5l-9 9M18 13v5a1.5 1.5 0 01-1.5 1.5h-10A1.5 1.5 0 015 18V7.5A1.5 1.5 0 016.5 6H11" /></Svg>;
export const ChevronDownIcon = ({ size }: P) => <Svg size={size}><path d="M6.5 9.5L12 15l5.5-5.5" /></Svg>;
