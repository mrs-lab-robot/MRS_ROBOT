// The robot's HTTPS/WSS server owns all edits. The renderer consumes only ACKs.
export type ArmSide = "left" | "right";
export type BaseSpacingMm = 150;
export type ArmMatrices = Record<ArmSide, number[]>;
export type Endpoints = Record<ArmSide, {wristDeg: number; gripper: number[]}>;
type AlignmentRegistration = {
	videoCalibrationId: string;
	calibrationIdentity?: string;
	calibrationProfile?: string;
	leftHeadFromRectifiedEyeGL: number[] | null;
	rightHeadFromRectifiedEyeGL: number[] | null;
};
export type AppliedAlignment = {
	nominal: ArmMatrices;
	matrices: ArmMatrices;
	baseSpacingMm?: BaseSpacingMm;
	endpoints?: Endpoints;
	registration: AlignmentRegistration;
};
export type AlignmentMode = "A" | "B" | "C" | "D" | "E";
export type AlignmentAxis = "x" | "y" | "z" | "rx" | "ry" | "rz";
export type AlignmentState = {
	active: boolean;
	liveArms?: boolean;
	revision: number;
	error: string | null;
	message?: string;
	locked: boolean;
	bypass: boolean;
	canUndo: boolean;
	dirty?: boolean;
	matrices?: ArmMatrices;
	endpoints?: Endpoints;
	endpointOffsets?: Record<ArmSide, {wristDeg: number; mm: number[]; deg: number[]}>;
	applied?: AppliedAlignment | null;
	distanceMm?: number;
	baseSpacingMm?: BaseSpacingMm;
	offsets?: Record<"left" | "right", {mm: number[]; deg: number[]}>;
};
export type F1AlignmentDisplay = {
    distanceMm: number;
    baseSpacingMm: BaseSpacingMm;
    revision: number | null;
    source: string;
};
export const alignment = {
    f1Display: null as F1AlignmentDisplay | null,
	state: null as AlignmentState | null,
	applied: null as AppliedAlignment | null,
	pending: false,
	open: false,
	mode: "A" as AlignmentMode,
	side: "left" as ArmSide,
	error: "",
	send: null as ((command: Record<string, unknown>, resumeOnExit: boolean) => boolean) | null,
	get blocked() { return this.pending || this.state?.active === true; },
	command(command: Record<string, unknown>, resumeOnExit = false) {
		if (this.pending) return false;
		return this.send?.(command, resumeOnExit) ?? false;
	},
	receive(state: AlignmentState) {
		this.pending = false;
		this.state = state;
		this.applied = state.applied ?? null;
		this.error = state.error || state.message || "";
		if (!state.active && !state.error) this.open = false;
	},
	disconnected() {
		if (this.blocked) this.error = "Disconnected; control remains paused";
		this.pending = false;
		this.state = null;
		this.applied = null;
        this.f1Display = null;
	},
};

const sameMatrix = (a: number[] | null, b: number[] | null, tolerance: number) =>
	a !== null && b !== null && a.length === 16 && b.length === 16 && a.every((value, index) => Math.abs(value - b[index]) <= tolerance);

export function alignmentDisplay(nominal: ArmMatrices, registration: AlignmentRegistration) {
	// The server reply contains the chosen clean reference during Compare,
	// including the 150 mm reference and zero endpoint offsets.
	if (alignment.state?.active) return alignment.state;
	const applied = alignment.applied;
	if (!applied || applied.registration.videoCalibrationId !== registration.videoCalibrationId ||
		applied.registration.calibrationIdentity !== registration.calibrationIdentity ||
		applied.registration.calibrationProfile !== registration.calibrationProfile) return undefined;
	for (const key of ["leftHeadFromRectifiedEyeGL", "rightHeadFromRectifiedEyeGL"] as const) {
		if (!sameMatrix(applied.registration[key], registration[key], 0)) return undefined;
	}
	for (const side of ["left", "right"] as const) {
		if (!sameMatrix(applied.nominal[side], nominal[side], 1e-6)) return undefined;
	}
	return applied;
}
