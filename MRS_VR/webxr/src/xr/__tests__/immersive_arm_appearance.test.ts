import { BoxGeometry, Group, Mesh, MeshBasicMaterial, Vector3 } from "three";
import { describe, expect, it } from "vitest";
import { ImmersiveArmAppearance, IMMERSIVE_ARM_OPACITY } from "../immersive_arm_appearance";

describe("immersive-only arm appearance", () => {
	it("changes only the cloned mesh material and render order", () => {
		const geometry = new BoxGeometry(0.04, 0.06, 0.12);
		const original = new MeshBasicMaterial({ color: 0x111111 });
		const source = new Mesh(geometry, original);
		source.position.set(0.03, -0.02, 0.21);
		source.quaternion.setFromAxisAngle(new Vector3(0, 0, 1), 0.3);
		source.scale.set(0.7, 0.9, 1.1);

		const clone = source.clone();
		const appearance = new ImmersiveArmAppearance();
		appearance.apply(clone);

		expect(source.material).toBe(original);
		expect(source.material.opacity).toBe(1);
		expect(source.renderOrder).toBe(0);
		expect(clone.geometry).toBe(geometry);
		expect(clone.position.equals(source.position)).toBe(true);
		expect(clone.quaternion.equals(source.quaternion)).toBe(true);
		expect(clone.scale.equals(source.scale)).toBe(true);
		expect(clone.visible).toBe(source.visible);
		expect(clone.children.length).toBe(0);
		expect(clone.material).not.toBe(original);
		expect(clone.material.transparent).toBe(true);
		expect(clone.material.opacity).toBe(IMMERSIVE_ARM_OPACITY);
		expect(clone.material.depthTest).toBe(true);
		expect(clone.material.depthWrite).toBe(false);

		const parent = new Group();
		parent.add(clone);
		const eye = parent.clone(true);
		const eyeMesh = eye.children[0] as Mesh;
		expect(eyeMesh.geometry).toBe(geometry);
		expect(eyeMesh.material).toBe(clone.material);
		expect(eyeMesh.quaternion.equals(source.quaternion)).toBe(true);
		expect(eyeMesh.children.length).toBe(0);
		appearance.dispose();
		geometry.dispose();
		original.dispose();
	});
});
