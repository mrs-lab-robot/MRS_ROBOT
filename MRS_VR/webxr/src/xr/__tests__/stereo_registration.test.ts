import { describe, expect, it } from "vitest";
import { Matrix4, Quaternion, Vector3 } from "three";
import { equirectangularUV, eyeWorldPosition, readRigidMatrix, readStereoRegistration, registeredModelWorld } from "../stereo_registration";

describe("stereo registration geometry", () => {
	it("uses the video direction and correct SBS half", () => {
		expect(equirectangularUV(new Vector3(0, 0, -1), 160, 120, "left")).toEqual({u: 0.25, v: 0.5});
		expect(equirectangularUV(new Vector3(0, 0, -1), 160, 120, "right")).toEqual({u: 0.75, v: 0.5});
		expect(equirectangularUV(new Vector3(1, 0, 0), 160, 120, "left")).toBeNull();
	});
	it("rejects scaled and reflected transforms", () => {
		expect(readRigidMatrix([2,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1])).toBeNull();
		expect(readRigidMatrix([-1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1])).toBeNull();
		expect(readStereoRegistration({enabled: true}, "")).toBeNull();
	});
	it("rejects unmatched calibration identifiers", () => {
		const config = {enabled: true, videoCalibrationId: "a", headLink: "head", requiredJoints: ["joint"],
			leftHeadFromRectifiedEyeGL: [1,0,0,-0.05, 0,1,0,0, 0,0,1,0, 0,0,0,1],
			rightHeadFromRectifiedEyeGL: [1,0,0,0.05, 0,1,0,0, 0,0,1,0, 0,0,0,1]};
		expect(readStereoRegistration(config, "b")).toBeNull();
		expect(readStereoRegistration(config, "a")).not.toBeNull();
	});
	it("maps each calibrated optical centre to its own XR eye once", () => {
		const head = new Matrix4().makeTranslation(0, 1, 0);
		const camera = new Matrix4().makeTranslation(-0.05, 0, 0);
		const eye = new Vector3(-0.03, 1.5, 0);
		const world = registeredModelWorld(eye, new Quaternion(), head, camera);
		const p = new Vector3().setFromMatrixPosition(head.clone().multiply(camera)).applyMatrix4(world);
		expect(p.distanceTo(eye)).toBeLessThan(1e-10);
	});
	it("maps reference-space eye offsets into the viewer world frame", () => {
		const viewer = new Matrix4().makeTranslation(0, 1, 0);
		const eye = new Matrix4().makeTranslation(0.03, 1, 0);
		const world = new Matrix4().makeTranslation(2, 1, 0);
		expect(eyeWorldPosition(world, viewer.elements, eye.elements).distanceTo(new Vector3(2.03, 1, 0))).toBeLessThan(1e-10);
	});
});
