// The robot's HTTPS/WSS server owns all edits. The renderer consumes only ACKs.
export type ArmMatrices = Record<"left" | "right", number[]>;
type AlignmentRegistration = {
	videoCalibrationId: string;
	leftHeadFromRectifiedEyeGL: number[] | null;
	rightHeadFromRectifiedEyeGL: number[] | null;
};
export type AppliedAlignment = {
	slot: "N17" | "N18" | "N19";
	nominal: ArmMatrices;
	matrices: ArmMatrices;
	registration: AlignmentRegistration;
};
export type AlignmentMode = "A" | "B" | "C" | "D";
export type AlignmentAxis = "x" | "y" | "z" | "rx" | "ry" | "rz";
export type AlignmentState = {
	active: boolean;
	revision: number;
	error: string | null;
	message?: string;
	locked: boolean;
	bypass: boolean;
	canUndo: boolean;
	matrices?: ArmMatrices;
	applied?: AppliedAlignment | null;
	distanceMm?: number;
	offsets?: Record<"left" | "right", {mm: number[]; deg: number[]}>;
};
export const alignment = {
	state: null as AlignmentState | null,
	applied: null as AppliedAlignment | null,
	pending: false,
	open: false,
	mode: "A" as AlignmentMode,
	slot: "N17",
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
	},
};

const sameMatrix = (a: number[] | null, b: number[] | null, tolerance: number) =>
	a !== null && b !== null && a.length === 16 && b.length === 16 && a.every((value, index) => Math.abs(value - b[index]) <= tolerance);

export function alignmentDisplayMatrices(nominal: ArmMatrices, registration: AlignmentRegistration) {
	if (alignment.state?.active) return alignment.state.bypass ? undefined : alignment.state.matrices;
	const applied = alignment.applied;
	if (!applied || applied.registration.videoCalibrationId !== registration.videoCalibrationId) return undefined;
	for (const key of ["leftHeadFromRectifiedEyeGL", "rightHeadFromRectifiedEyeGL"] as const) {
		if (!sameMatrix(applied.registration[key], registration[key], 0)) return undefined;
	}
	for (const side of ["left", "right"] as const) {
		if (!sameMatrix(applied.nominal[side], nominal[side], 1e-6)) return undefined;
	}
	return applied.matrices;
}
