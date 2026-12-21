import { holdVideoTextures } from "./xr_profile";
import { submitVideoFrame } from "./video_diagnostics";
import {
	createComponent,
	createSystem,
	DistanceGrabbable,
	eq,
	Hovered,
	Interactable,
	MovementMode,
	PanelDocument,
	PanelUI,
	Types,
	type UIKitDocument,
	Visibility,
	type World,
} from "@iwsdk/core";

export type Entity = ReturnType<World["createTransformEntity"]>;

import {
	BoxGeometry,
	Box3,
	CanvasTexture,
	DoubleSide,
	Euler,
	LinearFilter,
	Matrix4,
	type Material,
	Mesh,
	MeshBasicMaterial,
	type Object3D,
	PlaneGeometry,
	Quaternion,
	SRGBColorSpace,
	Vector3,
	VideoTexture,
} from "three";
import { useAppStore } from "../lib/store";
import { GlobalRefs } from "./global_refs";
import type { VideoLayout } from "./video";
import { FisheyeBackground } from "./fisheye_background";
import { headWindowDimensions, sidePanelHeight } from "./head_window";
import { getHeadDisplayConfig, getHeadImmersiveConfig } from "./head_display_config";
import { ImmersiveBackground } from "./immersive_background";
import { alignment } from "./model_alignment";
import { shouldShowWristWindow } from "./wrist_visibility";

const DOCK_SCALE = 4;

type MaterialWithMap = Material & {
	map?: { dispose: () => void };
};

export const CameraPanelInfo = createComponent("CameraPanelInfo", {
	label: { type: Types.String, default: "" },
});

export const PanelHandle = createComponent("PanelHandle", {
	originalPosZ: { type: Types.Float32, default: 0 },
	originalScaleX: { type: Types.Float32, default: 1 },
	originalScaleY: { type: Types.Float32, default: 1 },
	originalScaleZ: { type: Types.Float32, default: 1 },
	originalColorR: { type: Types.Float32, default: 1 },
	originalColorG: { type: Types.Float32, default: 1 },
	originalColorB: { type: Types.Float32, default: 1 },
	visualState: { type: Types.Boolean, default: false },
	cooldown: { type: Types.Float32, default: 0 },
	panelEntityId: { type: Types.Float32, default: -1 },
	panelOffsetY: { type: Types.Float32, default: 0 },
});

function curvedPlane(width: number, height: number, radius = headWindowDimensions().curveRadius) {
	const geometry = new PlaneGeometry(width, height, 48, 1);
	const positions = geometry.attributes.position;
	for (let index = 0; index < positions.count; index++) {
		const angle = positions.getX(index) / radius;
		positions.setXYZ(index, radius * Math.sin(angle), positions.getY(index), radius * (1 - Math.cos(angle)));
	}
	geometry.computeVertexNormals();
	return geometry;
}

export class WorkspacePanel {
	public entity: Entity;
	public panelEntity: Entity;
	public cameraGroup: Entity;
	public robotPanel: Entity;
	public statusPanel: Entity;
	public dockPanel: Entity;
	public exposurePanel: Entity;
	public alignmentPanel: Entity;
	private exposureOpen = false;
	private dockNeedsLayout = true;
	public cameraFrames = new Map<string, Entity>();
	public mode: "manual" | "follow" = "manual";
	private panelVideoDistance = headWindowDimensions().distance;
	private immersiveVideoDistance = headWindowDimensions().distance;
	private wasImmersive = false;
	private wristPanelPoses = new Map<string, { position: Vector3; orientation: Quaternion; scale: Vector3 }>();
	private panelPose: { position: Vector3; orientation: Quaternion; session: XRSession | null } | null = null;
	public interactionPointers = new Set<string>();
	public dragging = false;
	private positionedSession: XRSession | null = null;
	private position = new Vector3();
	private orientation = new Quaternion();
	private parentOrientation = new Quaternion();
	private wristOffset = new Vector3(0, 0.15, -0.05);
	private angles = new Euler(0, 0, 0, "YXZ");
	private target = new Vector3();
	private sideViewer = new Vector3();
	private robotBounds = new Box3();
	private partBounds = new Box3();
	private stageInverse = new Matrix4();
	private partTransform = new Matrix4();
	private cameraBackgrounds: Mesh<PlaneGeometry, MeshBasicMaterial>[] = [];
	private dockPosition = new Vector3();
	private statusCanvas = document.createElement("canvas");
	private statusTexture: CanvasTexture;
	private lastStatus = "";
	private fisheye: FisheyeBackground;
	private immersiveHead: ImmersiveBackground;

	get immersiveRegistrationWorldMatrix(): Matrix4 | undefined { return this.immersiveHead.registrationWorldMatrix; }
	get immersiveRegistrationVideoReady(): boolean { return this.immersiveHead.registrationVideoReady; }
	get immersiveRegistrationTimestampUs(): number | undefined { return this.immersiveHead.registrationSourceTimestampUs; }

	get videoDistance() {
		return useAppStore.getState().headDisplay.mode === "immersive" ? this.immersiveVideoDistance : this.panelVideoDistance;
	}

	set videoDistance(distance: number) {
		if (useAppStore.getState().headDisplay.mode === "immersive") this.immersiveVideoDistance = distance;
		else this.panelVideoDistance = distance;
	}

