import type { CompanionState } from "./types.js";
export interface RiveInputHandle {
    name: string;
    value?: boolean | number;
    fire?: () => void;
}
export interface RiveInstance {
    stateMachineInputs: (name: string) => RiveInputHandle[];
    cleanup: () => void;
    resizeDrawingSurfaceToCanvas?: () => void;
}
export declare class RiveAdapter {
    private instance;
    private inputs;
    static isRuntimeAvailable(): boolean;
    mount(canvas: HTMLCanvasElement, src: string, stateMachine?: string, onReady?: () => void, onError?: () => void): boolean;
    applyState(state: CompanionState): void;
    destroy(): void;
}
