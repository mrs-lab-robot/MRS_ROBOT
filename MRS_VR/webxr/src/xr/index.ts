import { installXRProfile } from "./xr_profile";
import { startVideoDiagnostics, stopVideoDiagnostics } from "./video_diagnostics";
import {
	type AssetManifest,
	AssetType,
	type Camera,
	type Object3D,
	SessionMode,
	World,
} from "@iwsdk/core";
import { Container, Content, Image, Text } from "@pmndrs/uikit";
import * as horizonKit from "@pmndrs/uikit-horizon";
import {
	CheckIcon,
	LogInIcon,
	SettingsIcon,
	SignalIcon,
	SignalZeroIcon,
	VideoIcon,
	XIcon,
} from "@pmndrs/uikit-lucide";
import {
	BackSide,
	Euler,
	Mesh,
	MeshBasicMaterial,
	SphereGeometry,
} from "three";
import { useAppStore } from "../lib/store";
import { setCameraViewsConfig } from "./camera_views";
import { GlobalRefs } from "./global_refs";
import { PanelSystem } from "./panel";
import { WorkspacePanel, WorkspaceVideoSurface } from "./panels";
import { TeleopSystem } from "./teleop_system";
import { RobotVisualSystem } from "./robot_visuals";
import { activeVideoViews, VideoClient, type VideoView } from "./video";
import { loadHeadDisplayConfig, getHeadDisplayConfig, loadArmPoseMode } from "./head_display_config";
import { headWindowDimensions } from "./head_window";
import type { HeadDisplaySettings } from "./fisheye_config";


const assets: AssetManifest = {
	robotModel: {
		url: "./models/openflex-robot.glb",
		type: AssetType.GLTF,
		priority: "critical",
	},
	gripperModel: {
		url: "./models/openflex-gripper.glb",
		type: AssetType.GLTF,
		priority: "critical",
	},
	chimeSound: {
		url: "./audio/chime.mp3",
		type: AssetType.Audio,
		priority: "background",
	},
};

const placeRelative = (
	obj: Object3D,
	cam: Camera,
	x: number,
	y: number,
	z: number,
) => {
	const yaw = new Euler().setFromQuaternion(cam.quaternion, "YXZ").y;
	obj.position.copy(cam.position);
	obj.rotation.set(0, yaw, 0);
	obj.translateX(x);
	obj.translateY(y); // relative to eye level
	obj.translateZ(z);
};

