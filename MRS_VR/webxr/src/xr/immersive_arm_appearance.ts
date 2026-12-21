import { Box3, BoxGeometry, CylinderGeometry, Mesh, MeshBasicMaterial, SphereGeometry, Vector3, type Object3D } from "three";
import { selectMovingArmMeshes } from "./immersive_arm_visibility";

const UP = new Vector3(0, 1, 0);
const ARM_LINKS = ["link1", "link2", "link3", "link4", "link5", "link6", "link7"] as const;

/** Draw simple joint and link visuals on the existing articulated hierarchy. */
export class ImmersiveArmAppearance {
	private readonly jointGeometry = new SphereGeometry(0.027, 12, 8);
	private readonly linkGeometry = new CylinderGeometry(0.016, 0.016, 1, 10);
	private readonly gripperGeometry = new BoxGeometry(1, 1, 1);
	private readonly surface = new MeshBasicMaterial({
		color: 0xb6d8ef, transparent: true, opacity: 0.24,
		depthTest: true, depthWrite: false, toneMapped: false,
	});
	private readonly jointMaterial = new MeshBasicMaterial({
		color: 0xb6d8ef, transparent: true, opacity: 0.52,
		depthTest: true, depthWrite: false, toneMapped: false,
	});

	apply(model: Object3D) {
		const originalMeshes = selectMovingArmMeshes(model);
		model.updateWorldMatrix(true, true);
		for (const side of ["left", "right"] as const) {
			const prefix = `openarmx_${side}_`;
			const frame = (name: string) => {
				const node = model.getObjectByName(prefix + name);
				if (!node) throw new Error(`沉浸模型缺少 ${side} ${name}`);
				return node;
			};
			const links = ARM_LINKS.map(frame);
			const hand = frame("hand");
			const fingers = [frame("left_finger"), frame("right_finger")];
			links.forEach((link, index) => {
				const joint = new Mesh(this.jointGeometry, this.jointMaterial);
				joint.name = `${link.name}-joint-marker`;
				joint.renderOrder = 21;
				link.add(joint);
				this.addConnector(link, links[index + 1] ?? hand);
			});

			// Fit the palm and each moving finger separately to preserve their
			// visible reach and opening. Exclude the finger subtrees from the palm.
			this.addGripperBlock(hand, originalMeshes, fingers);
			for (const finger of fingers) this.addGripperBlock(finger, originalMeshes);
		}
		for (const mesh of originalMeshes) mesh.visible = false;
	}

	private addConnector(link: Object3D, next: Object3D) {
		const offset = link.worldToLocal(next.getWorldPosition(new Vector3()));
		const length = offset.length();
		// A fixed wrist attachment can share its parent joint centre.
		if (length < 1e-6) return;
		const connector = new Mesh(this.linkGeometry, this.surface);
		connector.name = `${link.name}-link-connector`;
		connector.position.copy(offset).multiplyScalar(0.5);
		connector.quaternion.setFromUnitVectors(UP, offset.normalize());
		connector.scale.y = length;
		connector.renderOrder = 20;
		link.add(connector);
	}

	private addGripperBlock(link: Object3D, meshes: ReadonlySet<Mesh>, excluded: readonly Object3D[] = []) {
		const bounds = new Box3();
		const linkFromWorld = link.matrixWorld.clone().invert();
		link.traverse(object => {
			if (!(object instanceof Mesh) || !meshes.has(object)) return;
			for (let ancestor = object.parent; ancestor && ancestor !== link; ancestor = ancestor.parent) {
				if (excluded.includes(ancestor)) return;
			}
			if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
			const box = object.geometry.boundingBox;
			if (box) bounds.union(box.clone().applyMatrix4(linkFromWorld.clone().multiply(object.matrixWorld)));
		});
		if (bounds.isEmpty()) return;

		const block = new Mesh(this.gripperGeometry, this.surface);
		block.name = `${link.name}-gripper-block`;
		bounds.getCenter(block.position);
		bounds.getSize(block.scale);
		block.renderOrder = 20;
		link.add(block);
	}

	dispose() {
		this.jointGeometry.dispose();
		this.linkGeometry.dispose();
		this.gripperGeometry.dispose();
		this.surface.dispose();
		this.jointMaterial.dispose();
	}
}
