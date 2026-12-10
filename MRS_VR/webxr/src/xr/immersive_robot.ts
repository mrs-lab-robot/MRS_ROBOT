import { Euler, Group, Matrix4, Mesh, Quaternion, Vector3, type Object3D } from "three";
import { ArticulatedRobot } from "./robot_feedback";
import armBases from "../../../config/immersive-arm-bases.json";

export class ImmersiveRobot {
	readonly root = new Group();
	private model: Object3D;
	private articulation: ArticulatedRobot;
	private wrists = new Map<"left" | "right", Object3D>();
	private headTransform = new Matrix4();
	private placement = new Matrix4();
	private parentTransform = new Matrix4();
	// In the head URDF frame +Y is forward and +Z is up. WebXR eyes use -Z/+Y.
	private headViewBasis = new Matrix4().makeRotationX(Math.PI / 2);
	private joints: Record<string, number> = {};
	private calibrated = false;
	private head: Object3D;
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
		// Retain the hidden URDF hierarchy for head-to-shoulder calibration;
		// only the two arm subtrees (including their own grippers) are rendered.
		const visibleMeshes = new Set<Object3D>();
		for (const side of ["left", "right"] as const) {
			this.model.getObjectByName(`openarmx_${side}_link0`)!.traverse((object) => {
				if (object instanceof Mesh) visibleMeshes.add(object);
			});
		}
		this.model.traverse((object) => {
			if (object instanceof Mesh) object.visible = visibleMeshes.has(object);
		});
		for (const side of ["left", "right"] as const) {
			const tcp = new Group();
			tcp.name = `${side}-immersive-tcp`;
			tcp.position.fromArray(gripper.userData.tcp_in_hand_m);
			this.model.getObjectByName(`openarmx_${side}_hand`)!.add(tcp);
			this.wrists.set(side, tcp);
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

	apply(joints: Record<string, number>) {
		Object.assign(this.joints, joints);
		// Head/lift values may seed the initial URDF transform, but must never
		// move the calibrated arm bases afterwards. Odometry is not applied.
		const measured = this.calibrated ? Object.fromEntries(Object.entries(joints).filter(
			([name]) => /^openarmx_(left|right)_(joint[1-7]|finger_joint[12])$/.test(name),
		)) : joints;
		this.articulation.apply(measured);
	}

	recenter() { this.calibrated = false; }

	update(head: Object3D, visible: boolean) {
		this.root.visible = visible;
		if (!visible) return;
		if (!this.calibrated) {
			this.root.position.set(0, 0, 0);
			this.root.quaternion.identity();
			this.root.scale.setScalar(1);
			this.articulation.apply(this.joints);
			this.root.updateWorldMatrix(true, true);
			// Cache the unchanged URDF head-to-arm-base relation at 1:1 scale.
			this.headTransform.copy(this.root.matrixWorld).invert()
				.multiply(this.head.matrixWorld).multiply(this.headViewBasis).invert();
			this.calibrated = true;
		}
		// Re-anchor to the live XR head pose every frame; joint feedback remains actual.
		head.updateWorldMatrix(true, false);
		this.placement.copy(this.headTransform).premultiply(head.matrixWorld);
		if (this.root.parent) {
			this.parentTransform.copy(this.root.parent.matrixWorld).invert();
			this.placement.premultiply(this.parentTransform);
		}
		this.placement.decompose(this.root.position, this.root.quaternion, this.root.scale);
		this.root.scale.setScalar(1);
		this.root.updateWorldMatrix(true, true);
	}

	getWristPose(side: "left" | "right", position: Vector3, orientation: Quaternion) {
		if (!this.root.visible || !this.calibrated) return 0;
		const tcp = this.wrists.get(side)!;
		tcp.getWorldPosition(position);
		tcp.getWorldQuaternion(orientation).multiply(this.inverseGripperRotation);
		return this.root.scale.x;
	}
}