	constructor(private world: World) {
		this.entity = world.createTransformEntity();
		this.entity.object3D!.name = "openflex-workspace-panel";
		this.fisheye = new FisheyeBackground(this.entity.object3D!);
		this.immersiveHead = new ImmersiveBackground(world.createTransformEntity().object3D!);
		this.cameraGroup = world.createTransformEntity();
		this.cameraGroup.object3D!.name = "openflex-camera-group";
		this.entity.object3D!.add(this.cameraGroup.object3D!);
		const layout = getHeadDisplayConfig().layout;
		const sideHeight = sidePanelHeight();
		this.panelEntity = this.createPanel("console", "teleop", sideHeight * 600 / 1120, sideHeight, 0, 0);
		this.robotPanel = world.createTransformEntity();
		this.robotPanel.object3D!.name = "openflex-robot-stage";
		this.entity.object3D!.add(this.robotPanel.object3D!);
		this.statusPanel = world.createTransformEntity();
		this.statusPanel.object3D!.name = "openflex-panel-status";
		this.entity.object3D!.add(this.statusPanel.object3D!);
		this.dockPanel = this.createPanel("dock", "dock", 0.75, 0.09, 0, -1.18);
		this.dockPanel.object3D!.scale.setScalar(DOCK_SCALE);
		this.exposurePanel = world.createTransformEntity().addComponent(Interactable).addComponent(PanelUI, {
			config: "./ui/exposure.json", maxWidth: 0.75, maxHeight: 1.4,
		});
		this.exposurePanel.object3D!.name = "openflex-panel-exposure";
		this.exposurePanel.object3D!.visible = false;
		this.exposurePanel.object3D!.pointerEvents = "none";
		this.exposurePanel.object3D!.intersectChildren = false;
		this.alignmentPanel = world.createTransformEntity().addComponent(Interactable).addComponent(PanelUI, {
			config: "./ui/model-alignment.json", maxWidth: 0.67, maxHeight: 0.85,
		});
		this.alignmentPanel.object3D!.name = "openflex-panel-alignment";
		this.alignmentPanel.object3D!.visible = false;
		this.alignmentPanel.object3D!.pointerEvents = "none";
		this.alignmentPanel.object3D!.intersectChildren = false;
		this.statusCanvas.width = 1750;
		this.statusCanvas.height = 200;
		this.statusTexture = new CanvasTexture(this.statusCanvas);
		this.statusTexture.colorSpace = SRGBColorSpace;
		const statusBackground = new Mesh(curvedPlane(1.95, 0.22), new MeshBasicMaterial({ map: this.statusTexture, transparent: true }));
		statusBackground.name = "status-curved-background";
		statusBackground.position.z = -0.006;
		statusBackground.pointerEvents = "none";
		this.statusPanel.object3D!.add(statusBackground);
		this.cameraBackgrounds.push(statusBackground);
		for (const [key, width] of [["head", headWindowDimensions().width], ["wrist_left", layout.wristWidth], ["wrist_right", layout.wristWidth]] as const) {
			const panel = this.createPanel(key, "camera", width, width * 1064 / 1750, 0, 0);
			this.cameraGroup.object3D!.add(panel.object3D!);
			this.cameraFrames.set(key, panel);
			const background = new Mesh(new PlaneGeometry(width, width * 1064 / 1750), new MeshBasicMaterial({ color: 0x27323a }));
			background.name = `camera-background-${key}`;
			background.position.z = -0.006;
			background.pointerEvents = "none";
			panel.object3D!.add(background);
			this.cameraBackgrounds.push(background);
		}
		this.resetLayout();
	}

	setHeadVideo(canvas: HTMLCanvasElement, layout: VideoLayout, sourceTimestampUs?: number) {
		this.fisheye.setFrame(canvas, layout);
		this.immersiveHead.setFrame(canvas, layout, sourceTimestampUs);
	}

	clearHeadVideo() {
		this.fisheye.clear();
		this.immersiveHead.clear();
	}

	setStatus(rows: string[][], progress: number, connected: boolean, paused: boolean) {
		const signature = JSON.stringify([rows, progress, connected, paused]);
		if (signature === this.lastStatus) return;
		this.lastStatus = signature;
		const context = this.statusCanvas.getContext("2d")!;
		context.clearRect(0, 0, 1750, 200);
		context.fillStyle = "#34414b";
		context.beginPath();
		context.roundRect(0, 0, 1750, 200, 22);
		context.fill();
		context.textAlign = "center";
		context.textBaseline = "middle";
		rows.forEach((row, rowIndex) => row.forEach((text, column) => {
			context.font = `${rowIndex === 0 ? 29 : 33}px sans-serif`;
			context.fillStyle = rowIndex === 0 && column === 0 ? connected ? "#b6cdbf" : "#e0b695" : rowIndex === 0 && column === 2 && paused ? "#e9b995" : "#e3ebee";
			context.fillText(text, 35 + (column + 0.5) * 1680 / row.length, rowIndex === 0 ? 48 : 119, 1680 / row.length - 20);
		}));
		context.fillStyle = "#4a5964";
		context.fillRect(35, 174, 1680, 7);
		context.fillStyle = "#b6cdbf";
		context.fillRect(35, 174, 1680 * Math.max(0, Math.min(1, progress)), 7);
		this.statusTexture.needsUpdate = true;
	}

	private createPanel(name: string, config: string, width: number, height: number, x: number, y: number) {
		const panel = this.world.createTransformEntity().addComponent(Interactable).addComponent(PanelUI, {
			config: `./ui/${config}.json`, maxWidth: width, maxHeight: height,
		});
		panel.object3D!.name = `openflex-panel-${name}`;
if (name !== "console" && name !== "dock") {
			panel.object3D!.pointerEvents = "none";
			panel.object3D!.intersectChildren = false;
		}
		panel.object3D!.position.set(x, y, 0);
		this.entity.object3D!.add(panel.object3D!);
		return panel;
	}

	resetLayout() {
		const window = headWindowDimensions(), layout = getHeadDisplayConfig().layout;
		const wristHeight = layout.wristWidth * 1064 / 1750;
		const wristY = window.offsetY - window.height / 2 - layout.wristTopGap - wristHeight / 2;
		this.cameraGroup.object3D!.position.set(0, 0, 0);
		this.cameraGroup.object3D!.quaternion.identity();
		this.videoDistance = window.distance;
		this.layoutSidePanels();
		this.statusPanel.object3D!.position.set(0, window.offsetY + window.height / 2 + layout.statusGap, 0);
		this.dockPanel.object3D!.position.set(0, wristY - wristHeight / 2 - layout.dockGap - 0.045 * DOCK_SCALE, 0);
		for (const [key, panel] of this.cameraFrames) {
			const x = key === "head" ? 0 : (key === "wrist_left" ? -1 : 1) * (layout.wristWidth + layout.wristGap) / 2;
			panel.object3D!.position.set(x, key === "head" ? window.offsetY : wristY, 0);
			panel.object3D!.quaternion.identity();
		}
	}

