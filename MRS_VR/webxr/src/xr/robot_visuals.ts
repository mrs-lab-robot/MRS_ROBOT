import { AssetManager, createSystem } from "@iwsdk/core";
import {
	Box3,
	CylinderGeometry,
	Group,
	Mesh,
	MeshBasicMaterial,
	RingGeometry,
	DoubleSide,
	type Object3D,
	Vector3,
} from "three";
import { useAppStore } from "../lib/store";
import { GlobalRefs } from "./global_refs";
import { ArticulatedRobot, type RobotFeedbackDisplay } from "./robot_feedback";
import { sidePanelHeight } from "./head_window";
import { ImmersiveRobot } from "./immersive_robot";
import { updateControllerCursor } from "./controller_cursor";

type HandVisual = {
	root: Group;
	cursor: Mesh<RingGeometry, MeshBasicMaterial>;
	guideRay: Mesh<CylinderGeometry, MeshBasicMaterial>;
	leftFinger: Object3D;
	rightFinger: Object3D;
	leftZero: number;
	rightZero: number;
	controllerHidden: boolean;
};

export class RobotVisualSystem extends createSystem({}) {
	private hands = new Map<"left" | "right", HandVisual>();
	private reference = new Group();
	private turnIndicators: Mesh<RingGeometry, MeshBasicMaterial>[] = [];
	private feedbackSocket: WebSocket | null = null;
	private feedbackReconnect: number | null = null;
	private feedbackStopped = false;
	private lastFeedback = 0;
	private articulation!: ArticulatedRobot;
	private immersiveRobot!: ImmersiveRobot;
	private immersiveSession: XRSession | null = null;

	init() {
		const gripper = AssetManager.getGLTF("gripperModel")?.scene;
		const robot = AssetManager.getGLTF("robotModel")?.scene;
		if (!gripper || !robot) throw new Error("本体模型未完成加载");
		const immersiveRobot = GlobalRefs.immersiveL7rAssets ? AssetManager.getGLTF("robotModelImmersive")?.scene : robot;
		const immersiveGripper = GlobalRefs.immersiveL7rAssets ? AssetManager.getGLTF("gripperModelImmersive")?.scene : gripper;
		if (!immersiveRobot || !immersiveGripper) throw new Error("沉浸模型资源加载失败");
		this.immersiveRobot = new ImmersiveRobot(immersiveRobot, immersiveGripper, this.scene);
		console.info("[MRS_VR] immersive model variant:", GlobalRefs.immersiveL7rAssets ? "L7R-v1" : "legacy");
		this.scene.add(this.immersiveRobot.root);
		GlobalRefs.immersiveRobot = this.immersiveRobot;
		for (const side of ["left", "right"] as const) {
			const guideRay = new Mesh(
				new CylinderGeometry(0.0006, 0.0012, 1.8, 6, 1, true)
					.translate(0, 0.95, 0).rotateX(-Math.PI / 2),
				new MeshBasicMaterial({ color: 0x526d82, transparent: true, opacity: 0.75, depthWrite: false }),
			);
			guideRay.name = `${side}-controller-guide-ray`;
			guideRay.visible = false;
			guideRay.pointerEvents = "none";
			this.world.player.raySpaces[side].add(guideRay);
			const cursor = new Mesh(
				new RingGeometry(0.018, 0.022, 48),
				new MeshBasicMaterial({ color: 0xb6cdbf, side: DoubleSide }),
			);
			cursor.name = `${side}-immersive-grip-cursor`;
			cursor.visible = false;
			cursor.pointerEvents = "none";
			this.scene.add(cursor);
			const root = new Group();
			root.name = `${side}-end-effector`;
			root.visible = false;
			const model = gripper.clone(true);
			model.rotation.set(Math.PI, 0, -Math.PI / 2);
			root.add(model);
			this.scene.add(root);
			const leftFinger = model.getObjectByName("left_finger");
			const rightFinger = model.getObjectByName("right_finger");
			if (!leftFinger || !rightFinger) throw new Error("夹爪模型缺少手指节点");
			this.hands.set(side, {
				root, cursor, guideRay, leftFinger, rightFinger,
				leftZero: leftFinger.position.y,
				rightZero: rightFinger.position.y,
				controllerHidden: false,
			});
		}
		this.reference.name = "openflex-reference-model";
		const model = robot.clone(true);
		this.articulation = new ArticulatedRobot(model);
		model.rotation.x = -Math.PI / 2;
		model.rotation.z = -Math.PI / 2;
		const bounds = new Box3().setFromObject(model);
		const size = bounds.getSize(new Vector3());
		const center = bounds.getCenter(new Vector3());
		const scale = sidePanelHeight() / size.y;
		model.scale.setScalar(scale);
		model.position.set(-center.x * scale, -bounds.min.y * scale + 0.02, -center.z * scale);
		this.reference.add(model);
		this.reference.visible = false;
		GlobalRefs.teleopPanelRoot?.robotPanel.object3D?.add(this.reference);
		this.reference.position.set(0, 0.03, 0);
		const stage = GlobalRefs.teleopPanelRoot!.robotPanel.object3D!;
		const disc = new Mesh(new CylinderGeometry(0.37, 0.39, 0.025, 64), new MeshBasicMaterial({ color: 0x50616b }));
		disc.name = "openflex-robot-disc";
		disc.position.y = 0.0125;
		stage.add(disc);
		const ring = new Mesh(new RingGeometry(0.37, 0.385, 64), new MeshBasicMaterial({ color: 0x8daca9, side: DoubleSide }));
		ring.rotation.x = -Math.PI / 2;
		ring.position.y = 0.027;
		stage.add(ring);
		for (const [side, angle] of [["left", Math.PI * 0.6], ["right", -Math.PI * 0.4]] as const) {
			const indicator = new Mesh(new RingGeometry(0.31, 0.355, 32, 1, angle, Math.PI * 0.65), new MeshBasicMaterial({ color: 0xb6cdbf, side: DoubleSide }));
			indicator.name = `${side}-turn-indicator`;
			indicator.rotation.x = -Math.PI / 2;
			indicator.position.y = 0.029;
			indicator.visible = false;
			stage.add(indicator);
			this.turnIndicators.push(indicator);
		}
		stage.traverse((object) => { object.pointerEvents = "none"; });
		this.reference.traverse((object) => { object.pointerEvents = "none"; });
		this.setFeedback("waiting", 0);
		this.connectFeedback();
		this.cleanupFuncs.push(() => {
			this.feedbackStopped = true;
			if (this.feedbackReconnect !== null) window.clearTimeout(this.feedbackReconnect);
			this.feedbackSocket?.close();
			for (const [side, hand] of this.hands) {
				if (hand.controllerHidden) this.world.input.visualAdapters.controller[side].toggleVisual(true);
				hand.guideRay.removeFromParent();
				hand.guideRay.geometry.dispose();
				hand.guideRay.material.dispose();
				hand.root.removeFromParent();
				hand.cursor.removeFromParent();
				hand.cursor.geometry.dispose();
				hand.cursor.material.dispose();
			}
			this.immersiveRobot.dispose();
			GlobalRefs.immersiveRobot = null;
			this.reference.removeFromParent();
			for (const mesh of [disc, ring, ...this.turnIndicators]) {
				mesh.removeFromParent();
				mesh.geometry.dispose();
				mesh.material.dispose();
			}
		});
	}

