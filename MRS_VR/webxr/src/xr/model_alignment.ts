// The robot's HTTPS/WSS server owns all edits. The renderer consumes only ACKs.
export type ArmMatrices = Record<"left" | "right", number[]>;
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
	distanceMm?: number;
	offsets?: Record<"left" | "right", {mm: number[]; deg: number[]}>;
};
export const alignment = {
	state: null as AlignmentState | null,
	pending: false,
	open: false,
	mode: "A" as AlignmentMode,
	slot: "N17",
	error: "",
	send: null as ((command: Record<string, unknown>) => boolean) | null,
	get blocked() { return this.pending || this.state?.active === true; },
	command(command: Record<string, unknown>) {
		if (this.pending) return false;
		return this.send?.(command) ?? false;
	},
	receive(state: AlignmentState) {
		this.pending = false;
		this.state = state;
		this.error = state.error || state.message || "";
		if (!state.active && !state.error) this.open = false;
	},
	disconnected() {
		if (this.blocked) this.error = "Disconnected; control remains paused";
		this.pending = false;
		this.state = null;
	},
};