	private layoutSidePanels() {
		const window = headWindowDimensions(), layout = getHeadDisplayConfig().layout;
		this.world.player.head.getWorldPosition(this.sideViewer);
		this.entity.object3D!.worldToLocal(this.sideViewer);
		// Align the side panels with the current flat head-screen edges.
		const edgeX = (window.width + 0.024) / 2;
		const depth = Math.max(this.sideViewer.z, 0.05);
		const left = -edgeX - layout.sideGap, right = edgeX + layout.sideGap;
		// Include the live model's width and depth so articulated parts stay left of the frame.
		const stage = this.robotPanel.object3D!;
		stage.updateWorldMatrix(true, true);
		this.stageInverse.copy(stage.matrixWorld).invert();
		this.robotBounds.makeEmpty();
		stage.traverse((object) => {
			if (!(object instanceof Mesh)) return;
			if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
			if (object.geometry.boundingBox) this.robotBounds.union(this.partBounds.copy(object.geometry.boundingBox)
				.applyMatrix4(this.partTransform.multiplyMatrices(this.stageInverse, object.matrixWorld)));
		});
		const robotRadius = this.robotBounds.isEmpty() ? layout.robotWidth / 2 : Math.max(layout.robotWidth / 2,
			Math.hypot(Math.max(Math.abs(this.robotBounds.min.x), Math.abs(this.robotBounds.max.x)),
				Math.max(Math.abs(this.robotBounds.min.z), Math.abs(this.robotBounds.max.z))));
		const height = sidePanelHeight();
		const clearance = (edge: number, radius: number) => radius * Math.hypot(1, (edge - this.sideViewer.x) / depth);
		this.panelEntity.object3D!.position.set(right + clearance(right, height * 600 / 1120 / 2), window.offsetY, 0);
		stage.position.set(left - clearance(left, robotRadius), window.offsetY - height / 2 - 0.05, 0);
	}

	setVideoDistance(distance: number) {
		const config = headWindowDimensions();
		const snapped = config.distanceMin + Math.round((distance - config.distanceMin) / config.distanceStep) * config.distanceStep;
		const next = Math.max(config.distanceMin, Math.min(config.distanceMax, snapped));
		const root = this.entity.object3D!;
		this.target.set(0, 0, this.videoDistance - next).applyQuaternion(root.quaternion);
		root.position.add(this.target);
		this.videoDistance = next;
		this.layoutSidePanels();
	}

	measureVideoDistance() {
		this.world.player.head.getWorldPosition(this.target);
		return this.entity.object3D!.worldToLocal(this.target).z;
	}

	private readHead() {
		const head = this.world.player.head;
		head.getWorldPosition(this.position);
		head.getWorldQuaternion(this.orientation);
		this.angles.setFromQuaternion(this.orientation, "YXZ");
		// A downward-looking startup pose must not lower the whole workspace.
		this.angles.set(0, this.angles.y, 0, "YXZ");
		this.orientation.setFromEuler(this.angles);
		this.position.add(this.target.set(0, 0, -this.videoDistance).applyQuaternion(this.orientation));
		if (useAppStore.getState().headDisplay.mode === "panel")
			this.position.y += getHeadDisplayConfig().layout.panelOffsetY;
		const parent = this.entity.object3D!.parent;
		if (parent) {
			parent.worldToLocal(this.position);
			this.orientation.premultiply(parent.getWorldQuaternion(new Quaternion()).invert());
		}
	}

	recenter() {
		this.dockNeedsLayout = true;
		// Workspace positioning must not recapture the immersive direction anchor.
		const head = this.world.player?.head;
		const root = this.entity.object3D;
		if (!head || !root) return;
		this.readHead();
		root.position.copy(this.position);
		root.quaternion.copy(this.orientation);
		this.facePanels();
	}

	setExposurePanelOpen(open: boolean) {
		if (open && !this.exposureOpen) {
			const head = this.world.player.head, panel = this.exposurePanel.object3D!;
			head.getWorldPosition(this.position);
			head.getWorldQuaternion(this.orientation);
			panel.position.copy(this.position).add(this.target.set(0, 0, -1.6).applyQuaternion(this.orientation));
			panel.quaternion.copy(this.orientation);
			if (panel.parent) {
				panel.parent.worldToLocal(panel.position);
				panel.quaternion.premultiply(panel.parent.getWorldQuaternion(this.parentOrientation).invert());
			}
		}
		this.exposureOpen = open;
	}

	placeAlignmentPanel() {
		const head = this.world.player.head, panel = this.alignmentPanel.object3D!;
		head.getWorldPosition(this.position);
		head.getWorldQuaternion(this.orientation);
		// Place at eye level even when the viewer looks down to select the dock.
		this.angles.setFromQuaternion(this.orientation, "YXZ");
		this.angles.set(0, this.angles.y, 0, "YXZ");
		this.orientation.setFromEuler(this.angles);
		panel.position.copy(this.position).add(this.target.set(0, 0.12, -1.4).applyQuaternion(this.orientation));
		panel.quaternion.copy(this.orientation);
		if (panel.parent) {
			panel.parent.worldToLocal(panel.position);
			panel.quaternion.premultiply(panel.parent.getWorldQuaternion(this.parentOrientation).invert());
		}
	}

	private facePanels() {
		this.world.player.head.getWorldPosition(this.target);
		const console = this.panelEntity.object3D!;
		const headHeight = this.target.y;
		this.target.y = console.getWorldPosition(this.position).y;
		console.lookAt(this.target);
		this.target.y = headHeight;
		this.statusPanel.object3D!.lookAt(this.target);
		this.dockPanel.object3D!.lookAt(this.target);
		const stage = this.robotPanel.object3D!;
		this.target.y = stage.getWorldPosition(this.position).y;
		stage.lookAt(this.target);
	}

	private layoutImmersiveDock() {
		const views = this.world.renderer.xr.isPresenting
			? this.world.renderer.xr.getCamera().cameras : [this.world.camera];
		if (views.length === 0) return;
		// The toolbar follows the viewport edge; wrist windows use controller poses.
		for (const [panel, bottom, height, depthMargin] of [
			[this.dockPanel.object3D!, -0.985, 0.09, 0.02],
		] as const) {
			const depth = this.videoDistance - panel.position.z;
			let low = -Infinity;
			for (const view of views) {
				const p = view.projectionMatrix.elements;
				low = Math.max(low, (bottom + p[9]) * (depth - depthMargin) / p[5]);
			}
			panel.scale.setScalar(DOCK_SCALE);
			panel.position.y = low + height * DOCK_SCALE / 2;
		}
	}

