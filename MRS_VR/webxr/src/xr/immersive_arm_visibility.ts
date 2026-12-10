import { Mesh, type Object3D } from "three";

/** Restrict the immersive overlay to the articulated links and their grippers.
 * link0 is a fixed parent of joint1, so never remove or hide the link0 group:
 * doing so would also break/hide the moving subtree. Only hide its visual meshes.
 */
export function selectMovingArmMeshes(model: Object3D): Set<Mesh> {
	const moving = new Set<Mesh>();
	for (const side of ["left", "right"] as const) {
		const firstMovingLink = model.getObjectByName(`openarmx_${side}_link1`);
		if (!firstMovingLink) throw new Error(`沉浸模型缺少 ${side} link1`);
		firstMovingLink.traverse(object => {
			if (object instanceof Mesh) moving.add(object);
		});
	}
	model.traverse(object => {
		if (object instanceof Mesh) object.visible = moving.has(object);
	});
	return moving;
}
