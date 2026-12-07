import type { ArtStyle, ContainerShape, CompanionVariant, CompanionPose, EngineMode, InputCompanionState, MotionMode } from "./types.js";
export interface CompanionAvatarProps {
    animal: string;
    variant?: CompanionVariant;
    pose?: CompanionPose;
    artStyle?: ArtStyle;
    name?: string;
    size?: number;
    status?: InputCompanionState;
    ring?: boolean;
    shape?: ContainerShape;
    engine?: EngineMode;
    motion?: MotionMode;
    assetBase?: string;
    riveSrc?: string;
}
export interface DhCompanionAttributes {
    animal?: string;
    variant?: CompanionVariant;
    pose?: CompanionPose;
    "art-style"?: ArtStyle;
    "style-name"?: ArtStyle;
    state?: InputCompanionState;
    size?: number | string;
    ring?: boolean | string;
    shape?: ContainerShape;
    engine?: EngineMode;
    motion?: MotionMode;
    "asset-base"?: string;
    "rive-src"?: string;
    class?: string;
    title?: string;
    "aria-label"?: string;
}
declare global {
    interface HTMLElementTagNameMap {
        "dh-companion": HTMLElement & {
            animal: string;
            variant: CompanionVariant;
            pose: CompanionPose;
            artStyle: ArtStyle;
            state: string;
            size: number;
            ring: boolean;
            shape: ContainerShape;
            engine: EngineMode;
            motion: MotionMode;
            assetBase: string;
            triggerCelebrate: () => void;
        };
    }
}