	private updateWristWindows(session: XRSession, frame: XRFrame, space: XRReferenceSpace, immersive: boolean) {
		const input = this.world.input;
		for (const side of ["left", "right"] as const) {
			const key = `wrist_${side}`;
			const panel = this.cameraFrames.get(key)!.object3D!;
			const gamepad = input.gamepads[side];
			const source = gamepad?.inputSource;
			// Only display a side whose existing Grip control state is active.
			// Keep input sampling, command transmission, and video transport unchanged.
			const tracked = Boolean(source && source.handedness === side && source.gripSpace &&
				Array.from(session.inputSources).includes(source) &&
				frame.getPose(source.targetRaySpace, space) && frame.getPose(source.gripSpace, space) &&
				!input.isPrimary("hand", side));
			if (!shouldShowWristWindow(useAppStore.getState(), side, tracked)) continue;
			if (!immersive) {
				panel.visible = true;
				continue;
			}
			const controller = input.isPrimary("controller", side)
				? this.world.player.gripSpaces[side] : this.world.player.secondaryGripSpaces[side];
			controller.getWorldPosition(this.position);
			// Position follows the controller, while the offset stays in world axes.
			this.target.copy(this.position).add(this.wristOffset);
			panel.parent!.worldToLocal(this.target);
			panel.position.copy(this.target);
			// Face the observer; controller roll and the old 30-degree tilt are not inherited.
			this.world.player.head.getWorldPosition(this.target);
			panel.lookAt(this.target);
			panel.visible = true;
		}
	}

	dispose() {
		this.fisheye.dispose();
		this.immersiveHead.dispose();
		this.statusTexture.dispose();
		for (const background of this.cameraBackgrounds) {
			background.geometry.dispose();
			background.material.dispose();
		}
	}

	update(delta: number) {
		const state = useAppStore.getState();
		const hidden = state.workspaceHidden;
		const immersive = state.headDisplay.mode === "immersive";
		const interacting = this.interactionPointers.size > 0 || (immersive &&
			(this.world.input.multiPointers.left.getRayBusy() || this.world.input.multiPointers.right.getRayBusy()));
		const session = this.world.renderer.xr.getSession();
		if (immersive !== this.wasImmersive) {
			const root = this.entity.object3D!;
			if (immersive) {
				this.panelPose = { position: root.position.clone(), orientation: root.quaternion.clone(), session };
				for (const key of ["wrist_left", "wrist_right"]) {
					const panel = this.cameraFrames.get(key)!.object3D!;
					this.wristPanelPoses.set(key, { position: panel.position.clone(), orientation: panel.quaternion.clone(), scale: panel.scale.clone() });
				}
				this.recenter();
				for (const key of ["wrist_left", "wrist_right"])
					if (state.cameraConfig[key] === false) state.setCameraEnabled(key, true);
			} else {
				if (this.panelPose?.session === session) {
					root.position.copy(this.panelPose.position);
					root.quaternion.copy(this.panelPose.orientation);
				} else this.recenter();
				this.panelPose = null;
				for (const [key, pose] of this.wristPanelPoses) {
					const panel = this.cameraFrames.get(key)!.object3D!;
					panel.position.copy(pose.position);
					panel.quaternion.copy(pose.orientation);
					panel.scale.copy(pose.scale);
				}
				this.wristPanelPoses.clear();
			}
			for (const key of ["wrist_left", "wrist_right"]) {
				const panel = this.cameraFrames.get(key)!.object3D!;
				const background = panel.getObjectByName(`camera-background-${key}`) as Mesh<PlaneGeometry, MeshBasicMaterial>;
				const width = getHeadDisplayConfig().layout.wristWidth;
				const { wristPanels } = getHeadImmersiveConfig();
				const height = width * (immersive ? wristPanels.sourceHeight / wristPanels.sourceWidth : 1064 / 1750);
				background.geometry.dispose();
				background.geometry = new PlaneGeometry(width, height);
				// Composite the wrist window after the robot, even when their geometry overlaps.
				background.renderOrder = immersive ? 1000 : 0;
				background.material.depthTest = !immersive;
				background.material.depthWrite = !immersive;
				background.material.transparent = immersive;
				background.material.needsUpdate = true;
				if (immersive) panel.scale.multiplyScalar(wristPanels.sizeScale);
			}
			this.wasImmersive = immersive;
			this.layoutSidePanels();
		}
		if (!immersive) {
			const window = headWindowDimensions(), layout = getHeadDisplayConfig().layout;
			this.statusPanel.object3D!.position.y = window.offsetY + window.height / 2 + layout.statusGap;
			const wristY = window.offsetY - window.height / 2 - layout.wristTopGap - layout.wristWidth * 1064 / 1750 / 2;
			for (const key of ["wrist_left", "wrist_right"])
				this.cameraFrames.get(key)!.object3D!.position.y = wristY;
		}
		this.fisheye.update(state.headDisplay,
			immersive || hidden || state.cameraConfig.head === false || state.connectionStatus !== "connected",
			this.world.renderer.xr.isPresenting);
		const frame = this.world.renderer.xr.getFrame();
		const space = this.world.renderer.xr.getReferenceSpace();
		const immersiveTracking = Boolean(!document.hidden && session?.visibilityState === "visible" &&
			frame?.session === session && space && frame.getViewerPose(space));
		// Only a new session or entry into immersive mode may capture yaw.
		// Ordinary workspace movement, hide/show, and free look do not.
		if (immersive && immersiveTracking && this.positionedSession !== session) this.immersiveHead.recenter();
		this.immersiveHead.update(this.world.player.head, state.headDisplay, immersive,
			hidden || state.cameraConfig.head === false || state.connectionStatus !== "connected",
			this.world.renderer.xr.isPresenting, immersiveTracking);
		this.cameraFrames.get("head")!.object3D!.visible = false;
		this.cameraGroup.object3D!.visible = !hidden;
		// Fail closed on release, tracking loss, pause, disconnect or hidden workspace.
		// Both eyes, the video, label and background inherit this panel visibility.
		for (const key of ["wrist_left", "wrist_right"])
			this.cameraFrames.get(key)!.object3D!.visible = false;
		for (const entity of [this.panelEntity, this.statusPanel, this.robotPanel]) {
			const object = entity.object3D!;
			object.visible = !hidden && !immersive;
			const interactive = entity === this.panelEntity && object.visible;
			object.pointerEvents = interactive ? "auto" : "none";
			object.intersectChildren = interactive;
		}
		const alignmentVisible = alignment.open && immersive && !hidden;
		this.alignmentPanel.object3D!.visible = alignmentVisible;
		this.alignmentPanel.object3D!.pointerEvents = alignmentVisible ? "auto" : "none";
		this.alignmentPanel.object3D!.intersectChildren = alignmentVisible;
		const exposureVisible = this.exposureOpen && immersive && !hidden && !alignment.open;
		this.exposurePanel.object3D!.visible = exposureVisible;
		this.exposurePanel.object3D!.pointerEvents = exposureVisible ? "auto" : "none";
		this.exposurePanel.object3D!.intersectChildren = exposureVisible;
		if (!session) {
			this.positionedSession = null;
			this.interactionPointers.clear();
		}
		if (!session || !frame || !space || !frame.getViewerPose(space)) return;
		if (hidden && !this.dragging && !interacting) {
			this.world.player.head.getWorldPosition(this.dockPosition);
			this.world.player.head.getWorldQuaternion(this.orientation);
			this.dockPosition.add(this.target.set(0, -0.35, -1.1).applyQuaternion(this.orientation));
			this.entity.object3D!.worldToLocal(this.dockPosition);
			this.dockPanel.object3D!.position.copy(this.dockPosition);
		} else if (!hidden && !immersive) {
			const window = headWindowDimensions(), layout = getHeadDisplayConfig().layout;
			this.dockPanel.object3D!.position.set(0, window.offsetY - window.height / 2 - layout.wristTopGap - layout.wristWidth * 1064 / 1750 - layout.dockGap - 0.045 * DOCK_SCALE, 0);
		}
		const positionDock = immersive && !hidden && (!interacting || this.dockNeedsLayout);
		if (positionDock) {
			this.layoutImmersiveDock();
			this.dockNeedsLayout = false;
		}
		else if (!immersive && !hidden) this.dockPanel.object3D!.scale.setScalar(DOCK_SCALE);
		if (this.positionedSession !== session) this.recenter();
		else if (!hidden && this.mode === "follow" && !this.dragging && !interacting) {
			this.readHead();
			const root = this.entity.object3D!;
			const blend = 1 - Math.exp(-delta * 10);
			root.position.lerp(this.position, blend);
			root.quaternion.slerp(this.orientation, blend);
		}
		if (!immersive) this.layoutSidePanels();
		if (!this.dragging && (!interacting || positionDock)) this.facePanels();
		if (immersiveTracking)
			this.updateWristWindows(session, frame, space, immersive);
		this.positionedSession = session;
	}
}

