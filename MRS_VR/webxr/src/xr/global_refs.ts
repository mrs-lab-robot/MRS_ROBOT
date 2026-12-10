import type { ImmersiveRobot } from "./immersive_robot";
import type {
	CameraPanel,
	ControllerCameraPanel,
	DraggablePanel,
	Entity,
	WorkspacePanel,
} from "./panels";

// Global references store - populated at creation time, read by systems
// This avoids ECS query access during UI events which causes freezes

export const GlobalRefs = {
	immersiveRobot: null as ImmersiveRobot | null,
	immersiveL7rAssets: false,
	cameraPanels: new Map<string, CameraPanel>(),
	teleopPanelRoot: null as WorkspacePanel | null,
	cameraSettingsPanel: null as DraggablePanel | null,
	leftWristPanel: null as ControllerCameraPanel | null,
	rightWristPanel: null as ControllerCameraPanel | null,
	panelEntities: new Map<number, Entity>(),
};
