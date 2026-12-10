export type DevicePose = {
	position: { x: number; y: number; z: number };
	orientation: { x: number; y: number; z: number; w: number };
};

export type ControllerGamepad = {
	buttons: Array<{ pressed: boolean; touched: boolean; value: number }>;
	axes: number[];
};

export function buildControllerDevice(
	handedness: "left" | "right",
	aimPose: DevicePose | null,
	gripPose: DevicePose | null,
	gamepad: ControllerGamepad | null,
) {
	if (!aimPose || !gripPose || !gamepad) return null;
	return { role: "controller", handedness, aimPose, gripPose, gamepad };
}

export function isEitherGripEngaged(left: number, right: number): boolean {
	return left > 0.5 || right > 0.5;
}

export function canChangePoseMode(left: number, right: number): boolean {
	return !isEitherGripEngaged(left, right);
}

export function makeVrConfig(
	poseMode: "gripper" | "hand",
	linearSpeed: number,
	angularSpeed: number,
) {
	return {
		type: "vr_config" as const,
		data: {
			pose_mode: poseMode,
			linear_speed: linearSpeed,
			angular_speed: angularSpeed,
		},
	};
}