export const initWorld = async (
	container: HTMLElement,
	initialPassthrough = true,
) => {
	const displayConfig = await loadHeadDisplayConfig();
	useAppStore.getState().setHeadDisplay(displayConfig.lens as Omit<HeadDisplaySettings, "mode">);
	const initialMode = initialPassthrough ? SessionMode.ImmersiveAR : SessionMode.ImmersiveVR;

	console.log(
		`[initWorld] Creating world with sessionMode: ${initialMode} (passthrough: ${initialPassthrough})`,
	);

	// Load a separate immersive model; never overwrite the panel-mode assets.
	const sessionAssets: AssetManifest = { ...assets };
	const {mode, modelId} = await loadArmPoseMode();
    const immersiveUrls = modelId
        ? [`/api/vr-f2-model/${modelId}/openflex-robot-immersive.glb`, `/api/vr-f2-model/${modelId}/openflex-gripper-immersive.glb`]
        : ["./models/openflex-robot-immersive.glb", "./models/openflex-gripper-immersive.glb"];
	const available = modelId ? [true, true] : await Promise.all(immersiveUrls.map(async url => {
		try {
			const response = await fetch(url, { method: "HEAD", cache: "no-store" });
			return response.ok && !(response.headers.get("content-type") ?? "").includes("text/html");
		} catch { return false; }
	}));
	GlobalRefs.immersiveL7rAssets = available.every(Boolean);
	if (GlobalRefs.immersiveL7rAssets) {
		sessionAssets.robotModelImmersive = { url: immersiveUrls[0], type: AssetType.GLTF, priority: "critical" };
		sessionAssets.gripperModelImmersive = { url: immersiveUrls[1], type: AssetType.GLTF, priority: "critical" };
		console.info("[MRS_VR] immersive-l7r-v1", mode, modelId, "panel assets unchanged");
	} else {
		console.warn("[MRS_VR] L7R immersive assets missing; using legacy model. Export and rebuild before L7R validation.");
	}
	const world = await World.create(container as HTMLDivElement, {
		assets: sessionAssets,
		xr: {
			sessionMode: initialMode,
			offer: "none",
			// Optional structured features; layers/local-floor are offered by default
			features: {
				handTracking: true,
				anchors: true,
				hitTest: false,
				planeDetection: false,
				meshDetection: false,
				layers: true,
			},
		},
		features: {
			locomotion: false,
			grabbing: false,
			physics: false,
			sceneUnderstanding: true,
			spatialUI: {
				preferredColorScheme: "light",
				kits: [
					{ ...horizonKit, Toggle: horizonKit.Toggle },
					{
						Container,
						Image,
						Text,
						Content,
						CheckIcon,
						LogInIcon,
						SettingsIcon,
						XIcon,
						VideoIcon,
						SignalIcon,
						SignalZeroIcon,
					},
				],
			},
		},
	});

	const { camera } = world;

	{
		const skyGeo = new SphereGeometry(100, 32, 32);
		const skyMat = new MeshBasicMaterial({
			color: 0x46515b,
			side: BackSide,
			depthWrite: false,
		});
		const sky = new Mesh(skyGeo, skyMat);
		const skyEntity = world.createTransformEntity();
		if (skyEntity.object3D) {
			skyEntity.object3D.name = "mrs-vr-background";
			skyEntity.object3D.visible = !initialPassthrough;
			skyEntity.object3D.add(sky);

		}
	}

	camera.position.set(0, 1, 0.5);
	const teleopPanel = new WorkspacePanel(world);
	GlobalRefs.teleopPanelRoot = teleopPanel;
	if (teleopPanel.entity.object3D) {
		const offsetY = useAppStore.getState().headDisplay.mode === "panel" ? getHeadDisplayConfig().layout.panelOffsetY : 0;
		placeRelative(teleopPanel.entity.object3D, camera, 0, offsetY, -headWindowDimensions().distance);
	}

	const cameraPanels = new Map(Array.from(teleopPanel.cameraFrames).filter(([key]) => key !== "head").map(([key, frame]) => {
		const width = getHeadDisplayConfig().layout.wristWidth;
		return [key, new WorkspaceVideoSurface(frame.object3D!, key, 0, -width * 40 / 1750, width - 0.012, width * 984 / 1750 - 0.012)];
	}));
	setCameraViewsConfig({
		head: { device: "main" },
		wrist_left: { device: "left" },
		wrist_right: { device: "right" },
	});
	useAppStore.getState().setAvailableCameras(["head", "wrist_left", "wrist_right"]);
	const videoClients = new Map<VideoView, VideoClient>();
	const syncVideoStreams = () => {
		const state = useAppStore.getState();
		const enabled = state.connectionStatus === "connected" ? activeVideoViews(state.cameraConfig) : [];
		for (const [view, key] of [["main", "head"], ["left", "wrist_left"], ["right", "wrist_right"]] as const) {
			const panel = cameraPanels.get(key);
			if (view !== "main") panel?.setImmersiveWrist(state.headDisplay.mode === "immersive");
			const client = videoClients.get(view);
			if (enabled.includes(view) && !client) {
				videoClients.set(view, new VideoClient(view, (canvas, layout, sourceTimestampUs) => {
					panel?.setVideoCanvas(canvas, layout);
					if (view === "main") {
						teleopPanel.setHeadVideo(canvas, layout, sourceTimestampUs);
						const preprojected = layout === "equirectangular_sbs";
						if (useAppStore.getState().headVideoPreprojected !== preprojected)
							useAppStore.setState({ headVideoPreprojected: preprojected });
					}
				},
					(message) => useAppStore.getState().setVideoStatus(message)));
			} else if (!enabled.includes(view)) {
				client?.close();
				videoClients.delete(view);
				panel?.setEnabled(false);
				if (view === "main") teleopPanel.clearHeadVideo();
			}
		}
	};
	let stopXRProfile: (() => void) | null = null;
	const unsubscribeVideo = useAppStore.subscribe((state, previous) => {
		if (state.cameraConfig !== previous.cameraConfig || state.connectionStatus !== previous.connectionStatus ||
			state.headDisplay.mode !== previous.headDisplay.mode) syncVideoStreams();
	});
	startVideoDiagnostics();
	syncVideoStreams();
	// biome-ignore lint/suspicious/noExplicitAny: XR world cleanup hook
	(world as any)._videoClients = { close: () => {
		unsubscribeVideo();
		stopVideoDiagnostics();
		stopXRProfile?.();
		for (const client of videoClients.values()) client.close();
		videoClients.clear();
		for (const panel of cameraPanels.values()) panel.dispose();
		teleopPanel.dispose();
		GlobalRefs.teleopPanelRoot = null;
	} };
	world.registerSystem(PanelSystem);
	world.registerSystem(TeleopSystem);
	world.registerSystem(RobotVisualSystem);
	stopXRProfile = installXRProfile(world, new Map<object | undefined, string>([
		[world.getSystem(PanelSystem), "PanelSystem"],
		[world.getSystem(TeleopSystem), "TeleopSystem"],
		[world.getSystem(RobotVisualSystem), "RobotVisualSystem"],
	]));
	return world;
};
