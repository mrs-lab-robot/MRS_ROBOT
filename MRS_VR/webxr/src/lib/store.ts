import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import { canChangePoseMode } from "../xr/openflex_input";
import type { RobotFeedbackDisplay } from "../xr/robot_feedback";
import type { CollectionState } from "../xr/collection";
import { defaultHeadDisplay, type HeadDisplayPatch, type HeadDisplaySettings } from "../xr/fisheye_config";

export type CameraConfig = Record<string, boolean>;

export type TeleopSettings = {
	speed: number;
	turnSpeed: number;
	precisionMode: boolean;
};

export type AdvancedSettings = {
	updateRate: number;
	logLevel: "info" | "warn" | "error";
};

export type RobotSettings = {
	robotVisible: boolean;
	showAxes: boolean;
	spawnDistance: number;
	spawnHeight: number;
	distanceGrabEnabled: boolean;
};

export type TeleopTelemetry = {
	fps: number;
	latencyMs: number;
};

export type ConnectionStatus = "connected" | "disconnected" | "connecting";

export type TeleopLifecycle =
	| "disconnected"
	| "connecting"
	| "connected"
	| "loading_robot"
	| "ready"
	| "reconnecting"
	| "error";

export type AppState = {
	collection: CollectionState;
	collectionPending: boolean;
	collectionError: string;
	poseMode: "gripper" | "hand";
	gripValues: { left: number; right: number };
	cameraConfig: CameraConfig;
	headDisplay: HeadDisplaySettings;
	headVideoPreprojected: boolean;
	availableCameras: string[];
	teleopSettings: TeleopSettings;
	advancedSettings: AdvancedSettings;
	robotSettings: RobotSettings;
	robotFeedback: RobotFeedbackDisplay;
	robotResetTrigger: number;
	teleopTelemetry: TeleopTelemetry;
	connectionStatus: ConnectionStatus;
	teleopLifecycle: TeleopLifecycle;
	teleopEngaged: boolean;
	teleopPaused: boolean;
	teleopResumePending: boolean;
	workspaceHidden: boolean;
	videoStatus: string;
	connectionError: string;
	getCameraEnabled: (key: string) => boolean;
	setCameraEnabled: (key: string, enabled: boolean) => void;
	setHeadDisplay: (settings: HeadDisplayPatch) => void;
	toggleAllCameras: (enabled: boolean) => void;
	setAvailableCameras: (keys: string[]) => void;
	setTeleopSettings: (settings: Partial<TeleopSettings>) => void;
	setAdvancedSettings: (settings: Partial<AdvancedSettings>) => void;
	setRobotSettings: (settings: Partial<RobotSettings>) => void;
	setRobotResetTrigger: (trigger: number) => void;
	setTeleopTelemetry: (telemetry: TeleopTelemetry) => void;
	setConnectionStatus: (status: ConnectionStatus) => void;
	setTeleopLifecycle: (status: TeleopLifecycle) => void;
	setTeleopEngaged: (engaged: boolean) => void;
	setTeleopPaused: (paused: boolean) => void;
	setWorkspaceHidden: (hidden: boolean) => void;
	setVideoStatus: (status: string) => void;
	setConnectionError: (error: string) => void;
	setGripValues: (left: number, right: number) => void;
	setPoseMode: (mode: "gripper" | "hand") => boolean;
};

const defaultTeleopSettings: TeleopSettings = {
	speed: 0.3,
	turnSpeed: 0.3,
	precisionMode: false,
};

const defaultAdvancedSettings: AdvancedSettings = {
	updateRate: 90,
	logLevel: "info",
};

const defaultRobotSettings: RobotSettings = {
	robotVisible: true,
	showAxes: false,
	spawnDistance: 1.0,
	spawnHeight: -0.3,
	distanceGrabEnabled: false,
};

const defaultTeleopTelemetry: TeleopTelemetry = {
	fps: 0,
	latencyMs: 0,
};

