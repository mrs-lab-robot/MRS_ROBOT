import type { AppState } from "../lib/store";

type WristControlState = Pick<AppState, "gripValues" | "cameraConfig" | "connectionStatus" |
	"teleopPaused" | "teleopResumePending" | "teleopEngaged" | "workspaceHidden">;

// Use the existing teleop state (the same >0.5 threshold as the control protocol).
// Trigger alone never enables an arm. This is a UI gate, not a new motion enable.
export function shouldShowWristWindow(state: WristControlState, side: "left" | "right", tracked: boolean): boolean {
	return tracked && state.connectionStatus === "connected" &&
		!state.teleopPaused && !state.teleopResumePending && !state.workspaceHidden &&
		state.teleopEngaged && state.cameraConfig[`wrist_${side}`] !== false &&
		state.gripValues[side] > 0.5;
}
