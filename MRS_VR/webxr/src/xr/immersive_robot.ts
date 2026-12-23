import { Euler, Group, LineSegments, Matrix4, Mesh, Quaternion, Vector3, type Object3D, type Scene } from "three";
import { ImmersiveArmAppearance } from "./immersive_arm_appearance";
import { ImmersiveArmSilhouette } from "./immersive_arm_silhouette";
import { selectMovingArmMeshes } from "./immersive_arm_visibility";
import { ArticulatedRobot } from "./robot_feedback";
import armBases from "../../../config/immersive-arm-bases.json";
import { getHeadDisplayConfig, getHeadImmersiveConfig } from "./head_display_config";
import { readStereoRegistration, readRigidMatrix, eyeWorldPosition, registeredModelWorld, headAxisCorrection, type StereoRegistration } from "./stereo_registration";
import { JointHistory } from "./joint_history";
import { alignment, alignmentDisplay, type ArmMatrices, type Endpoints } from "./model_alignment";

const TF_PARTS = [...Array.from({length: 7}, (_, i) => `link${i + 1}`), "hand", "left_finger", "right_finger"];
const TF_NAMES = ["left", "right"].flatMap(side => TF_PARTS.map(part => `openarmx_${side}_${part}`));

export class ImmersiveRobot {
	readonly root = new Group();
	private model: Object3D;
	private articulation: ArticulatedRobot;
	private appearance = new ImmersiveArmAppearance();
	private silhouette: ImmersiveArmSilhouette;
	private wrists = new Map<"left" | "right", Object3D>();
	private headTransform = new Matrix4();
	private placement = new Matrix4();
	private parentTransform = new Matrix4();
	// In the head URDF frame +Y is forward and +Z is up. WebXR eyes use -Z/+Y.
	private headViewBasis = new Matrix4().makeRotationX(Math.PI / 2);
	private joints: Record<string, number> = {};
	private calibrated = false;
	private head: Object3D;
	private stereo: StereoRegistration | null = null;
	private stereoHead: Object3D | undefined;
	private stereoModels = new Map<"left" | "right", { anchor: Group; articulation: ArticulatedRobot; head: Object3D }>();
	private history = new JointHistory();
	private nominalBases: ArmMatrices | null = null;
	private baseLocals = new Map<"left" | "right", Matrix4>();
	private handLocals = new Map<"left" | "right", Matrix4>();
	private renderedAlignment = new WeakMap<Group, ArmMatrices>();
	private maxJointGapUs = 100_000;
	private feedbackFresh = false;
	private currentComplete = false;
	private staticComparison = false;
	private axisTiltDeg = 0;
	private axisDisplacementMm = 0;
	private comparisonReady: boolean | undefined;
	readonly tfMode = new URLSearchParams(window.location.search).get("arm_pose") === "F1";
	private tfNodes = new Map<"left" | "right", Map<string, Object3D>>();
	private tfEyes: Record<"left" | "right", Matrix4> | null = null;
	private tfReceivedAt = -Infinity;
	private tfStatus = "";
	private gripperRotation = new Quaternion().setFromEuler(new Euler(Math.PI, 0, -Math.PI / 2));
	private inverseGripperRotation = this.gripperRotation.clone().invert();

