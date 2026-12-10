import { describe, expect, it } from "vitest";
import { Euler, Matrix4, Quaternion, Vector3 } from "three";
import { ImmersiveReference } from "../immersive_reference";

const rotation = (yaw: number, pitch = 0) => new Quaternion().setFromEuler(new Euler(pitch, yaw, 0, "YXZ"));
describe("immersive free-look reference", () => {
	it("keeps orientation constant while head position follows", () => {
		const reference = new ImmersiveReference();
		reference.capture(rotation(.2), 0, 0, 0);
		reference.updatePosition(new Vector3(0,1.5,0),0);
		reference.updateWorld();
		const before = new Quaternion().setFromRotationMatrix(reference.world);
		// A free turn changes the observer; only its position enters the update.
		reference.updatePosition(new Vector3(.1,1.5,0),0);
		reference.updateWorld();
		expect(before.angleTo(new Quaternion().setFromRotationMatrix(reference.world))).toBeLessThan(1e-7);
		expect(new Vector3().setFromMatrixPosition(reference.world).x).toBeCloseTo(.1);
	});
	it("cancels a changing parent transform exactly", () => {
		const reference = new ImmersiveReference();
		reference.capture(rotation(.2),0,0,0);
		reference.updatePosition(new Vector3(0,1.5,0),0);
		reference.updateWorld();
		for (const yaw of [-1,0,1]) {
			const parent = new Matrix4().compose(new Vector3(1,2,3),rotation(yaw,.2),new Vector3(1,1,1));
			const local = reference.toLocal(parent,new Matrix4());
			const rebuilt = parent.clone().multiply(local);
			rebuilt.elements.forEach((value,i)=>expect(value).toBeCloseTo(reference.world.elements[i],8));
		}
	});
	it("changes reference yaw only on explicit recapture", () => {
		const reference = new ImmersiveReference();
		reference.capture(rotation(0),0,0,0);
		reference.updateWorld();
		reference.capture(rotation(.7),0,0,0);
		reference.updateWorld();
		expect(new Quaternion().setFromRotationMatrix(reference.world).angleTo(rotation(.7))).toBeLessThan(1e-7);
	});
});
