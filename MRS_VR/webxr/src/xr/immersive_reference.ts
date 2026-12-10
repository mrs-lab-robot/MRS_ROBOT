import { Euler, Matrix4, Quaternion, Vector3 } from "three";

// One world-space direction anchor for both immersive video and robot.
// HMD orientation is read ONLY when capturing/recentering the anchor.
export class ImmersiveReference {
	readonly world = new Matrix4();
	private orientation = new Quaternion();
	private position = new Vector3();
	private offset = new Vector3();
	private euler = new Euler(0, 0, 0, "YXZ");
	private unit = new Vector3(1, 1, 1);

	capture(headRotation: Quaternion, pitchDeg: number, yawDeg: number, rollDeg: number) {
		const yaw = this.euler.setFromQuaternion(headRotation, "YXZ").y;
		this.euler.set(pitchDeg * Math.PI / 180, yaw + yawDeg * Math.PI / 180,
			rollDeg * Math.PI / 180, "YXZ");
		this.orientation.setFromEuler(this.euler);
	}

	updatePosition(headPosition: Vector3, forwardOffset: number) {
		this.offset.set(0, 0, -forwardOffset).applyQuaternion(this.orientation);
		this.position.copy(headPosition).add(this.offset);
	}

	updateWorld() {
		this.world.compose(this.position, this.orientation, this.unit);
	}

	// Re-evaluate against the CURRENT parent every frame. A rotating XR
	// entity parent must not rotate the captured world-space reference.
	toLocal(parentWorld: Matrix4, target: Matrix4) {
		return target.copy(parentWorld).invert().multiply(this.world);
	}
}
