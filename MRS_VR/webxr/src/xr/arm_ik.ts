import { Group, Matrix3, Matrix4, Quaternion, Vector3, type Object3D } from "three";
import limits from "../../../config/robot-joint-limits.json";

// Damped least-squares IK for one URDF seven-joint arm. This only edits the
// rendered model; it never publishes a motor command.
export class ArmIK {
	readonly tcp = new Group();
	active = false;
	private joints;
	private chain: Object3D;
	private inverse = new Matrix4();
	private inverseRotation = new Quaternion();
	private rotation = new Quaternion();
	private target = new Vector3();
	private targetRotation = new Quaternion();
	private position = new Vector3();
	private orientation = new Quaternion();
	private errorRotation = new Quaternion();
	private axis = new Vector3();
	private origin = new Vector3();
	private lever = new Vector3();
	private derivative = new Vector3();
	private jacobian = new Float64Array(42);
	private system = new Float64Array(9);
	private normal = new Matrix3();
	private rhs = new Vector3();
	private projected = new Vector3();
	private secondary = new Float64Array(7);
	private free = new Uint8Array(7);
	private error = new Float64Array(6);
	private delta = new Float64Array(7);

	constructor(private model: Object3D, side: "left" | "right", tcpOffset: number[]) {
		this.chain = model.getObjectByName(`openarmx_${side}_link0`)!;
		const definitions = model.userData.kinematics as { name: string; link: string; axis: number[] }[];
		this.joints = Array.from({ length: 7 }, (_, index) => {
			const name = `openarmx_${side}_joint${index + 1}`;
			const definition = definitions.find((joint) => joint.name === name)!;
			const node = model.getObjectByName(definition.link)!;
			const range = limits[name as keyof typeof limits];
			return { name, node, axis: new Vector3().fromArray(definition.axis).normalize(),
				zero: node.quaternion.clone(), value: 0, ...range };
		});
		this.tcp.position.fromArray(tcpOffset);
		this.tcp.name = `${side}-immersive-tcp`;
		model.getObjectByName(`openarmx_${side}_hand`)!.add(this.tcp);
	}

	seed(positions: Record<string, number>) {
		for (const joint of this.joints) {
			const value = positions[joint.name];
			if (Number.isFinite(value)) joint.value = Math.max(joint.lower, Math.min(joint.upper, value));
			joint.node.quaternion.copy(joint.zero).multiply(this.rotation.setFromAxisAngle(joint.axis, joint.value));
		}
	}

	solve(worldPosition: Vector3, worldOrientation: Quaternion) {
		this.model.updateWorldMatrix(true, false);
		this.inverse.copy(this.model.matrixWorld).invert();
		this.model.getWorldQuaternion(this.inverseRotation).invert();
		this.target.copy(worldPosition).applyMatrix4(this.inverse);
		this.targetRotation.copy(this.inverseRotation).multiply(worldOrientation);
		for (let iteration = 0; iteration < 12; iteration++) {
			this.chain.updateWorldMatrix(true, true);
			this.tcp.getWorldPosition(this.position).applyMatrix4(this.inverse);
			this.tcp.getWorldQuaternion(this.orientation).premultiply(this.inverseRotation);
			this.errorRotation.copy(this.orientation).invert().premultiply(this.targetRotation).normalize();
			const sign = this.errorRotation.w < 0 ? -1 : 1;
			const sine = Math.hypot(this.errorRotation.x, this.errorRotation.y, this.errorRotation.z);
			const angle = 2 * Math.atan2(sine, Math.abs(this.errorRotation.w));
			const factor = sine > 1e-9 ? sign * angle / sine : 2 * sign;
			this.error[0] = this.target.x - this.position.x;
			this.error[1] = this.target.y - this.position.y;
			this.error[2] = this.target.z - this.position.z;
			this.error[3] = this.errorRotation.x * factor;
			this.error[4] = this.errorRotation.y * factor;
			this.error[5] = this.errorRotation.z * factor;
			if (Math.hypot(this.error[0], this.error[1], this.error[2]) < 0.002 && angle < 0.02) break;
			for (let column = 0; column < 7; column++) {
				const joint = this.joints[column];
				joint.node.getWorldPosition(this.origin).applyMatrix4(this.inverse);
				joint.node.getWorldQuaternion(this.rotation).premultiply(this.inverseRotation);
				this.axis.copy(joint.axis).applyQuaternion(this.rotation);
				this.lever.copy(this.position).sub(this.origin);
				this.derivative.crossVectors(this.axis, this.lever);
				for (let row = 0; row < 3; row++) {
					this.jacobian[row * 7 + column] = this.derivative.getComponent(row);
					this.jacobian[(row + 3) * 7 + column] = this.axis.getComponent(row);
				}
			}
			// Position is the primary task. Improve orientation in its null space,
			// so an unreachable wrist rotation cannot pull the TCP away from the hand.
			for (let row = 0; row < 3; row++) {
				for (let column = 0; column < 3; column++) {
					let value = row === column ? 0.0004 : 0;
					for (let k = 0; k < 7; k++) value += this.jacobian[row * 7 + k] * this.jacobian[column * 7 + k];
					this.system[row * 3 + column] = value;
				}
			}
			const a = this.system;
			this.normal.set(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8]).invert();
			this.rhs.set(this.error[0], this.error[1], this.error[2]).applyMatrix3(this.normal);
			this.projected.set(0, 0, 0);
			const gain = Math.hypot(this.error[0], this.error[1], this.error[2]) < 0.03 ? 0.08 : 0;
			for (let column = 0; column < 7; column++) {
				let value = 0;
				for (let row = 3; row < 6; row++) value += this.jacobian[row * 7 + column] * this.error[row];
				const joint = this.joints[column];
				this.free[column] = Number(joint.value > joint.lower + 0.0001 && joint.value < joint.upper - 0.0001);
				this.secondary[column] = value * gain * this.free[column];
				this.projected.x += this.jacobian[column] * this.secondary[column];
				this.projected.y += this.jacobian[7 + column] * this.secondary[column];
				this.projected.z += this.jacobian[14 + column] * this.secondary[column];
			}
			// Joint limits also constrain the orientation null space: do not rely
			// on a saturated joint to cancel a secondary position displacement.
			for (let row = 0; row < 3; row++) {
				for (let column = 0; column < 3; column++) {
					let value = row === column ? 0.0004 : 0;
					for (let k = 0; k < 7; k++) value += this.jacobian[row * 7 + k] * this.jacobian[column * 7 + k] * this.free[k];
					this.system[row * 3 + column] = value;
				}
			}
			this.normal.set(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8]).invert();
			this.projected.applyMatrix3(this.normal);
			let maximum = 0;
			for (let column = 0; column < 7; column++) {
				const x = this.jacobian[column], y = this.jacobian[7 + column], z = this.jacobian[14 + column];
				const value = x * this.rhs.x + y * this.rhs.y + z * this.rhs.z + this.secondary[column]
					- (x * this.projected.x + y * this.projected.y + z * this.projected.z) * this.free[column];
				this.delta[column] = value;
				maximum = Math.max(maximum, Math.abs(value));
			}
			const step = maximum > 0.12 ? 0.12 / maximum : 1;
			for (let index = 0; index < 7; index++) {
				const joint = this.joints[index];
				joint.value = Math.max(joint.lower, Math.min(joint.upper, joint.value + this.delta[index] * step));
				joint.node.quaternion.copy(joint.zero).multiply(this.rotation.setFromAxisAngle(joint.axis, joint.value));
			}
		}
		this.chain.updateWorldMatrix(true, true);
	}
}