	constructor(robot: Object3D, gripper: Object3D, scene: Scene) {
		this.root.name = "openflex-immersive-robot";
		this.model = robot.clone(true);
		// URDF +Z is up and +X is forward; WebXR +Y is up and -Z is forward.
		this.model.rotation.set(-Math.PI / 2, 0, Math.PI / 2);
		this.root.add(this.model);
		this.applyIKArmBaseLayout();
		const baseFrame = this.model.getObjectByName("head_base_link");
		if (baseFrame) {
			const left = this.model.getObjectByName("openarmx_left_link0")!;
			const right = this.model.getObjectByName("openarmx_right_link0")!;
			this.nominalBases = {
				left: baseFrame.matrixWorld.clone().invert().multiply(left.matrixWorld).transpose().toArray(),
				right: baseFrame.matrixWorld.clone().invert().multiply(right.matrixWorld).transpose().toArray(),
			};
			this.baseLocals.set("left", left.matrix.clone());
			this.baseLocals.set("right", right.matrix.clone());
		}
		this.articulation = new ArticulatedRobot(this.model);
		this.head = this.model.getObjectByName("head_yaw_link")!;
		this.root.updateWorldMatrix(true, true);
		// Keep the fixed link0 transforms for head-to-shoulder calibration and
		// joint1 FK. Render from link1 onward, excluding only the fixed motor housing.
		const visibleMeshes = selectMovingArmMeshes(this.model);
		// Apply only to the immersive clone, never to shared panel assets.
		// Do this before cloning per-eye models so both paths share the style.
		for (const mesh of visibleMeshes) this.appearance.apply(mesh);
		for (const side of ["left", "right"] as const) {
			const tcp = new Group();
			tcp.name = `${side}-immersive-tcp`;
			tcp.position.fromArray(gripper.userData.tcp_in_hand_m);
			const hand = this.model.getObjectByName(`openarmx_${side}_hand`)!;
			this.handLocals.set(side, hand.matrix.clone());
			hand.add(tcp);
			this.wrists.set(side, tcp);
		}
		const display = getHeadDisplayConfig();
		const settings = getHeadImmersiveConfig();
		this.staticComparison = settings.registration.mode === "static-comparison";
		this.axisTiltDeg = settings.registration.axisTiltDeg ?? 0;
		this.axisDisplacementMm = settings.registration.axisDisplacementMm ?? 0;
		if (this.staticComparison) console.info("[MRS_VR] calibration static comparison", settings.calibration);
		// Measured placement is opt-in and requires a matching video mapping.
		if (display.source.layout === "equirectangular_sbs" && settings.dome.followHeadPosition &&
			settings.dome.forwardOffset === 0 && (settings.registration?.timestampClock === "ros_system" || this.staticComparison)) {
			this.stereo = readStereoRegistration(settings.registration, display.source.calibrationId);
			const maxGap = settings.registration.maxJointGapMs;
			if (!Number.isFinite(maxGap) || maxGap <= 0 || maxGap > 250) this.stereo = null;
			else this.maxJointGapUs = maxGap * 1000;
			// Require the actual pitch/yaw and every non-mimic moving joint
			// in the model, not merely the subset present in a recent packet.
			const definitions = this.model.userData.kinematics as {name: string; mimic?: unknown}[];
			if (this.stereo && definitions.some(joint => !joint.mimic && !this.stereo!.requiredJoints.includes(joint.name))) {
				console.warn("Stereo registration disabled: requiredJoints must cover model kinematics");
				this.stereo = null;
			}
		}
		if (this.stereo) {
			this.stereoHead = this.model.getObjectByName(this.stereo.headLink);
			if (!this.stereoHead) {
				console.warn("Stereo registration disabled: calibrated head link missing from robot model");
				this.stereo = null;
			}
		}
		if (this.stereo) {
			for (const [side, layer] of [["left", 1], ["right", 2]] as const) {
				const clone = this.model.clone(true);
				const anchor = new Group();
				anchor.name = `registered-robot-${side}`;
				anchor.visible = false;
				clone.traverse(object => { if (object instanceof Mesh || object instanceof LineSegments) object.layers.set(layer); });
				anchor.add(clone);
				this.root.add(anchor);
				this.stereoModels.set(side, { anchor, articulation: new ArticulatedRobot(clone), head: clone.getObjectByName(this.stereo.headLink)! });
				if (this.tfMode && this.alignmentGeometry()) {
					// F1 nodes receive absolute head-base poses. Detach only the named
					// link groups from the URDF hierarchy, preserving their local mesh
					// geometry / materials / layers (including both L7R fingers).
					const nodes = new Map<string, Object3D>();
					for (const name of TF_NAMES) {
						const node = clone.getObjectByName(name);
						if (!node) throw new Error(`F1 missing display link: ${name}`);
						nodes.set(name, node);
					}
					for (const node of nodes.values()) {
						anchor.add(node);
						node.matrixAutoUpdate = false;
					}
					clone.visible = false;
					this.tfNodes.set(side, nodes);
				}
			}
		}
		this.root.traverse((object) => { object.pointerEvents = "none"; });
		this.root.visible = false;
		this.silhouette = new ImmersiveArmSilhouette(scene, this.root, this.appearance.surface);
	}

	alignmentGeometry(): ArmMatrices | null {
		return this.staticComparison && this.stereo && getHeadImmersiveConfig().calibration?.profile === "N11"
			? this.nominalBases : null;
	}

	tfSetup() {
		const nominal = this.alignmentGeometry();
		if (!this.tfMode || !nominal || this.tfNodes.size !== 2) return null;
		const registration = getHeadImmersiveConfig().registration;
		return { type: "f1_setup", data: { nominal, registration: {
			videoCalibrationId: registration.videoCalibrationId,
			leftHeadFromRectifiedEyeGL: registration.leftHeadFromRectifiedEyeGL,
			rightHeadFromRectifiedEyeGL: registration.rightHeadFromRectifiedEyeGL,
		} } };
	}