export class WorkspaceVideoSurface {
	public mesh: Mesh<PlaneGeometry, MeshBasicMaterial>;
	private texture: CanvasTexture | null = null;
	private rightTexture: CanvasTexture | null = null;
	private rightMesh: Mesh<PlaneGeometry, MeshBasicMaterial>;
	private desktopMesh: Mesh<PlaneGeometry, MeshBasicMaterial>;
	private canvas: HTMLCanvasElement | null = null;
	private placeholder: CanvasTexture;
	private width: number;
	private height: number;
	private immersiveWrist = false;
	private panelPosition = new Vector3();
	private layout: VideoLayout = "mono";

	constructor(root: Object3D, key: string, x: number, y: number, width: number, height: number) {
		this.width = width;
		this.height = height;
		const canvas = document.createElement("canvas");
		canvas.width = Math.round(width * 1000);
		canvas.height = Math.round(height * 1000);
		const context = canvas.getContext("2d")!;
		context.fillStyle = "#1d252c";
		context.fillRect(0, 0, canvas.width, canvas.height);
		context.textAlign = "center";
		context.fillStyle = "#8e9eaa";
		context.font = "28px sans-serif";
		context.fillText("等待相机画面", canvas.width / 2, canvas.height / 2);
		this.placeholder = new CanvasTexture(canvas);
		this.placeholder.colorSpace = SRGBColorSpace;
		this.mesh = new Mesh(new PlaneGeometry(width, height), new MeshBasicMaterial({ map: this.placeholder }));
		this.mesh.name = `workspace-video-${key}`;
		this.mesh.pointerEvents = "none";
		this.panelPosition.set(x, y, 0.012);
		this.mesh.position.copy(this.panelPosition);
		this.rightMesh = this.mesh.clone();
		this.rightMesh.material = this.mesh.material.clone();
		this.rightMesh.name = `workspace-video-${key}-right`;
		this.rightMesh.layers.set(2);
		this.rightMesh.visible = false;
		this.desktopMesh = this.mesh.clone();
		this.desktopMesh.material = this.mesh.material.clone();
		this.desktopMesh.visible = false;
		root.add(this.mesh, this.rightMesh, this.desktopMesh);
        for (const mesh of [this.mesh, this.rightMesh]) mesh.onBeforeRender = renderer => {
            if (renderer.xr.isPresenting) submitVideoFrame(key === "wrist_left" ? "left" : "right");
        };
	}

	setVideoCanvas(canvas: HTMLCanvasElement, layout: VideoLayout = "mono") {
		this.layout = layout;
		if (this.canvas !== canvas) {
			this.texture?.dispose();
			this.rightTexture?.dispose();
			this.canvas = canvas;
			this.texture = new CanvasTexture(canvas);
			this.texture.colorSpace = SRGBColorSpace;
			this.texture.minFilter = LinearFilter;
			this.texture.magFilter = LinearFilter;
			this.texture.generateMipmaps = false;

			this.mesh.material.map = this.texture;
			this.rightTexture = this.texture.clone();
			this.rightMesh.material.map = this.rightTexture;
			this.desktopMesh.material.map = this.texture;
			this.desktopMesh.material.needsUpdate = true;
			this.mesh.material.needsUpdate = true;
			this.rightMesh.material.needsUpdate = true;
		}
		const stereo = layout !== "mono";
		this.mesh.layers.set(stereo ? 1 : 0);
		this.rightMesh.visible = stereo;
		this.desktopMesh.visible = stereo;
		this.desktopMesh.onBeforeRender = (renderer) => {
			// Desktop preview uses the left image; XR renders only the two eye surfaces.
			this.desktopMesh.material.colorWrite = !renderer.xr.isPresenting;
			this.desktopMesh.material.depthWrite = !this.immersiveWrist && !renderer.xr.isPresenting;
		};
		this.texture!.repeat.set(stereo ? 0.5 : 1, 1);
		// The head camera supplies the right-eye image before the left-eye image.
		this.texture!.offset.set(layout === "side_by_side" ? 0.5 : 0, 0);
		this.rightTexture!.repeat.set(0.5, 1);
		this.rightTexture!.offset.set(layout === "equirectangular_sbs" ? 0.5 : 0, 0);
		if (!holdVideoTextures()) this.texture!.needsUpdate = true;
		if (!holdVideoTextures()) this.rightTexture!.needsUpdate = true;
		this.updateVideoGeometry();
	}

