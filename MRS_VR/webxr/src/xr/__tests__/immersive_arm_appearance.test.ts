import { BoxGeometry, Group, LineSegments, Mesh, MeshBasicMaterial } from "three";
import { describe, expect, it } from "vitest";
import { ImmersiveArmAppearance, IMMERSIVE_ARM_OPACITY, IMMERSIVE_EDGE_OPACITY } from "../immersive_arm_appearance";

describe("immersive-only arm appearance", () => {
	it("uses transparent surfaces and structural edges without changing original assets", () => {
		const source = new Mesh(new BoxGeometry(), new MeshBasicMaterial({ color: 0x111111 }));
		const original = source.material;
		const clone = source.clone();
		const appearance = new ImmersiveArmAppearance();
		appearance.apply(clone);
		expect(source.material).toBe(original);
		expect(source.material.opacity).toBe(1);
		expect(clone.material).not.toBe(original);
		expect(clone.material.transparent).toBe(true);
		expect(clone.material.opacity).toBe(IMMERSIVE_ARM_OPACITY);
		expect(clone.material.depthWrite).toBe(false);
		const outline = clone.children[0] as LineSegments;
		expect(outline).toBeInstanceOf(LineSegments);
		expect(outline.material).toHaveProperty("opacity", IMMERSIVE_EDGE_OPACITY);
		expect(outline.material).toHaveProperty("depthWrite", false);
		expect(outline.geometry.getAttribute("position").count).toBe(24);
		expect(outline.renderOrder).toBeGreaterThan(clone.renderOrder);
		const parent = new Group();
		parent.add(clone);
		const eye = parent.clone(true);
		expect(eye.children[0].children[0]).toBeInstanceOf(LineSegments);
		appearance.dispose();
		source.geometry.dispose();
		original.dispose();
	});
});