	private receiveTfFrame(frame: any) {
		const fail = (detail: string) => {
			this.tfEyes = null;
            alignment.f1Display = null;
			if (this.tfStatus !== detail) {
				this.tfStatus = detail;
				console.warn("[MRS_VR] F1 TF:", detail);
			}
		};
		if (frame?.status !== "ready" || this.tfNodes.size !== 2) {
			fail(frame?.detail || "Waiting for F1 / N11 / TF feedback");
			return;
		}
		const left = readRigidMatrix(frame.eyeFromBase?.left);
		const right = readRigidMatrix(frame.eyeFromBase?.right);
		const matrices = TF_NAMES.map(name => readRigidMatrix(frame.links?.[name]));
        const leftBase = readRigidMatrix(frame.display_bases?.left);
        const rightBase = readRigidMatrix(frame.display_bases?.right);
		if (!left || !right || !leftBase || !rightBase || matrices.some(matrix => !matrix)
            || frame.spacing_protocol !== 2 || ![62, 150].includes(frame.selected_base_mm)) {
			fail("Invalid / incomplete F1 transforms");
			return;
		}
		for (const nodes of this.tfNodes.values()) {
			TF_NAMES.forEach((name, i) => {
				const node = nodes.get(name)!;
				node.matrix.copy(matrices[i]!);
				node.matrixWorldNeedsUpdate = true;
			});
		}
        // Measure the base origins from the same matrices used to build
        // this F1 frame, not from the selected button or cached ALIGN ACK.
        const distanceMm = new Vector3().setFromMatrixPosition(leftBase)
            .distanceTo(new Vector3().setFromMatrixPosition(rightBase)) * 1000;
        alignment.f1Display = {
            distanceMm: Math.round(distanceMm * 100) / 100,
            baseSpacingMm: frame.selected_base_mm,
            revision: frame.alignment_revision,
            source: frame.display_source,
        };
		this.tfEyes = { left, right };
		this.tfReceivedAt = performance.now();
		if (this.tfStatus !== "ready") {
			this.tfStatus = "ready";
			console.info("[MRS_VR] F1 TF ready (static N11)", frame.stamp_us,
				"ROS base mm:", frame.ros_base_mm, "display base mm:", frame.display_base_mm);
		}
	}

	private renderAlignment(anchor: Group, matrices?: ArmMatrices) {
		const reference = anchor.getObjectByName("head_base_link");
		if (!reference) return;
		const previous = this.renderedAlignment.get(anchor);
		if (previous === matrices) return;
		if (matrices) this.renderedAlignment.set(anchor, matrices);
		else this.renderedAlignment.delete(anchor);
		// Both per-eye clones share the same two server-calculated base transforms.
		// Never touch the nominal robot, IK, wrist windows, or actual joint feedback.
		for (const side of ["left", "right"] as const) {
			const node = anchor.getObjectByName(`openarmx_${side}_link0`);
			const nominal = this.baseLocals.get(side);
			if (!node?.parent || !nominal) continue;
			const matrix = matrices?.[side];
			const local = matrix ? node.parent.matrixWorld.clone().invert()
				.multiply(reference.matrixWorld)
				.multiply(new Matrix4().fromArray(matrix).transpose()) : nominal;
			local.decompose(node.position, node.quaternion, node.scale);
		}
	}

	private renderEndpoints(anchor: Group, endpoints?: Endpoints) {
		// Only the rendered eye clones are altered. The original robot and
		// the wrist-window TCPs retain their exact measured FK.
		for (const side of ["left", "right"] as const) {
			const hand = anchor.getObjectByName(`openarmx_${side}_hand`);
			const nominal = this.handLocals.get(side);
			if (!hand || !nominal) continue;
			const correction = endpoints?.[side]?.gripper;
			const local = correction
				? nominal.clone().multiply(new Matrix4().fromArray(correction).transpose())
				: nominal;
			local.decompose(hand.position, hand.quaternion, hand.scale);
		}
	}

