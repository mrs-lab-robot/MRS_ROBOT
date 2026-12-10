import {
	EdgesGeometry, LineBasicMaterial, LineSegments, Mesh, MeshBasicMaterial, type BufferGeometry,
} from "three";

// A lightweight overlay: show the camera through the arms while retaining
// structural edges, rather than drawing a wireframe of every triangle.
// These materials belong only to this immersive view, not the source GLTF.
export const IMMERSIVE_ARM_OPACITY = 0.24;
export const IMMERSIVE_EDGE_OPACITY = 0.52;
export const IMMERSIVE_EDGE_ANGLE_DEG = 35;

export class ImmersiveArmAppearance {
	private readonly surface = new MeshBasicMaterial({
		color: 0xb6d8ef, transparent: true, opacity: IMMERSIVE_ARM_OPACITY,
		depthTest: true, depthWrite: false, toneMapped: false,
	});
	private readonly outline = new LineBasicMaterial({
		color: 0x7caed2, transparent: true, opacity: IMMERSIVE_EDGE_OPACITY,
		depthTest: true, depthWrite: false, toneMapped: false,
	});
	private readonly edges = new Map<BufferGeometry, EdgesGeometry>();

	apply(mesh: Mesh) {
		mesh.material = this.surface;
		mesh.renderOrder = 20;
		let geometry = this.edges.get(mesh.geometry);
		if (!geometry) {
			geometry = new EdgesGeometry(mesh.geometry, IMMERSIVE_EDGE_ANGLE_DEG);
			this.edges.set(mesh.geometry, geometry);
		}
		const edge = new LineSegments(geometry, this.outline);
		edge.name = `${mesh.name}-structural-outline`;
		edge.layers.mask = mesh.layers.mask;
		edge.renderOrder = 21;
		// Child of the visual mesh: follows every joint and inherits visibility.
		mesh.add(edge);
	}

	dispose() {
		for (const geometry of this.edges.values()) geometry.dispose();
		this.edges.clear();
		this.surface.dispose();
		this.outline.dispose();
	}
}
