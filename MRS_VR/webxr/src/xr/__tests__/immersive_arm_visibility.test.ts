import { BoxGeometry, Group, Mesh, MeshBasicMaterial, Vector3 } from "three";
import { describe, expect, it } from "vitest";
import { selectMovingArmMeshes } from "../immersive_arm_visibility";

describe("immersive fixed motor visibility", () => {
	it("hides the two link0 visual meshes without removing frames or affecting moving links/TCP", () => {
		const model = new Group();
		const geometry = new BoxGeometry();
		const material = new MeshBasicMaterial();
		const motorMeshes: Mesh[] = [];
		const movingMeshes: Mesh[] = [];
		const tcps: Group[] = [];
		const baseGroups: Group[] = [];
		for (const side of ["left", "right"] as const) {
			const base = new Group();
			base.name = `openarmx_${side}_link0`;
			base.position.x = side === "left" ? -0.031 : 0.031;
			model.add(base);
			baseGroups.push(base);
			for (let index = 0; index < 2; index++) {
				const motor = new Mesh(geometry, material);
				motor.name = `${base.name}_visual_${index}`;
				base.add(motor);
				motorMeshes.push(motor);
			}
			const first = new Group();
			first.name = `openarmx_${side}_link1`;
			first.position.z = 0.058;
			base.add(first);
			const arm = new Mesh(geometry, material);
			first.add(arm);
			movingMeshes.push(arm);
			const gripper = new Group();
			gripper.name = `openarmx_${side}_hand`;
			gripper.position.z = 0.3;
			first.add(gripper);
			const finger = new Mesh(geometry, material);
			gripper.add(finger);
			movingMeshes.push(finger);
			const tcp = new Group();
			tcp.position.z = 0.08;
			gripper.add(tcp);
			tcps.push(tcp);
		}
		const before = tcps.map(tcp => tcp.getWorldPosition(new Vector3()));
		const selected = selectMovingArmMeshes(model);
		expect(selected.size).toBe(4);
		for (const motor of motorMeshes) expect(motor.visible).toBe(false);
		for (const mesh of movingMeshes) {
			expect(mesh.visible).toBe(true);
			expect(selected.has(mesh)).toBe(true);
		}
		for (const base of baseGroups) {
			expect(base.visible).toBe(true);
			expect(base.parent).toBe(model);
		}
		for (let index = 0; index < tcps.length; index++) {
			expect(tcps[index].getWorldPosition(new Vector3()).distanceTo(before[index])).toBe(0);
		}
		geometry.dispose();
		material.dispose();
	});
	it("rejects an incompatible model instead of silently hiding all arms", () => {
		expect(() => selectMovingArmMeshes(new Group())).toThrow("left link1");
	});
});
