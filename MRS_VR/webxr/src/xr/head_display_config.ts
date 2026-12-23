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

// The N11 normal entry uses F2. F1/F0 are explicit comparison routes only.
export type ArmPoseMode = "F0" | "F1" | "F2";
let armPoseMode: ArmPoseMode = "F0";
let runtimeModelId: string | null = null;
export const getArmPoseMode = () => armPoseMode;
export const getRuntimeModelId = () => runtimeModelId;
export async function loadArmPoseMode() {
    const requested = new URLSearchParams(window.location.search).get("arm_pose");
    runtimeModelId = null;
    armPoseMode = immersiveConfig.calibration?.profile === "N11"
        ? (requested === "F0" || requested === "F1" ? requested : "F2")
        : "F0";
    if (armPoseMode === "F2") {
        try {
            const response = await fetch("/api/vr-f2-model", {cache: "no-store"});
            const manifest = await response.json();
            if (!response.ok || manifest.ready !== true || manifest.base_spacing_mm !== 150
                || typeof manifest.model_id !== "string" || !/^[a-f0-9]{64}$/.test(manifest.model_id)) {
                throw new Error(manifest.detail || "Runtime URDF export missing");
            }
            const checks = await Promise.all(["robot", "gripper"].map(part =>
                fetch(`/api/vr-f2-model/${manifest.model_id}/openflex-${part}-immersive.glb`,
                    {method: "HEAD", cache: "no-store"})));
            if (checks.some(response => !response.ok ||
                !response.headers.get("content-type")?.includes("model/gltf-binary"))) {
                throw new Error("F2 GLB pair unavailable");
            }
            runtimeModelId = manifest.model_id;
        } catch (error) {
            // Preserve the working TF visual route, never the old narrow layout.
            console.warn("[MRS_VR] F2 unavailable; using F1 at 150 mm. Run scripts/prepare-vr-f2-models.sh.", error);
            armPoseMode = "F1";
        }
    }
    return {mode: armPoseMode, modelId: runtimeModelId};
}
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