	private setFeedback(status: RobotFeedbackDisplay["status"], tracked: number) {
		const previous = useAppStore.getState().robotFeedback;
		if (previous.status !== status || previous.tracked !== tracked || previous.total !== this.articulation.total) {
			useAppStore.setState({ robotFeedback: { status, tracked, total: this.articulation.total } });
		}
	}

	private connectFeedback() {
		if (this.feedbackStopped) return;
		const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
		const source = this.immersiveRobot.tfMode ? `?arm_pose=${this.immersiveRobot.poseMode}` : "";
		const socket = new WebSocket(`${protocol}//${window.location.host}/robot-state${source}`);
		socket.onopen = () => {
			if (this.immersiveRobot.tfMode) {
				const setup = GlobalRefs.immersiveL7rAssets ? this.immersiveRobot.tfSetup() : null;
				if (setup) socket.send(JSON.stringify(setup));
				else console.warn("[MRS_VR] F1/F2 require N11 static comparison and L7R immersive assets");
			}
		};
		this.feedbackSocket = socket;
		socket.onmessage = (event) => {
			let message;
			try { message = JSON.parse(event.data); } catch { return; }
			if (message.type !== "robot_state" || !message.data || typeof message.data.joints !== "object" || message.data.joints === null) return;
			this.lastFeedback = performance.now();
			const tracked = this.articulation.apply(message.data.joints);
			this.immersiveRobot.apply(message.data.joints, message.data.status === "live", message.data.joint_stamp_us, message.data.f1);
			const status = message.data.status;
			if (status === "live") {
				this.setFeedback(tracked === this.articulation.total ? "live" : tracked > 0 ? "partial" : "waiting", tracked);
			} else if (status === "waiting" || status === "stale" || status === "unavailable") {
				this.setFeedback(status, 0);
			}
		};
		socket.onclose = () => {
			this.immersiveRobot.resetFeedback();
			if (this.feedbackStopped) return;
			this.setFeedback("disconnected", 0);
			this.feedbackReconnect = window.setTimeout(() => this.connectFeedback(), 3000);
		};
	}