export const useAppStore = create<AppState>()(
	persist(
		(set, get) => ({
			collection: {
				phase: "offline", revision: "", saved: 0, current: 0, total: 0,
				elapsed_s: 0, duration_s: 0, actions: [], message: "请在桌面准备 VR 采集",
			},
			collectionPending: false,
			collectionError: "",
			poseMode: "gripper",
			gripValues: { left: 0, right: 0 },
			cameraConfig: { head: true, wrist_left: true, wrist_right: true },
			headDisplay: defaultHeadDisplay,
			headVideoPreprojected: false,
			availableCameras: [],
			teleopSettings: defaultTeleopSettings,
			advancedSettings: defaultAdvancedSettings,
			robotSettings: defaultRobotSettings,
			robotFeedback: { status: "waiting", tracked: 0, total: 0 },
			robotResetTrigger: 0,
			teleopTelemetry: defaultTeleopTelemetry,
			connectionStatus: "disconnected",
			teleopLifecycle: "disconnected",
			teleopEngaged: false,
			teleopPaused: false,
			teleopResumePending: false,
			workspaceHidden: false,
			videoStatus: "",
			connectionError: "",
			getCameraEnabled: (key) => get().cameraConfig[key] !== false,
			setCameraEnabled: (key, enabled) => {
				set((state) => ({
					cameraConfig: { ...state.cameraConfig, [key]: enabled },
				}));
			},
			setHeadDisplay: (settings) => {
				set((state) => ({ headDisplay: {
					...state.headDisplay, ...settings,
					left: { ...state.headDisplay.left, ...settings.left },
					right: { ...state.headDisplay.right, ...settings.right },
				} }));
			},
			toggleAllCameras: (enabled) => {
				const { availableCameras } = get();
				const newConfig: CameraConfig = {};
				for (const key of availableCameras) {
					newConfig[key] = enabled;
				}
				set({ cameraConfig: newConfig });
			},
			setAvailableCameras: (keys) => {
				set({ availableCameras: keys });
			},
			setTeleopSettings: (settings) => {
				set((state) => ({
					teleopSettings: { ...state.teleopSettings, ...settings },
				}));
			},
			setAdvancedSettings: (settings) => {
				set((state) => ({
					advancedSettings: { ...state.advancedSettings, ...settings },
				}));
			},
			setRobotSettings: (settings) => {
				set((state) => ({
					robotSettings: { ...state.robotSettings, ...settings },
				}));
			},
			setRobotResetTrigger: (trigger) => {
				set({ robotResetTrigger: trigger });
			},
			setTeleopTelemetry: (telemetry) => {
				const previous = get().teleopTelemetry;
				if (previous.fps === telemetry.fps && Math.abs(previous.latencyMs - telemetry.latencyMs) < 0.1) return;
				set({ teleopTelemetry: telemetry });
			},
			setConnectionStatus: (status) => {
				set({ connectionStatus: status });
			},
			setTeleopLifecycle: (status) => {
				set({ teleopLifecycle: status });
			},
			setTeleopEngaged: (engaged) => {
				if (get().teleopEngaged === engaged) return;
				set({ teleopEngaged: engaged });
			},
			setTeleopPaused: (paused) => {
				if (!paused && get().workspaceHidden) return;
				set({ teleopPaused: paused, teleopResumePending: !paused, teleopEngaged: false });
			},
			setWorkspaceHidden: (hidden) => {
				set(hidden ? { workspaceHidden: true, teleopPaused: true, teleopResumePending: false, teleopEngaged: false } : { workspaceHidden: false });
			},
			setVideoStatus: (videoStatus) => set({ videoStatus }),
			setConnectionError: (connectionError) => set({ connectionError }),
			setGripValues: (left, right) => {
				const previous = get().gripValues;
				if (previous.left === left && previous.right === right) return;
				set({ gripValues: { left, right } });
			},
			setPoseMode: (mode) => {
				const { left, right } = get().gripValues;
				if (!canChangePoseMode(left, right)) return false;
				set({ poseMode: mode });
				return true;
			},
		}),
		{
			name: "mrs-vr-store",
			version: 1,
			merge: (persisted, current) => {
				const saved = persisted as Partial<AppState>;
				return { ...current, ...saved, headDisplay: { ...current.headDisplay,
					mode: saved.headDisplay?.mode === "immersive" ? "immersive" : "panel" } };
			},
			migrate: (persisted) => ({ ...(persisted as AppState), cameraConfig: { head: true, wrist_left: true, wrist_right: true } }),
			storage: createJSONStorage(() => {
				const preferencesStorage = localStorage;
				let lastValue: string | null = null;
				return {
					getItem: (name) => {
						lastValue = preferencesStorage.getItem(name);
						return lastValue;
					},
					setItem: (name, value) => {
						if (value === lastValue) return;
						preferencesStorage.setItem(name, value);
						lastValue = value;
					},
					removeItem: (name) => {
						preferencesStorage.removeItem(name);
						lastValue = null;
					},
				};
			}),
			partialize: (state) => ({
				cameraConfig: state.cameraConfig,
				headDisplay: { mode: state.headDisplay.mode },
				teleopSettings: state.teleopSettings,
				poseMode: state.poseMode,
				advancedSettings: state.advancedSettings,
				robotSettings: state.robotSettings,
			}),
		},
	),
);