	private applyIKArmBaseLayout() {
		this.root.updateWorldMatrix(true, true);
		const left = this.model.getObjectByName("openarmx_left_link0")!;
		const right = this.model.getObjectByName("openarmx_right_link0")!;
		const center = left.getWorldPosition(new Vector3()).add(right.getWorldPosition(new Vector3())).multiplyScalar(0.5);
		const ikCenter = new Vector3().fromArray(armBases.left.xyz)
			.add(new Vector3().fromArray(armBases.right.xyz)).multiplyScalar(0.5);
		const rotation = (side: "left" | "right") => {
			const rpy = armBases[side].rpy;
			return new Quaternion().setFromEuler(new Euler(rpy[0], rpy[1], rpy[2], "ZYX"));
		};
		// The IK URDF has no head. Keep the current head-to-base midpoint and
		// left-base orientation, then apply its exact bilateral mounting transforms.
		const alignment = left.getWorldQuaternion(new Quaternion()).multiply(rotation("left").invert());
		const mapping = new Matrix4().compose(center, alignment, new Vector3(1, 1, 1))
			.multiply(new Matrix4().makeTranslation(-ikCenter.x, -ikCenter.y, -ikCenter.z));
		for (const [side, node] of [["left", left], ["right", right]] as const) {
			const pose = new Matrix4().compose(new Vector3().fromArray(armBases[side].xyz), rotation(side), new Vector3(1, 1, 1));
			pose.premultiply(mapping).premultiply(node.parent!.matrixWorld.clone().invert());
			pose.decompose(node.position, node.quaternion, node.scale);
		}
		this.root.updateWorldMatrix(true, true);
	}

	apply(joints: Record<string, number>, fresh = true, stamps?: unknown, tf?: unknown) {
		if (this.tfMode) this.receiveTfFrame(tf);
		Object.assign(this.joints, joints);
		this.feedbackFresh = fresh;
		this.currentComplete = Boolean(this.stereo?.requiredJoints.every(name => Number.isFinite(joints[name])));
		if (this.stereo && fresh && !this.tfMode) this.history.add(joints, stamps);
		else if (!fresh) this.history.clear();
		// Nominal fallback uses latest measured arm/head/lift feedback.
		// Static comparison uses current feedback; dynamic registration uses image-time samples.
		this.articulation.apply(joints);
	}

	dispose() {
		this.root.removeFromParent();
		this.silhouette.dispose();
		this.appearance.dispose();
	}

	resetFeedback() { this.feedbackFresh = false; this.history.clear(); this.tfEyes = null; alignment.f1Display = null; }

	recenter() { this.calibrated = false; }

	update(head: Object3D, visible: boolean, videoReference?: Matrix4, pose?: XRViewerPose, fresh = false, sourceTimestampUs?: number) {
		// Never fall back to the HMD pose: that makes arms head-locked.
		this.root.visible = visible && Boolean(videoReference);
		if (!visible || !videoReference) return;
		if (!this.calibrated) {
			this.root.position.set(0, 0, 0);
			this.root.quaternion.identity();
			this.root.scale.setScalar(1);
			this.articulation.apply(this.joints);
			this.calibrated = true;
		}
		// One camera-relative chain for free look and real head movement.
		// Actual URDF yaw/pitch changes the inverse head transform, not the
		// operator's HMD rotation. Nominal fallback has no measured extrinsic.
		this.root.updateWorldMatrix(true, true);
		this.headTransform.copy(this.root.matrixWorld).invert()
			.multiply(this.head.matrixWorld).multiply(this.headViewBasis).invert();
		// Share the actual video dome frame instead of rotating independently
		// with the HMD. Nominal URDF alignment is not a measured calibration.
		this.placement.copy(this.headTransform).premultiply(videoReference);
		if (this.root.parent) {
			this.root.parent.updateWorldMatrix(true, false);
			this.parentTransform.copy(this.root.parent.matrixWorld).invert();
			this.placement.premultiply(this.parentTransform);
		}
		this.placement.decompose(this.root.position, this.root.quaternion, this.root.scale);
		this.root.updateWorldMatrix(true, true);
		this.updateRegisteredEyes(head, videoReference, pose, fresh, sourceTimestampUs);
	}

