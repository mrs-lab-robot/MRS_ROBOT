import defaults from "../../../config/head-display.json";
import immersiveDefaults from "../../../config/head-immersive.json";

export type HeadDisplayConfig = typeof defaults;
export type HeadImmersiveConfig = Omit<typeof immersiveDefaults, "registration"> & {
	registration: typeof immersiveDefaults.registration & {
		mode?: "static-comparison";
		axisTiltDeg?: number;
		axisDisplacementMm?: number;
	};
	calibration?: { profile: string; method: string; mode: string; status: string; videoReady: boolean };
};
let config: HeadDisplayConfig = defaults;
let immersiveConfig: HeadImmersiveConfig = immersiveDefaults;

export const getHeadDisplayConfig = () => config;
export const getHeadImmersiveConfig = () => immersiveConfig;
export function setImmersiveImageScale(imageScale: number) {
	immersiveConfig = { ...immersiveConfig, imageScale };
}

export async function loadHeadDisplayConfig() {
	const [response, immersiveResponse] = await Promise.all([
		fetch("/api/head-display-config", { cache: "no-store" }),
		fetch("/api/head-immersive-config", { cache: "no-store" }),
	]);
	if (!response.ok) throw new Error("读取机器人头部显示配置失败，请检查 config/head-display.json。");
	if (!immersiveResponse.ok) throw new Error("读取沉浸显示配置失败，请检查 config/head-immersive.json。");
	config = await response.json();
	immersiveConfig = await immersiveResponse.json();
	return config;
}
