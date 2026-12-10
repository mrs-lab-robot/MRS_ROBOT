import type { MultiPointer } from "@iwsdk/core";
import type { Pointer } from "@pmndrs/pointer-events";
import { DoubleSide, type CircleGeometry, type Mesh, type MeshBasicMaterial, type Object3D, Quaternion, Vector3 } from "three";

// IWSDK 0.2.2 keeps its existing ray visual private; preserve that pointer's event routing.
type RayAccess = { ray: { visual: { cursor: Mesh<CircleGeometry, MeshBasicMaterial> }; pointer: Pointer } };
const position = new Vector3();
const origin = new Vector3();
const direction = new Vector3();
const orientation = new Quaternion();
const parentOrientation = new Quaternion();

export function updateControllerCursor(
	multiPointer: MultiPointer, raySpace: Object3D, head: Object3D,
	tracked: boolean, fallbackDistance: number,
) {
	const { ray } = multiPointer as unknown as RayAccess;
	const cursor = ray.visual.cursor;
	cursor.pointerEvents = "none";
	cursor.material.depthTest = false;
	cursor.material.depthWrite = false;
	if (cursor.material.side !== DoubleSide) {
		cursor.material.side = DoubleSide;
		cursor.material.needsUpdate = true;
	}
	cursor.renderOrder = Infinity;
	cursor.visible = tracked && ray.pointer.getEnabled();
	if (!cursor.visible) return;
	raySpace.getWorldPosition(origin);
	const hit = ray.pointer.getIntersection();
	if (hit && !hit.object.isVoidObject) {
		position.copy(hit.pointOnFace);
	} else {
		raySpace.getWorldQuaternion(orientation);
		direction.set(0, 0, -1).applyQuaternion(orientation);
		position.copy(origin).addScaledVector(direction, fallbackDistance);
	}
	const distance = position.distanceTo(origin);
	head.getWorldQuaternion(orientation);
	if (cursor.parent) {
		cursor.parent.worldToLocal(position);
		orientation.premultiply(cursor.parent.getWorldQuaternion(parentOrientation).invert());
	}
	cursor.position.copy(position);
	cursor.quaternion.copy(orientation);
	cursor.scale.setScalar(Math.max(0.5, distance));
	cursor.material.opacity = 1;
	cursor.updateMatrix();
}