	setImmersiveWrist(immersive: boolean) {
		if (this.immersiveWrist === immersive) return;
		this.immersiveWrist = immersive;
		this.updateVideoGeometry(true);
	}

	private updateVideoGeometry(force = false) {
		const immersiveWrist = this.immersiveWrist;
		const { wristPanels } = getHeadImmersiveConfig();
		const aspect = this.canvas ? this.canvas.width / this.canvas.height / (this.layout === "mono" ? 1 : 2) : this.width / this.height;
		const width = immersiveWrist ? getHeadDisplayConfig().layout.wristWidth : Math.min(this.width, this.height * aspect);
		const height = immersiveWrist ? width * wristPanels.sourceHeight / wristPanels.sourceWidth : Math.min(this.height, this.width / aspect);
		this.resize(width, height, force);
		for (const mesh of [this.mesh, this.rightMesh, this.desktopMesh]) {
			if (immersiveWrist) mesh.position.set(0, 0, 0.012);
			else mesh.position.copy(this.panelPosition);
			mesh.renderOrder = immersiveWrist ? 1001 : 0;
			mesh.material.depthTest = !immersiveWrist;
			mesh.material.depthWrite = !immersiveWrist;
			if (mesh.material.transparent !== immersiveWrist) {
				mesh.material.transparent = immersiveWrist;
				mesh.material.needsUpdate = true;
			}
		}
		if (this.texture && this.canvas) {
			const repeatY = immersiveWrist ? wristPanels.sourceHeight / this.canvas.height : 1;
			this.texture.repeat.y = repeatY;
			this.texture.offset.y = 1 - repeatY;
		}
	}

	private resize(width: number, height: number, force = false) {
		if (!force && this.mesh.geometry.parameters.width === width && this.mesh.geometry.parameters.height === height) return;
		this.mesh.geometry.dispose();
		this.mesh.geometry = new PlaneGeometry(width, height);
		this.rightMesh.geometry = this.mesh.geometry;
		this.desktopMesh.geometry = this.mesh.geometry;
	}

	setEnabled(enabled: boolean) {
		if (enabled) return;
		this.texture?.dispose();
		this.rightTexture?.dispose();
		this.rightTexture = null;
		this.rightMesh.visible = false;
		this.desktopMesh.visible = false;
		this.mesh.layers.set(0);
		this.texture = null;
		this.canvas = null;
		this.mesh.material.map = this.placeholder;
		this.mesh.material.needsUpdate = true;
		this.updateVideoGeometry();
	}

	dispose() {
		this.texture?.dispose();
		this.rightTexture?.dispose();
		this.rightMesh.material.dispose();
		this.desktopMesh.material.dispose();
		this.rightMesh.removeFromParent();
		this.desktopMesh.removeFromParent();
		this.placeholder.dispose();
		this.mesh.geometry.dispose();
		this.mesh.material.dispose();
		this.mesh.removeFromParent();
	}
}

export class DraggablePanel {
	public entity: Entity;
	public panelEntity: Entity;

	constructor(
		protected world: World,
		configPath: string,
		options: {
			maxWidth?: number;
			maxHeight?: number;
			[key: string]: unknown;
		} = {},
	) {
		const width = options.maxWidth || 0.8;
		const height = options.maxHeight || 0.6;
		const handleHeight = 0.018;
		const gap = 0.02;

		// 1. Create Handle (Root) - Interactable and Grabbable
		// Pre-add Visibility component to enable safe toggling at runtime
		this.entity = world
			.createTransformEntity()
			.addComponent(Interactable)
			.addComponent(Visibility, { isVisible: true })
			.addComponent(DistanceGrabbable, {
				movementMode: MovementMode.MoveFromTarget,
			});

		// Handle Visuals - Styling aligned with uikit panel
		const handleWidth = width * 0.24;
		const handleGeo = new BoxGeometry(handleWidth, handleHeight, 0.018);
		const handleMat = new MeshBasicMaterial({
			color: 0x7d9aa9,
			transparent: true,
			opacity: 0.65,
		});
		const handleMesh = new Mesh(handleGeo, handleMat);
		if (this.entity.object3D) {
			this.entity.object3D.add(handleMesh);
		}

		// Panel Y - height/2 = handleHeight/2 + gap
		const panelY = height / 2 + handleHeight / 2 + gap;

		// 2. Create Panel (Child) - Interactable but NOT Grabbable
		this.panelEntity = world.createTransformEntity().addComponent(Interactable).addComponent(PanelUI, {
			config: configPath,
			...options,
		});

		// NOTE: We do NOT parent the panel to the handle entity.
		// Instead, we link them via ID and sync their transforms in the system.
		// This prevents "grabbing the panel" from triggering "grabbing the handle".

		GlobalRefs.panelEntities.set(this.panelEntity.index, this.panelEntity);

		this.entity.addComponent(PanelHandle, {
			originalPosZ: handleMesh.position.z,
			originalScaleX: handleMesh.scale.x,
			originalScaleY: handleMesh.scale.y,
			originalScaleZ: handleMesh.scale.z,
			originalColorR: handleMat.color.r,
			originalColorG: handleMat.color.g,
			originalColorB: handleMat.color.b,
			panelEntityId: this.panelEntity.index,
			panelOffsetY: panelY,
		});
	}

	setPosition(x: number, y: number, z: number) {
		if (this.entity.object3D) {
			this.entity.object3D.position.set(x, y, z);
		}
	}

	faceUser() {
		if (this.entity.object3D) {
			const head = this.world.camera;
			if (head) {
				this.entity.object3D.lookAt(head.position);
			}
		}
	}

	dispose() {
		if (this.panelEntity) {
			GlobalRefs.panelEntities.delete(this.panelEntity.index);
			if (typeof this.panelEntity.destroy === "function") {
				this.panelEntity.destroy();
			}
		}
		if (this.entity && typeof this.entity.destroy === "function") {
			this.entity.destroy();
		}
	}
}

export class CameraPanel extends DraggablePanel {
	private videoMesh: Mesh | null = null;
	private videoElement: HTMLVideoElement | null = null;
	private videoCanvas: HTMLCanvasElement | null = null;
	private canvasTexture: CanvasTexture | null = null;
	private _hasVideoTrack = false;

