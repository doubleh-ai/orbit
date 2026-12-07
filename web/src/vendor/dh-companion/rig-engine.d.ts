import type { ArtStyle, ContainerShape, CompanionVariant, PortraitRig, RigPose } from "./types.js";
export interface CameraSpec {
    cx: number;
    cy: number;
    zoom: number;
}
export declare function computeCamera(style: ArtStyle, shape: ContainerShape, cssPx: number, variant?: CompanionVariant): CameraSpec;
export declare class SharedRigRenderer {
    private static instance;
    private static viewportObserver?;
    private static readonly viewportListeners;
    static observeHost(host: Element, onVisibility: (visible: boolean) => void): () => void;
    static getInstance(): SharedRigRenderer;
    private readonly glCanvas;
    private gl;
    private program;
    private indexCount;
    private uniforms;
    private textures;
    private contextLost;
    private constructor();
    getStats(): {
        contextCount: number;
        textureCount: number;
        webglActive: boolean;
    };
    isWebGLActive(): boolean;
    private initGL;
    private getOrUploadTexture;
    renderToCanvas(targetCanvas: HTMLCanvasElement, imgUrl: string, img: HTMLImageElement, rig: PortraitRig, style: ArtStyle, shape: ContainerShape, pose: RigPose, cssPx: number, variant?: CompanionVariant): void;
    private drawEyelids;
}