	update() {
		if (this.feedbackSocket?.readyState === WebSocket.OPEN && this.lastFeedback && performance.now() - this.lastFeedback > 1000) {
			this.setFeedback("stale", 0);
		}
		const session = this.xrManager.getSession();
		const frame = this.xrFrame;
		const space = this.xrManager.getReferenceSpace();
		const tracking = !document.hidden && session?.visibilityState === "visible" &&
			frame?.session === session && space && frame.getViewerPose(space);
		const state = useAppStore.getState();
		const immersive = state.headDisplay.mode === "immersive";
		if (!immersive) this.immersiveSession = null;
		else if (session !== this.immersiveSession) {
			this.immersiveRobot.recenter();
			this.immersiveSession = session;
		}
		this.immersiveRobot.update(this.world.player.head,
			Boolean(tracking && immersive && state.robotSettings.robotVisible && !state.workspaceHidden),
			GlobalRefs.teleopPanelRoot?.immersiveRegistrationWorldMatrix, tracking || undefined,
			Boolean(GlobalRefs.teleopPanelRoot?.immersiveRegistrationVideoReady && this.feedbackSocket?.readyState === WebSocket.OPEN && this.lastFeedback > 0 && performance.now() - this.lastFeedback <= 1000),
			GlobalRefs.teleopPanelRoot?.immersiveRegistrationTimestampUs);
		this.reference.visible = Boolean(session && state.robotSettings.robotVisible && !state.workspaceHidden && !immersive);
		if (this.reference.parent) this.reference.parent.visible = this.reference.visible;
		const source = this.world.input.gamepads.right?.inputSource;
		const axes = source?.gamepad?.axes;
		const tracked = session && source && session.visibilityState === "visible" && !document.hidden &&
			Array.from(session.inputSources).includes(source) && space && frame?.getPose(source.targetRaySpace, space);
		const turn = tracked && state.connectionStatus === "connected" && !state.teleopPaused && !state.teleopResumePending ? axes?.[axes.length - 2] ?? 0 : 0;
		for (const [index, indicator] of this.turnIndicators.entries()) indicator.visible = index === 0 ? turn < -0.05 : turn > 0.05;
		for (const [side, hand] of this.hands) {
			const input = this.world.input;
			const source = input.gamepads[side]?.inputSource;
			const buttons = source?.gamepad?.buttons;
			const controllerTracked = Boolean(tracking &&
				source && source.handedness === side && session &&
				Array.from(session.inputSources).includes(source) && source.gripSpace &&
				frame.getPose(source.targetRaySpace, space) && frame.getPose(source.gripSpace, space) &&
				!input.isPrimary("hand", side));
			const pointer = input.multiPointers[side];
			updateControllerCursor(pointer, this.world.player.raySpaces[side], this.world.player.head,
				controllerTracked, GlobalRefs.teleopPanelRoot?.videoDistance ?? 2.5);
			hand.guideRay.visible = controllerTracked && !pointer.getRayBusy() && !pointer.getPolicyForRay().forceHideRay;
			const active = !immersive && controllerTracked && !state.teleopPaused && !state.teleopResumePending && state.poseMode === "gripper" && (buttons?.[1]?.value ?? 0) > 0.5;
			hand.root.visible = active;
			if (active) {
				const ray = this.world.player.raySpaces[side];
				ray.getWorldPosition(hand.root.position);
				ray.getWorldQuaternion(hand.root.quaternion);
				const opening = 0.044 * Math.max(0, Math.min(1, buttons?.[0]?.value ?? 0));
				hand.leftFinger.position.y = hand.leftZero + opening;
				hand.rightFinger.position.y = hand.rightZero - opening;
			}
			const cursorActive = immersive && controllerTracked &&
				Boolean(buttons?.[1]?.pressed || (buttons?.[1]?.value ?? 0) > 0);
			hand.cursor.visible = cursorActive;
			if (cursorActive) {
				const grip = input.isPrimary("controller", side)
					? this.world.player.gripSpaces[side] : this.world.player.secondaryGripSpaces[side];
				grip.getWorldPosition(hand.cursor.position);
				grip.getWorldQuaternion(hand.cursor.quaternion);
			}
			const hideController = active || cursorActive;
			if (hideController !== hand.controllerHidden) {
				input.visualAdapters.controller[side].toggleVisual(!hideController);
				hand.controllerHidden = hideController;
			}
			const controllerModel = input.visualAdapters.controller[side].visual?.model;
			if (controllerModel) controllerModel.visible = !hideController;
		}
	}
}