	private updateRegisteredEyes(head: Object3D, reference: Matrix4 | undefined, pose: XRViewerPose | undefined, fresh: boolean, sourceTimestampUs: number | undefined) {
		if (this.tfMode) {
			this.updateTfEyes(head, reference, pose, fresh);
			return;
		}
		if (!this.stereo || !this.stereoHead) {
			if (this.staticComparison) this.model.visible = false;
			return;
		}
		const views = pose?.views;
		const sampled = fresh && this.feedbackFresh ? (this.staticComparison ?
			(this.currentComplete ? this.joints : null) :
			this.history.at(sourceTimestampUs, this.stereo.requiredJoints, this.maxJointGapUs)) : null;
		const ready = Boolean(reference && pose && sampled &&
			views?.some(view => view.eye === "left") && views?.some(view => view.eye === "right"));
		// Keep independent nominal arms visible when measured alignment cannot
		// be used; never claim alignment with stale or incomplete feedback.
		this.model.visible = this.staticComparison ? false : !ready;
		if (this.staticComparison && this.comparisonReady !== ready) {
			this.comparisonReady = ready;
			console.info("[MRS_VR] calibration static comparison", ready ? "visible; assess stationary poses" : "hidden; waiting for video and complete current joint feedback");
		}
		for (const eye of this.stereoModels.values()) eye.anchor.visible = ready;
		if (!ready || !reference || !pose || !views || !sampled) return;
		head.updateWorldMatrix(true, false);
		const rootInverse = this.root.matrixWorld.clone().invert();
		const referenceRotation = new Quaternion().setFromRotationMatrix(reference);
		const geometry = this.alignmentGeometry();
		const display = geometry ? alignmentDisplay(geometry, getHeadImmersiveConfig().registration) : undefined;
		const endpoints = display?.endpoints;
		// Copy the sampled feedback; the offset is an angle about each URDF's
		// own J7 axis (including its original left/right sign).
		const displayJoints = endpoints ? {...sampled} : sampled;
		if (endpoints) for (const side of ["left", "right"] as const) {
			const name = `openarmx_${side}_joint7`;
			displayJoints[name] += endpoints[side].wristDeg * Math.PI / 180;
		}
		for (const view of views) {
			if (view.eye !== "left" && view.eye !== "right") continue;
			const eye = this.stereoModels.get(view.eye)!;
			// Evaluate arm and camera FK from the same joint sample.
			eye.articulation.apply(displayJoints);
			this.renderEndpoints(eye.anchor, endpoints);
			eye.anchor.updateWorldMatrix(true, true);
			this.renderAlignment(eye.anchor, display?.matrices);
			const modelFromHead = eye.anchor.matrixWorld.clone().invert().multiply(eye.head.matrixWorld);
			if (this.staticComparison) modelFromHead.multiply(headAxisCorrection(
				sampled.openarmx_head_yaw_joint, this.axisTiltDeg, this.axisDisplacementMm));
			const position = eyeWorldPosition(head.matrixWorld, pose.transform.matrix, view.transform.matrix);
			const world = registeredModelWorld(position, referenceRotation, modelFromHead, this.stereo.headFromEye[view.eye]);
			world.premultiply(rootInverse).decompose(eye.anchor.position, eye.anchor.quaternion, eye.anchor.scale);
			eye.anchor.updateWorldMatrix(false, true);
		}
	}

	private updateTfEyes(head: Object3D, reference: Matrix4 | undefined, pose: XRViewerPose | undefined, fresh: boolean) {
		// Never show F0 in place of F1. Only the measured static N11 path is
		// supported; exposure/ROS clock synchronization is still unverified.
		this.model.visible = false;
		const eyes = this.tfEyes;
		const ready = Boolean(this.alignmentGeometry() && this.feedbackFresh && fresh && reference && eyes &&
			performance.now() - this.tfReceivedAt <= 250 &&
			pose?.views.some(view => view.eye === "left") && pose?.views.some(view => view.eye === "right"));
		for (const eye of this.stereoModels.values()) eye.anchor.visible = ready;
		if (!ready || !pose || !reference || !eyes) return;
		head.updateWorldMatrix(true, false);
		const rootInverse = this.root.matrixWorld.clone().invert();
		const orientation = new Quaternion().setFromRotationMatrix(reference);
		for (const view of pose.views) {
			if (view.eye !== "left" && view.eye !== "right") continue;
			const position = eyeWorldPosition(head.matrixWorld, pose.transform.matrix, view.transform.matrix);
			// Robot computed C_T_B and B_T_link. Only W_T_C (latest HMD view)
			// and normal scene-graph/GPU rendering remain on Quest.
			const world = new Matrix4().compose(position, orientation, new Vector3(1, 1, 1))
				.multiply(eyes[view.eye]);
			const anchor = this.stereoModels.get(view.eye)!.anchor;
			world.premultiply(rootInverse).decompose(anchor.position, anchor.quaternion, anchor.scale);
			anchor.updateWorldMatrix(false, true);
		}
	}

	getWristPose(side: "left" | "right", position: Vector3, orientation: Quaternion) {
		if (!this.root.visible || !this.calibrated) return 0;
		const tcp = this.wrists.get(side)!;
		tcp.getWorldPosition(position);
		tcp.getWorldQuaternion(orientation).multiply(this.inverseGripperRotation);
		return this.root.scale.x;
	}
}
