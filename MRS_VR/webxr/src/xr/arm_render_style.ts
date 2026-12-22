import type { Object3D } from "three";
import catalog from "./arm_render_styles.json";

export interface ArmRenderStyle {
	id: string;
	name: string;
	outline_color: string;
	fill_color: string;
	fill_opacity: number;
	outer_width_px: number;
	outer_opacity: number;
	joint_width_px: number;
	joint_opacity: number;
	joint_color?: string;
	crease_width_px: number;
	crease_opacity: number;
	major_crease_support_px?: number;
	required_support_pairs?: number;
	// Undefined disables geometry edges; -1 allows all depths, otherwise mm.
	raw_edge_max_depth_mm?: number;
	suppress_gripper_creases?: boolean;
	shading: number;
	halo_color?: string;
	halo_width_px?: number;
	halo_opacity?: number;
	right_outline_color?: string;
	right_fill_color?: string;
	joint_band_width_px?: number;
	joint_band_extra_opacity?: number;
}
export const ARM_RENDER_STYLES: readonly ArmRenderStyle[] = catalog.styles;
export const DEFAULT_ARM_RENDER_STYLE = ARM_RENDER_STYLES[0];

export function readArmRenderStyle(value: unknown): ArmRenderStyle | undefined {
	if (typeof value !== "object" || value === null) return;
	const data = value as { version?: unknown; profile?: unknown };
	if (data.version === 1) return ARM_RENDER_STYLES.find(style => style.id === data.profile);
}

/** The same URDF link has one ID even when it contains several material meshes
 * or is cloned for the other eye. IDs 17..26 belong to the robot's right arm.
 */
export function armPartId(object: Object3D): number {
	for (let node: Object3D | null = object; node; node = node.parent) {
		const match = /^openarmx_(left|right)_(link[1-7]|hand|left_finger|right_finger)$/.exec(node.name);
		if (!match) continue;
		const part = match[2];
		const id = part.startsWith("link") ? Number(part.slice(4))
			: part === "hand" ? 8 : part === "left_finger" ? 9 : 10;
		return id + (match[1] === "right" ? 16 : 0);
	}
	return 1;
}
