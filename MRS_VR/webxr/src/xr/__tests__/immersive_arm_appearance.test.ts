import { BoxGeometry, Group, Mesh, MeshBasicMaterial, Vector3 } from "three";
import { describe, expect, it } from "vitest";
import { ImmersiveArmAppearance } from "../immersive_arm_appearance";

describe("simplified immersive arm appearance", () => {
	it("replaces detailed visuals with joint-aligned links and moving gripper blocks on the clone", () => {
		const source = new Group();
		source.rotation.set(0.25, -0.4, 0.12);
		const geometry = new BoxGeometry(0.03, 0.02, 0.06);
		const material = new MeshBasicMaterial();
		const addFrame = (parent: Group, name: string) => {
			const node = new Group();
			node.name = name;
			const detail = new Mesh(geometry, material);
			detail.name = `${name}_visual_0`;
			detail.position.z = 0.03;
			node.add(detail);
			parent.add(node);
			return node;
		};

		for (const side of ["left", "right"]) {
			const prefix = `openarmx_${side}_`;
			let previous = addFrame(source, prefix + "link0");
			previous.position.x = side === "left" ? -0.031 : 0.031;
			for (let number = 1; number <= 7; number++) {
				const link = addFrame(previous, prefix + "link" + number);
				link.position.set(0.01, number % 2 ? 0.07 : -0.06, 0.11);
				link.rotation.set(0.11, 0.2, -0.15);
				previous = link;
			}
			const hand = addFrame(previous, prefix + "hand");
			for (const side of ["left", "right"]) {
				const finger = addFrame(hand, prefix + side + "_finger");
				finger.position.y = side === "left" ? 0.05 : -0.05;
			}
		}

		const clone = source.clone(true);
		const tracked: Group[] = [];
		clone.traverse(node => { if (node instanceof Group) tracked.push(node); });
		const before = tracked.map(node => node.getWorldPosition(new Vector3()));
		const appearance = new ImmersiveArmAppearance();
		appearance.apply(clone);
		tracked.forEach((node, i) => expect(node.getWorldPosition(new Vector3()).distanceTo(before[i])).toBeLessThan(1e-9));

		for (const side of ["left", "right"]) {
			const prefix = `openarmx_${side}_`;
			for (let number = 1; number <= 7; number++) {
				const link = clone.getObjectByName(prefix + "link" + number)!;
				const next = clone.getObjectByName(prefix + (number < 7 ? "link" + (number + 1) : "hand"))!;
				expect(link.getObjectByName(link.name + "-joint-marker")?.position.length()).toBe(0);
				const connector = link.getObjectByName(link.name + "-link-connector");
				if (next.position.length() > 0) {
					expect(connector?.localToWorld(new Vector3(0, -0.5, 0)).distanceTo(link.getWorldPosition(new Vector3()))).toBeLessThan(1e-9);
					expect(connector?.localToWorld(new Vector3(0, 0.5, 0)).distanceTo(next.getWorldPosition(new Vector3()))).toBeLessThan(1e-9);
				}
			}
			const hand = clone.getObjectByName(prefix + "hand")!;
			const palm = hand.getObjectByName(hand.name + "-gripper-block")!;
			expect(palm.scale.y).toBeCloseTo(0.02);
			const finger = clone.getObjectByName(prefix + "left_finger")!;
			const jaw = finger.getObjectByName(finger.name + "-gripper-block")!;
			expect(jaw.parent).toBe(finger);
			expect(jaw.scale.z).toBeCloseTo(0.06);
			expect(jaw.position.z).toBeCloseTo(0.03);
			const before = jaw.getWorldPosition(new Vector3());
			finger.position.y += 0.01;
			expect(jaw.getWorldPosition(new Vector3()).distanceTo(before)).toBeCloseTo(0.01);
		}

		const eye = clone.clone(true);
		expect(eye.getObjectByName("openarmx_right_link7-joint-marker")).toBeInstanceOf(Mesh);
		source.traverse(node => {
			if (node instanceof Mesh) {
				expect(node.visible).toBe(true);
				expect(node.material).toBe(material);
				expect(clone.getObjectByName(node.name)?.visible).toBe(false);
			}
		});
		appearance.dispose();
		geometry.dispose();
		material.dispose();
	});
});