	constructor(world: World) {
		super(world, "./ui/camera.json", {
			maxHeight: 0.6,
			maxWidth: 0.8,
		});
		const canvas = document.createElement("canvas");
		canvas.width = 912;
		canvas.height = 540;
		const context = canvas.getContext("2d");
		if (context) {
			context.fillStyle = "#f4f5f3";
			context.fillRect(0, 0, 912, 540);
			context.strokeStyle = "#b8bdbb";
			context.lineWidth = 2;
			context.strokeRect(402, 164, 108, 76);
			context.textAlign = "center";
			context.fillStyle = "#29323a";
			context.font = "500 32px sans-serif";
			context.fillText("等待主视角视频", 456, 305);
			context.fillStyle = "#737875";
			context.font = "24px sans-serif";
			context.fillText("视频接入后自动显示", 456, 350);
		}
		const placeholderTexture = new CanvasTexture(canvas);
		placeholderTexture.colorSpace = SRGBColorSpace;
		const placeholder = new Mesh(new PlaneGeometry(0.76, 0.45), new MeshBasicMaterial({
			map: placeholderTexture,
		}));
		placeholder.name = "camera-placeholder";
		placeholder.position.set(0, -0.05, 0.005);
		this.panelEntity.object3D?.add(placeholder);
	}

	public hasVideoTrack(): boolean {
		return this._hasVideoTrack;
	}

	setLabel(text: string) {
		if (this.panelEntity.hasComponent(CameraPanelInfo)) {
			this.panelEntity.setValue(CameraPanelInfo, "label", text);
		} else {
			this.panelEntity.addComponent(CameraPanelInfo, { label: text });
		}
	}

	dispose() {
		this.clearVideoTrack();
		super.dispose();
	}

	setVideoTrack(track: MediaStreamTrack) {
		this.clearVideoTrack();

		this._hasVideoTrack = true;
		const stream = new MediaStream([track]);
		this.videoElement = document.createElement("video");
		this.videoElement.srcObject = stream;
		this.videoElement.playsInline = true;
		this.videoElement.muted = true; // Required for autoplay
		this.videoElement.style.display = "none";
		document.body.appendChild(this.videoElement);

		this.videoElement.play().catch((e) => {
			console.error(`Video play error: ${e}`);
		});

		const texture = new VideoTexture(this.videoElement);
		// Aspect ratio adjusted to fit panel
		const geometry = new PlaneGeometry(0.76, 0.45);
		const material = new MeshBasicMaterial({ map: texture, side: DoubleSide });
		this.videoMesh = new Mesh(geometry, material);

		// Position it slightly in front of the panel to avoid z-fighting
		this.videoMesh.position.z = 0.01;
		// Adjust y to be centered below the header
		this.videoMesh.position.y = -0.05;

		// Attach to panelEntity, not the handle/root
		if (this.panelEntity.object3D) {
			this.panelEntity.object3D.add(this.videoMesh);
		}
	}

	setVideoCanvas(canvas: HTMLCanvasElement) {
		if (this.videoCanvas === canvas && this.canvasTexture) {
			this.canvasTexture.needsUpdate = true;
			return;
		}
		this.clearVideoTrack();
		this.videoCanvas = canvas;
		this._hasVideoTrack = true;
		this.canvasTexture = new CanvasTexture(canvas);
		const geometry = new PlaneGeometry(0.76, 0.45);
		const material = new MeshBasicMaterial({ map: this.canvasTexture, side: DoubleSide });
		this.videoMesh = new Mesh(geometry, material);
		this.videoMesh.position.set(0, -0.05, 0.01);
		this.panelEntity.object3D?.add(this.videoMesh);
	}

	private clearVideoTrack() {
		this.videoCanvas = null;
		this.canvasTexture = null;
		if (this.videoElement) {
			this.videoElement.pause();
			this.videoElement.srcObject = null;
			this.videoElement.remove();
			this.videoElement = null;
		}

		if (this.videoMesh) {
			this.videoMesh.geometry.dispose();
			if (Array.isArray(this.videoMesh.material)) {
				this.videoMesh.material.forEach((material) => {
					const texturedMaterial = material as MaterialWithMap;
					texturedMaterial.map?.dispose();
					texturedMaterial.dispose();
				});
			} else {
				const material = this.videoMesh.material as MaterialWithMap;
				material.map?.dispose();
				material.dispose();
			}
			if (this.panelEntity?.object3D) {
				this.panelEntity.object3D.remove(this.videoMesh);
			}
			this.videoMesh = null;
		}

		this._hasVideoTrack = false;
	}
}

export class ControllerCameraPanel {
	public entity: Entity;
	public handedness: "left" | "right";
	private videoMesh: Mesh | null = null;
	private videoElement: HTMLVideoElement | null = null;
	private videoCanvas: HTMLCanvasElement | null = null;
	private canvasTexture: CanvasTexture | null = null;
	private _hasVideoTrack = false;

	constructor(world: World, handedness: "left" | "right") {
		this.handedness = handedness;

		// Create a simple transform entity (no grabbable, no panel UI)
		this.entity = world.createTransformEntity();

		// Create a background plane for the video
		const bgGeo = new PlaneGeometry(0.2, 0.15);
		const bgMat = new MeshBasicMaterial({
			color: 0xf4f5f3,
			transparent: true,
			opacity: 0.9,
			depthWrite: false,
			side: DoubleSide,
		});
		const bgMesh = new Mesh(bgGeo, bgMat);
		bgMesh.position.z = -0.002;
		bgMesh.renderOrder = 0;
		if (this.entity.object3D) {
			this.entity.object3D.add(bgMesh);
		}

		// Default to hidden if no track
		if (this.entity.object3D) {
			this.entity.object3D.visible = false;
		}
	}

	public hasVideoTrack(): boolean {
		return this._hasVideoTrack;
	}

	setVideoTrack(track: MediaStreamTrack) {
		this.clearVideoTrack();

		this._hasVideoTrack = true;
		if (this.entity.object3D) {
			this.entity.object3D.visible = true;
		}

		const stream = new MediaStream([track]);
		this.videoElement = document.createElement("video");
		this.videoElement.srcObject = stream;
		this.videoElement.playsInline = true;
		this.videoElement.muted = true;
		this.videoElement.style.display = "none";
		document.body.appendChild(this.videoElement);

		this.videoElement.play().catch((e) => {
			console.error(`Video play error: ${e}`);
		});

		const texture = new VideoTexture(this.videoElement);
		const geometry = new PlaneGeometry(0.18, 0.135); // Slightly smaller than bg
		const material = new MeshBasicMaterial({ map: texture, side: DoubleSide });
		this.videoMesh = new Mesh(geometry, material);
		this.videoMesh.position.z = 0.001; // Slightly in front of bg
		this.videoMesh.renderOrder = 1;
		if (this.entity.object3D) {
			this.entity.object3D.add(this.videoMesh);
		}
	}

