import { MeshBasicMaterial, type Mesh } from "three";

// Keep only a faint neutral fill behind the per-eye silhouette.
export const IMMERSIVE_ARM_OPACITY = 0.10;

export class ImmersiveArmAppearance {
	readonly surface = new MeshBasicMaterial({
		color: 0xd3d5d3, transparent: true, opacity: IMMERSIVE_ARM_OPACITY,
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
