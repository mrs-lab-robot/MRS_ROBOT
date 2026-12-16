import { Matrix4, Quaternion, Vector3 } from "three";

export type StereoRegistration = {
	headLink: string;
	requiredJoints: string[];
	headFromEye: Record<"left" | "right", Matrix4>;
};

// Row-major proper rigid transforms in metres; no estimated extrinsics.
export function readRigidMatrix(value: unknown): Matrix4 | null {
	if (!Array.isArray(value) || value.length !== 16 ||
		!value.every(x => typeof x === "number" && Number.isFinite(x))) return null;
	const a = value as number[];
	const epsilon = 1e-5;
	if (Math.abs(a[12]) > epsilon || Math.abs(a[13]) > epsilon ||
		Math.abs(a[14]) > epsilon || Math.abs(a[15] - 1) > epsilon) return null;
	const matrix = new Matrix4().set(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7],
		a[8], a[9], a[10], a[11], a[12], a[13], a[14], a[15]);
	const x = new Vector3(), y = new Vector3(), z = new Vector3();
	matrix.extractBasis(x, y, z);
	if ([x, y, z].some(v => Math.abs(v.lengthSq() - 1) > epsilon) ||
		Math.abs(x.dot(y)) > epsilon || Math.abs(x.dot(z)) > epsilon ||
		Math.abs(y.dot(z)) > epsilon || Math.abs(matrix.determinant() - 1) > epsilon) return null;
	return matrix;
}

export function readStereoRegistration(value: unknown, producerId: string): StereoRegistration | null {
	if (!value || typeof value !== "object") return null;
	const c = value as Record<string, unknown>;
	if (c.enabled !== true || !producerId || c.videoCalibrationId !== producerId ||
		typeof c.headLink !== "string" || !c.headLink ||
		!Array.isArray(c.requiredJoints) || !c.requiredJoints.length ||
		!c.requiredJoints.every(x => typeof x === "string" && x.length > 0)) return null;
	const left = readRigidMatrix(c.leftHeadFromRectifiedEyeGL);
	const right = readRigidMatrix(c.rightHeadFromRectifiedEyeGL);
	if (!left || !right) return null;
	if (new Vector3().setFromMatrixPosition(left).distanceTo(new Vector3().setFromMatrixPosition(right)) < 1e-6) return null;
	return { headLink: c.headLink, requiredJoints: c.requiredJoints as string[], headFromEye: { left, right } };
}

// WebXR matrices are column-major. Map each eye into the viewer world frame.
export function eyeWorldPosition(worldFromViewer: Matrix4, referenceFromViewer: ArrayLike<number>, referenceFromEye: ArrayLike<number>): Vector3 {
	const viewerFromReference = new Matrix4().fromArray(Array.from(referenceFromViewer)).invert();
	const worldFromEye = worldFromViewer.clone().multiply(viewerFromReference)
		.multiply(new Matrix4().fromArray(Array.from(referenceFromEye)));
	return new Vector3().setFromMatrixPosition(worldFromEye);
}

// W_T_model = W_T_eyeDirection * inverse(model_T_head * head_T_rectifiedEyeGL).
export function registeredModelWorld(position: Vector3, orientation: Quaternion, modelFromHead: Matrix4, headFromEye: Matrix4): Matrix4 {
	return new Matrix4().compose(position, orientation, new Vector3(1, 1, 1))
		.multiply(modelFromHead.clone().multiply(headFromEye).invert());
}

// Correction is calibration data in the nominal yaw link frame; URDF is unchanged.
export function headAxisCorrection(yaw: number, tiltDeg: number, displacementMm: number): Matrix4 {
	return new Matrix4().makeRotationZ(-yaw)
		.multiply(new Matrix4().makeTranslation(0, displacementMm / 1000, 0))
		.multiply(new Matrix4().makeRotationY(tiltDeg * Math.PI / 180))
		.multiply(new Matrix4().makeRotationZ(yaw));
}

export function equirectangularUV(direction: Vector3, horizontalDeg: number, verticalDeg: number, eye: "left" | "right") {
	if (direction.lengthSq() === 0 || horizontalDeg <= 0 || verticalDeg <= 0) return null;
	const lambda = Math.atan2(direction.x, -direction.z);
	const phi = Math.atan2(direction.y, Math.hypot(direction.x, direction.z));
	const u = lambda / (horizontalDeg * Math.PI / 180) + 0.5;
	const v = phi / (verticalDeg * Math.PI / 180) + 0.5;
	if (u < 0 || u > 1 || v < 0 || v > 1) return null;
	return { u: u * 0.5 + (eye === "right" ? 0.5 : 0), v };
}
