import { getHeadDisplayConfig, getHeadImmersiveConfig } from "./head_display_config";

// The planar head screen shares the existing workspace anchor and distance controls.
export function headWindowDimensions() {
	const config = getHeadDisplayConfig().window;
	const { perspectiveScreen, imageScale } = getHeadImmersiveConfig();
	const aspect = perspectiveScreen.aspectWidth / perspectiveScreen.aspectHeight;
	const width = perspectiveScreen.width * imageScale;
	return { ...config, width, height: width / aspect, aspect, distance: perspectiveScreen.distance };
}

export function sidePanelHeight() {
	const config = getHeadDisplayConfig();
	return config.window.width * config.window.aspectHeight / config.window.aspectWidth * config.layout.sideHeightRatio;
}
