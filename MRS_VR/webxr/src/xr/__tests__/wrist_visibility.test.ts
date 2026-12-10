import { describe, expect, it } from "vitest";
import { shouldShowWristWindow } from "../wrist_visibility";

const state = {
	gripValues: { left: 0, right: 0 },
	cameraConfig: { wrist_left: true, wrist_right: true },
	connectionStatus: "connected" as const,
	teleopPaused: false,
	teleopResumePending: false,
	teleopEngaged: true,
	workspaceHidden: false,
};

describe("independent wrist camera visibility", () => {
	it("hides both at rest and for trigger-only operation (no Grip)", () => {
		expect(shouldShowWristWindow(state, "left", true)).toBe(false);
		expect(shouldShowWristWindow(state, "right", true)).toBe(false);
	});
	it("shows each side independently and hides only the released side", () => {
		const left = { ...state, gripValues: { left: 0.8, right: 0 } };
		expect(shouldShowWristWindow(left, "left", true)).toBe(true);
		expect(shouldShowWristWindow(left, "right", true)).toBe(false);
		const both = { ...state, gripValues: { left: 0.8, right: 0.9 } };
		expect(shouldShowWristWindow(both, "left", true)).toBe(true);
		expect(shouldShowWristWindow(both, "right", true)).toBe(true);
		const right = { ...state, gripValues: { left: 0.5, right: 0.9 } };
		expect(shouldShowWristWindow(right, "left", true)).toBe(false);
		expect(shouldShowWristWindow(right, "right", true)).toBe(true);
	});
	it("requires tracking, connection and existing motion enable, and respects the camera toggle", () => {
		const active = { ...state, gripValues: { left: 1, right: 1 } };
		expect(shouldShowWristWindow(active, "left", false)).toBe(false);
		expect(shouldShowWristWindow({ ...active, teleopPaused: true }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, teleopResumePending: true }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, teleopEngaged: false }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, workspaceHidden: true }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, connectionStatus: "disconnected" }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, cameraConfig: { wrist_left: false, wrist_right: true } }, "left", true)).toBe(false);
		expect(shouldShowWristWindow({ ...active, cameraConfig: { wrist_left: false, wrist_right: true } }, "right", true)).toBe(true);
	});
});
