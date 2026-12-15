import { Euler, Group, LineSegments, Matrix4, Mesh, Quaternion, Vector3, type Object3D } from "three";
import { ImmersiveArmAppearance } from "./immersive_arm_appearance";
import { selectMovingArmMeshes } from "./immersive_arm_visibility";
import { ArticulatedRobot } from "./robot_feedback";
import armBases from "../../../config/immersive-arm-bases.json";
import { getHeadDisplayConfig, getHeadImmersiveConfig } from "./head_display_config";
import { readStereoRegistration, eyeWorldPosition, registeredModelWorld, previewYawCorrection, type StereoRegistration } from "./stereo_registration";
import { JointHistory } from "./joint_history";

export class ImmersiveRobot {
	readonly root = new Group();
	private model: Object3D;
	private articulation: ArticulatedRobot;
	private appearance = new ImmersiveArmAppearance();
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
	private maxJointGapUs = 100_000;
	private feedbackFresh = false;
	private preview = false;
	private previewTilt = 0;
	private previewD = 0;
	private previewReady: boolean | undefined;
	private gripperRotation = new Quaternion().setFromEuler(new Euler(Math.PI, 0, -Math.PI / 2));
	private inverseGripperRotation = this.gripperRotation.clone().invert();

	constructor(robot: Object3D, gripper: Object3D) {
		this.root.name = "openflex-immersive-robot";
		this.model = robot.clone(true);
		// URDF +Z is up and +X is forward; WebXR +Y is up and -Z is forward.
		this.model.rotation.set(-Math.PI / 2, 0, Math.PI / 2);
		this.root.add(this.model);
		this.applyIKArmBaseLayout();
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
			this.model.getObjectByName(`openarmx_${side}_hand`)!.add(tcp);
			this.wrists.set(side, tcp);
		}
		const display = getHeadDisplayConfig();
		const settings = getHeadImmersiveConfig();
        this.preview = settings.registration?.experimentalPreview === true;
        if (this.preview) {
            this.previewTilt = settings.registration.axisTiltDeg;
            this.previewD = settings.registration.axisDisplacementMm;
            console.warn('[MRS_VR] UNVALIDATED hand-eye preview', settings.registration.previewVariant);
        }
		// Measured placement is opt-in and requires a matching video mapping.
		if (display.source.layout === "equirectangular_sbs" && settings.dome.followHeadPosition &&
			settings.dome.forwardOffset === 0 && settings.registration?.timestampClock === "ros_system") {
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
			if (this.preview) {
                const pitch = this.model.getObjectByName('head_pitch_link');
                const yaw = this.model.getObjectByName('head_yaw_link');
                const validNode = (node: Object3D | undefined, xyz: number[]) => !!node && node.position.distanceTo(new Vector3().fromArray(xyz)) < 1e-5 && Math.abs(node.quaternion.w) > 0.999999;
                if (!Number.isFinite(this.previewTilt) || Math.abs(this.previewTilt) > 2 || !Number.isFinite(this.previewD) || Math.abs(this.previewD) > 25 ||
                    !validNode(pitch,[0.0001,0.0068,0.0395]) || !validNode(yaw,[0,-0.0026,0.0677]) || yaw?.parent !== pitch) {
                    console.error('Experimental hand-eye preview disabled: GLB head chain or correction mismatch');
                    this.stereo = null;
                }
            }
            if (this.stereo) for (const [side, layer] of [["left", 1], ["right", 2]] as const) {
				const clone = this.model.clone(true);
				const anchor = new Group();
				anchor.name = `registered-robot-${side}`;
				anchor.visible = false;
				clone.traverse(object => { if (object instanceof Mesh || object instanceof LineSegments) object.layers.set(layer); });
				anchor.add(clone);
				this.root.add(anchor);
				this.stereoModels.set(side, { anchor, articulation: new ArticulatedRobot(clone), head: clone.getObjectByName(this.stereo.headLink)! });
			}
		}
		this.root.traverse((object) => { object.pointerEvents = "none"; });
		this.root.visible = false;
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

	apply(joints: Record<string, number>, fresh = true, stamps?: unknown) {
		Object.assign(this.joints, joints);
		this.feedbackFresh = fresh;
		if (this.stereo && fresh) this.history.add(joints, stamps);
		else if (!fresh) this.history.clear();
		// Nominal fallback uses latest measured arm/head/lift feedback.
		// The calibrated clones are driven ONLY by capture-time samples.
		this.articulation.apply(joints);
	}

	dispose() {
		this.root.removeFromParent();
		this.appearance.dispose();
	}

	resetFeedback() { this.feedbackFresh = false; this.history.clear(); }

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
		if (!this.stereo || !this.stereoHead) { if (this.preview) this.model.visible = false; return; }
		const views = pose?.views;
		const sampled = fresh && this.feedbackFresh ?
			this.history.at(sourceTimestampUs, this.stereo.requiredJoints, this.maxJointGapUs) : null;
		const ready = Boolean(reference && pose && sampled &&
			views?.some(view => view.eye === "left") && views?.some(view => view.eye === "right"));
		// Keep independent nominal arms visible when measured alignment cannot
		// be used; never claim alignment with stale or incomplete feedback.
		this.model.visible = this.preview ? false : !ready;
        if (this.preview && this.previewReady !== ready) { this.previewReady = ready; console.warn('[MRS_VR] experimental registration', ready ? 'image-time joints matched' : 'hidden: waiting for matching video and joint states'); }
		for (const eye of this.stereoModels.values()) eye.anchor.visible = ready;
		if (!ready || !reference || !pose || !views || !sampled) return;
		head.updateWorldMatrix(true, false);
		const rootInverse = this.root.matrixWorld.clone().invert();
		const referenceRotation = new Quaternion().setFromRotationMatrix(reference);
		for (const view of views) {
			if (view.eye !== "left" && view.eye !== "right") continue;
			const eye = this.stereoModels.get(view.eye)!;
			// Evaluate BOTH arm and camera FK from the same image-time sample.
			eye.articulation.apply(sampled);
			eye.anchor.updateWorldMatrix(true, true);
			const modelFromHead = eye.anchor.matrixWorld.clone().invert().multiply(eye.head.matrixWorld);
            if (this.preview) modelFromHead.multiply(previewYawCorrection(sampled.openarmx_head_yaw_joint, this.previewTilt, this.previewD));
			const position = eyeWorldPosition(head.matrixWorld, pose.transform.matrix, view.transform.matrix);
			const world = registeredModelWorld(position, referenceRotation, modelFromHead, this.stereo.headFromEye[view.eye]);
			world.premultiply(rootInverse).decompose(eye.anchor.position, eye.anchor.quaternion, eye.anchor.scale);
			eye.anchor.updateWorldMatrix(false, true);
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
