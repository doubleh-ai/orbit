export type CompanionState = "idle" | "working" | "focus_dnd" | "travel_shield" | "celebrate";
export type CompanionVariant = "bust" | "full";
export type CompanionPose = "bust" | "sit" | "work" | "rest" | "auto";
export type InputCompanionState = CompanionState | "resting";
export type ArtStyle = "plush" | "cel" | "pixel" | "matte" | "print" | "planar";
export type EngineMode = "auto" | "rig" | "webp-seq" | "static" | "rive";
export type ContainerShape = "medallion" | "floating";
export type MotionMode = "auto" | "reduced" | "off";
export type LidMode = "blink" | "serene" | "happy";
export interface EyeRig {
    center: [number, number];
    rx: number;
    ry: number;
    tilt_deg: number;
    /** Inked socket perimeter in normalized source-image coordinates. */
    socket?: [number, number][];
    lid_top_hex: string;
    lid_bottom_hex: string;
    crease_hex: string;
}
export interface EarRig {
    tip: [number, number];
    pivot: [number, number];
}
export interface PortraitRig {
    calibrated: boolean;
    /** Scales head translation independently of rotation for tightly framed artwork. */
    head_shift_scale?: number;
    tail?: {
        pivot: [number, number];
        tip: [number, number];
        guard_x?: number;
        guard_side?: -1 | 1;
        /** Directed body boundary. A third vertex protects a corner such as a planted paw. */
        fold_edge?: [[number, number], [number, number], [number, number]?];
        /** Horizontal and vertical projection of the tail swing on the canvas. */
        sway_scale?: [number, number];
    };
    eyes_closed?: boolean;
    ear_L: EarRig;
    ear_R: EarRig;
    eye_L?: EyeRig;
    eye_R?: EyeRig;
    eyes_center: [number, number];
    neck_pivot: [number, number];
    collar: [number, number];
    badge_ne: [number, number];
}
export interface PortraitEntry {
    variant: CompanionVariant;
    pose: Exclude<CompanionPose, "auto">;
    animal: string;
    style: ArtStyle;
    pilot: boolean;
    cutouts: {
        medallion: string;
        floating: string;
        medallion_bytes: number;
        floating_bytes: number;
    };
    anchors: Record<string, [number, number]>;
    rig: PortraitRig;
    sequences: Partial<Record<CompanionState, {
        path: string;
        bytes: number;
    }>>;
    sequences_total_bytes: number;
}
export interface CompanionManifest {
    version: string;
    canvas_size: number;
    states: CompanionState[];
    pilots: string[];
    animals: {
        id: string;
        name: {
            zh: string;
            en: string;
        };
        prism_seat: string | null;
        orbit_seat: string | null;
    }[];
    styles: {
        id: ArtStyle;
        name: {
            zh: string;
            en: string;
        };
        family: "orbit" | "prism";
    }[];
    portraits: Record<string, PortraitEntry>;
}
export interface RigPose {
    tailRot: number;
    breath: number;
    headRot: number;
    headDx: number;
    headDy: number;
    earRotL: number;
    earRotR: number;
    gazeX: number;
    gazeY: number;
    pupilX: number;
    pupilY: number;
    eyelidClosure: number;
    lidMode: LidMode;
    saturation: number;
}
export interface CompanionTelemetry {
    engine: Exclude<EngineMode, "auto">;
    state: CompanionState;
    fps: number;
    frameTimeMs: number;
    cutoutBytes: number;
    seqStateBytes: number;
    seqTotalBytes: number;
    calibrated: boolean;
}
