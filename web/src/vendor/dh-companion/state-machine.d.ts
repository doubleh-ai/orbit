import type { CompanionState, RigPose } from "./types.js";
export declare function normalizeState(raw: string | null | undefined): CompanionState;
export declare class CompanionStateMachine {
    baseState: Exclude<CompanionState, "celebrate">;
    activeState: CompanionState;
    private celebrateStartMs;
    private onCelebrateEnd?;
    private readonly phaseOffset;
    private nextBlinkMs;
    private blinkStartMs;
    private doubleBlinkPending;
    private nextEarFlickMs;
    private earFlickStartMs;
    private earFlickSide;
    private nextSaccadeMs;
    private saccadeTargetX;
    private saccadeTargetY;
    private cur;
    private pointerX;
    private pointerY;
    private pointerWeight;
    constructor(onCelebrateEnd?: () => void);
    setState(next: CompanionState, nowMs: number): {
        from: CompanionState;
        to: CompanionState;
    } | null;
    setPointer(nx: number, ny: number, weight?: number): void;
    sampleStaticPose(): RigPose;
    step(nowMs: number, dtSec: number): RigPose;
    private sampleBlink;
    private sampleEarFlick;
    private sampleIdleSaccade;
    private computeTargetPose;
}
