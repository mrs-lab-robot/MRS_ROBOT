import { MeshBasicMaterial, type Mesh } from "three";

// Use the original GLTF surfaces with a single unlit translucent material.
// Leaving out per-mesh edge lines keeps the video and arm contours readable.
export const IMMERSIVE_ARM_OPACITY = 0.32;

export class ImmersiveArmAppearance {
	private readonly surface = new MeshBasicMaterial({
		color: 0xb6d8ef, transparent: true, opacity: IMMERSIVE_ARM_OPACITY,
		depthTest: true, depthWrite: false, toneMapped: false,
	});

	apply(mesh: Mesh) {
		mesh.material = this.surface;
		mesh.renderOrder = 20;
	}

	dispose() {
		this.surface.dispose();
	}
}
