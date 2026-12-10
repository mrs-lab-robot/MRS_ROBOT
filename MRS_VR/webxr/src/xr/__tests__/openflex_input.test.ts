import { describe, expect, it } from "vitest";
import {
	buildControllerDevice,
	canChangePoseMode,
	isEitherGripEngaged,
	makeVrConfig,
} from "../openflex_input";
import { useAppStore } from "../../lib/store";

const aimPose = {
	position: { x: 1, y: 2, z: 3 },
	orientation: { x: 0, y: 0, z: 0, w: 1 },
};
const gripPose = {
	position: { x: 4, y: 5, z: 6 },
	orientation: { x: 0, y: 0.5, z: 0, w: 0.866 },
};

describe("OpenFlex XR input contract", () => {
	it("keeps AIM and GRIP spaces distinct and preserves analogue trigger values", () => {
		expect(buildControllerDevice("left", aimPose, gripPose, {
			buttons: [{ pressed: false, touched: true, value: 0.37 }],
			axes: [0, 0, -0.2, 0.8],
		})).toEqual({
			role: "controller",
			handedness: "left",
			aimPose,
			gripPose,
			gamepad: {
				buttons: [{ pressed: false, touched: true, value: 0.37 }],
				axes: [0, 0, -0.2, 0.8],
			},
		});
	});

	it("does not send a control device when either pose space is missing", () => {
		expect(buildControllerDevice("right", aimPose, null, null)).toBeNull();
	});

	it("one grip engages one arm; switching mode requires both released", () => {
		expect(isEitherGripEngaged(0.7, 0.0)).toBe(true);
		expect(isEitherGripEngaged(0.0, 0.0)).toBe(false);
		expect(canChangePoseMode(0.51, 0)).toBe(false);
		expect(canChangePoseMode(0, 0.51)).toBe(false);
		expect(canChangePoseMode(0.5, 0.5)).toBe(true);
	});

	it("blocks mode changes while either analogue grip is squeezed", () => {
		useAppStore.getState().setGripValues(0.7, 0);
		expect(useAppStore.getState().setPoseMode("hand")).toBe(false);
		expect(useAppStore.getState().poseMode).toBe("gripper");
		useAppStore.getState().setGripValues(0, 0);
		expect(useAppStore.getState().setPoseMode("hand")).toBe(true);
		expect(useAppStore.getState().poseMode).toBe("hand");
		useAppStore.getState().setPoseMode("gripper");
	});

	it("sends exact chassis limits and active pose mode on reconnect", () => {
		expect(makeVrConfig("hand", 0.4, 0.8)).toEqual({
			type: "vr_config",
			data: { pose_mode: "hand", linear_speed: 0.4, angular_speed: 0.8 },
		});
	});
});
