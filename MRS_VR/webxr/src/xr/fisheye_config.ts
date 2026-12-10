import { getHeadDisplayConfig } from "./head_display_config";

export type FisheyeEye = {
	centerX: number;
	centerY: number;
	/** Radius at half the configured FOV, as a fraction of one eye's image width. */
	radius: number;
	verticalScale: number;
};

export type HeadDisplaySettings = {
	mode: "panel" | "immersive";
	projection: "equidistant" | "equisolid";
	fovDeg: number;
	swapEyes: boolean;
	flipY: boolean;
	left: FisheyeEye;
	right: FisheyeEye;
};

export type HeadDisplayPatch = Partial<Omit<HeadDisplaySettings, "left" | "right">> & {
	left?: Partial<FisheyeEye>;
	right?: Partial<FisheyeEye>;
};

// Example viewing parameters, not a calibration for a particular camera.
export const defaultHeadDisplay: HeadDisplaySettings = {
	mode: "panel",
	...getHeadDisplayConfig().lens,
	projection: getHeadDisplayConfig().lens.projection as HeadDisplaySettings["projection"],
};