	setVideoCanvas(canvas: HTMLCanvasElement) {
		if (this.videoCanvas === canvas && this.canvasTexture) {
			this.canvasTexture.needsUpdate = true;
			return;
		}
		this.clearVideoTrack();
		this.videoCanvas = canvas;
		this._hasVideoTrack = true;
		this.entity.object3D && (this.entity.object3D.visible = true);
		this.canvasTexture = new CanvasTexture(canvas);
		const geometry = new PlaneGeometry(0.18, 0.135);
		const material = new MeshBasicMaterial({ map: this.canvasTexture, side: DoubleSide });
		this.videoMesh = new Mesh(geometry, material);
		this.videoMesh.position.z = 0.001;
		this.videoMesh.renderOrder = 1;
		this.entity.object3D?.add(this.videoMesh);
	}

	private clearVideoTrack() {
		this.videoCanvas = null;
		this.canvasTexture = null;
		if (this.videoElement) {
			this.videoElement.pause();
			this.videoElement.srcObject = null;
			this.videoElement.remove();
			this.videoElement = null;
		}

		if (this.videoMesh) {
			this.videoMesh.geometry.dispose();
			if (Array.isArray(this.videoMesh.material)) {
				this.videoMesh.material.forEach((material) => {
					const texturedMaterial = material as MaterialWithMap;
					texturedMaterial.map?.dispose();
					texturedMaterial.dispose();
				});
			} else {
				const material = this.videoMesh.material as MaterialWithMap;
				material.map?.dispose();
				material.dispose();
			}
			if (this.entity.object3D) {
				this.entity.object3D.remove(this.videoMesh);
			}
			this.videoMesh = null;
		}

		this._hasVideoTrack = false;
		if (this.entity.object3D) {
			this.entity.object3D.visible = false;
		}
	}
}

export class CameraPanelSystem extends createSystem({
	cameraPanels: {
		required: [PanelUI, PanelDocument, CameraPanelInfo],
		where: [eq(PanelUI, "config", "./ui/camera.json")],
	},
}) {
	init() {
		this.queries.cameraPanels.subscribe("qualify", (entity) => {
			const document = PanelDocument.data.document[
				entity.index
			] as UIKitDocument;
			const label = CameraPanelInfo.data.label[entity.index];
			document?.getElementById("camera-root")?.setProperties({
				fontFamilies: { mrs: { 400: "./fonts/mrs-vr.json", 700: "./fonts/mrs-vr.json" } },
				fontFamily: "mrs",
			});
			if (document && label) {
				const el = document.getElementById("camera-label");
				if (el) {
					console.log(
						`[CameraPanelSystem] Setting label for entity ${entity.index} to: ${label}`,
					);
					el.setProperties({ text: label });
				}
			}
		});
	}
}

export class PanelHoverSystem extends createSystem({
	handles: {
		required: [PanelHandle, Interactable],
	},
}) {
	update(delta: number) {
		this.queries.handles.entities.forEach((entity) => {
			const isCurrentlyHovered = entity.hasComponent(Hovered);
			let visualState = PanelHandle.data.visualState[entity.index];
			let cd = PanelHandle.data.cooldown[entity.index];

			if (isCurrentlyHovered) {
				visualState = 1;
				cd = 0.1; // Cooldown of 0.1s to prevent flicker
			} else if (cd > 0) {
				cd -= delta;
				if (cd <= 0) {
					visualState = 0;
					cd = 0;
				}
			} else {
				visualState = 0;
			}

			PanelHandle.data.visualState[entity.index] = visualState;
			PanelHandle.data.cooldown[entity.index] = cd;

			// Sync Panel Position
			const panelId = PanelHandle.data.panelEntityId[entity.index];
			const offsetY = PanelHandle.data.panelOffsetY[entity.index];

			if (panelId !== -1 && entity.object3D) {
				const panelEntity = GlobalRefs.panelEntities.get(panelId);
				if (panelEntity?.object3D) {
					panelEntity.object3D.position.copy(entity.object3D.position);
					panelEntity.object3D.quaternion.copy(entity.object3D.quaternion);
					// Apply local offset Y in rotated space (along local Up)
					panelEntity.object3D.translateY(offsetY);
				}
			}

			if (!entity.object3D) return;

			const mesh = entity.object3D.children.find(
				(c: Object3D) => (c as Mesh).isMesh,
			) as Mesh;
			if (!mesh) return;

			const mat = mesh.material as MeshBasicMaterial;
			const origZ = PanelHandle.data.originalPosZ[entity.index];
			const origSX = PanelHandle.data.originalScaleX[entity.index];
			const origSY = PanelHandle.data.originalScaleY[entity.index];
			const origSZ = PanelHandle.data.originalScaleZ[entity.index];
			const origR = PanelHandle.data.originalColorR[entity.index];
			const origG = PanelHandle.data.originalColorG[entity.index];
			const origB = PanelHandle.data.originalColorB[entity.index];

			if (visualState) {
				mesh.position.z = origZ + 0.04;
				mesh.scale.set(origSX * 1.2, origSY * 1.2, origSZ * 1.2);
				mat.color.setRGB(origR * 0.4, origG * 0.4, origB * 0.4);
			} else {
				mesh.position.z = origZ;
				mesh.scale.set(origSX, origSY, origSZ);
				mat.color.setRGB(origR, origG, origB);
			}
		});
	}
}

export class PanelDragLockSystem extends createSystem({
	handles: {
		required: [PanelHandle],
	},
}) {
	update() {
		const teleopEngaged = useAppStore.getState().teleopEngaged;

		for (const entity of this.queries.handles.entities) {
			const hasGrab = entity.hasComponent(DistanceGrabbable);
			const hasInteractable = entity.hasComponent(Interactable);

			if (teleopEngaged) {
				if (hasGrab) {
					entity.removeComponent(DistanceGrabbable);
				}
				if (hasInteractable) {
					entity.removeComponent(Interactable);
				}
				continue;
			}

			if (!hasInteractable) {
				entity.addComponent(Interactable);
			}
			if (!hasGrab) {
				entity.addComponent(DistanceGrabbable, {
					movementMode: MovementMode.MoveFromTarget,
				});
			}
		}
	}
}
