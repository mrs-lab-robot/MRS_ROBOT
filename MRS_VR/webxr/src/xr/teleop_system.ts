import { createSystem, Quaternion, Vector3 } from "@iwsdk/core";
import { getClientId } from "../client_id";
import {
	type TeleopLifecycle,
	type TeleopSettings,
	type TeleopTelemetry,
	useAppStore,
} from "../lib/store";
import { alignment, type AlignmentState, type AppliedAlignment } from "./model_alignment";
import { setCameraViewsConfig } from "./camera_views";
import { GlobalRefs } from "./global_refs";
import {
	buildControllerDevice as buildOpenFlexDevice,
	makeVrConfig,
	isEitherGripEngaged,
	type DevicePose,
} from "./openflex_input";

export class TeleopSystem extends createSystem({}) {
	private ws: WebSocket | null = null;
	private frameCount = 0;
	private lastFpsTime = 0;
	private currentFps = 0;
	private lastSendTime = 0;
	private updateInterval = 0.01;
	private tempPosition = new Vector3();
	private tempQuaternion = new Quaternion();
	private lastConfig = "";
	public inputMode: string | null = null;
	private clientId = getClientId();
	private reconnectTimer: number | null = null;
	private reconnectAttempt = 0;
	private stopped = false;
	private denied = false;
	private unsubscribeStore: (() => void) | null = null;
	private xrSession: XRSession | null = null;
	private alignmentTimeout: number | null = null;
	private alignmentResumeSession: XRSession | null = null;

	init() {
		alignment.send = (command, resumeOnExit) => {
			if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
				alignment.error = "Not connected";
				return false;
			}
			const session = this.xrManager.getSession();
			const resume = command.action === "end" ? resumeOnExit :
				command.action === "live_arms" ? command.enabled === true :
				alignment.state?.liveArms === true && !useAppStore.getState().teleopPaused;
			this.alignmentResumeSession = resume &&
				!document.hidden && session?.visibilityState === "visible" ? session : null;
			// All edits release control and wait for ACK + fresh neutral input.
			useAppStore.getState().setTeleopPaused(true);
			this.sendRelease();
			alignment.pending = true;
			alignment.error = "";
			this.ws.send(JSON.stringify({ type: "model_alignment", data: command }));
			this.alignmentTimeout = window.setTimeout(() => {
				// No ACK: fail closed and reset the server's session via reconnect.
				alignment.error = "No alignment ACK; reconnecting";
				this.ws?.close();
			}, 5000);
			return true;
		};
		document.addEventListener("visibilitychange", this.onVisibilityChange);
		this.xrManager.addEventListener("sessionstart", this.onSessionChange);
		this.xrManager.addEventListener("sessionend", this.onSessionChange);
		this.onSessionChange();

		this.unsubscribeStore = useAppStore.subscribe((state, previous) => {
			this.updateInterval = 1 / state.advancedSettings.updateRate;
			if (state.teleopPaused && !previous.teleopPaused) this.sendRelease();
			if (state.poseMode !== previous.poseMode || state.teleopSettings !== previous.teleopSettings) {
				this.sendConfig();
			}
		});
		this.updateInterval =
			1 / useAppStore.getState().advancedSettings.updateRate;
	}

	connectWS() {
		useAppStore.getState().setConnectionStatus("connecting");
		this.setLifecycle(
			this.reconnectAttempt > 0 ? "reconnecting" : "connecting",
		);
		const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
		const wsUrl = `${protocol}//${window.location.host}/ws`;

		this.ws = new WebSocket(wsUrl);

		this.ws.onopen = () => {
			this.reconnectAttempt = 0;
			this.clearReconnectTimer();
			useAppStore.getState().setConnectionError("");
			this.lastConfig = "";
		};

		this.ws.onclose = () => {
			this.alignmentResumeSession = null;
			if (this.alignmentTimeout !== null) window.clearTimeout(this.alignmentTimeout);
			this.alignmentTimeout = null;
			if (alignment.blocked) useAppStore.getState().setTeleopPaused(true);
			alignment.disconnected();
			this.updateStatus(false);
			this.setLifecycle(this.denied ? "error" : this.stopped ? "disconnected" : "reconnecting");
			useAppStore.getState().setTeleopEngaged(false);
			useAppStore.getState().setGripValues(0, 0);
			if (!this.stopped && !this.denied) this.scheduleReconnect();
		};

		this.ws.onerror = (error) => {
			console.error("WS Error", error);
			this.setLifecycle("error");
		};

		this.ws.onmessage = (event) => {
			try {
				const message = JSON.parse(event.data);
				if (message.type === "model_alignment") {
					if (this.alignmentTimeout !== null) window.clearTimeout(this.alignmentTimeout);
					this.alignmentTimeout = null;
					const resumeSession = this.alignmentResumeSession;
					this.alignmentResumeSession = null;
					alignment.receive(message.data as AlignmentState);
					const session = this.xrManager.getSession();
					const state = useAppStore.getState();
					const resume = (!alignment.state?.active || alignment.state.liveArms === true) &&
						!alignment.state?.error && resumeSession !== null && resumeSession === session &&
						session?.visibilityState === "visible" && !document.hidden &&
						!state.workspaceHidden && state.headDisplay.mode === "immersive";
					if (!alignment.state?.active) {
						this.lastConfig = "";
						this.sendConfig();
					}
					// Unpausing enters the existing two-controller neutral gate.
					state.setTeleopPaused(!resume);
					if (!session && alignment.state?.active) alignment.command({action: "end"});
				} else if (message.type === "deny") {
					this.denied = true;
					useAppStore.getState().setConnectionError("另一个头显正在控制本体，请退出后重进");
					this.setLifecycle("error");
				} else if (message.type === "vr_config_status") {
					if (message.data?.accepted === false && (message.data.pose_mode === "gripper" || message.data.pose_mode === "hand")) {
						const { speed, turnSpeed } = useAppStore.getState().teleopSettings;
						this.lastConfig = JSON.stringify(makeVrConfig(message.data.pose_mode, speed, turnSpeed));
						useAppStore.setState({ poseMode: message.data.pose_mode });
						useAppStore.getState().setConnectionError("请先松开左右握把再切换模式");
					} else if (message.data?.accepted === true) {
						useAppStore.getState().setConnectionError("");
					}
				} else if (message.type === "config") {
					alignment.applied = (message.data?.alignment_applied as AppliedAlignment | undefined) ?? null;
					this.updateStatus(true);
					this.setLifecycle("connected");
					this.sendConfig();
					if (message.data?.input_mode) {
						this.inputMode = message.data.input_mode;
					}
					// Apply default speed from server if provided
					if (typeof message.data?.speed === "number") {
						useAppStore.getState().setTeleopSettings({
							speed: message.data.speed,
						});
					}
					const cameraViews = message.data?.camera_views;
					if (cameraViews) {
						useAppStore.getState().setAvailableCameras(Object.keys(cameraViews));
						setCameraViewsConfig(cameraViews);
					}
				}
			} catch (error) {
				console.warn("Failed to parse WS message", error);
			}
		};
	}

	private sendConfig() {
		if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
		const state = useAppStore.getState();
		const { speed, turnSpeed } = state.teleopSettings;
		const message = JSON.stringify(makeVrConfig(state.poseMode, speed, turnSpeed));
		if (message === this.lastConfig) return;
		this.ws.send(message);
		this.lastConfig = message;
	}

	public release() {
		this.alignmentResumeSession = null;
		if (this.alignmentTimeout !== null) window.clearTimeout(this.alignmentTimeout);
		this.alignmentTimeout = null;
		alignment.send = null;
		alignment.disconnected();
		this.stopped = true;
		this.sendRelease();
		this.ws?.close();
		this.clearReconnectTimer();
		this.unsubscribeStore?.();
		this.unsubscribeStore = null;
		document.removeEventListener("visibilitychange", this.onVisibilityChange);
		this.xrManager.removeEventListener("sessionstart", this.onSessionChange);
		this.xrManager.removeEventListener("sessionend", this.onSessionChange);
		this.xrSession?.removeEventListener("visibilitychange", this.onVisibilityChange);
		this.xrSession = null;
	}

	private sendRelease() {
		if (this.ws?.readyState === WebSocket.OPEN) {
			this.ws.send(JSON.stringify({ type: "openflex_release" }));
		}
	}

	private onVisibilityChange = () => {
		if (document.hidden || this.xrManager.getSession()?.visibilityState !== "visible") {
			this.alignmentResumeSession = null;
			this.sendRelease();
			if (alignment.blocked) useAppStore.getState().setTeleopPaused(true);
			useAppStore.getState().setGripValues(0, 0);
			useAppStore.getState().setTeleopEngaged(false);
		}
	};

	private onSessionChange = () => {
		this.xrSession?.removeEventListener("visibilitychange", this.onVisibilityChange);
		this.xrSession = this.xrManager.getSession();
		this.xrSession?.addEventListener("visibilitychange", this.onVisibilityChange);
		if (this.xrSession && !this.ws && !this.stopped) this.connectWS();
		this.onVisibilityChange();
		if (!this.xrSession && alignment.state?.active && !alignment.pending)
			alignment.command({action: "end"});
	};

	private scheduleReconnect() {
		if (this.reconnectTimer !== null) {
			return;
		}

		const delayMs = Math.min(3000 * 2 ** this.reconnectAttempt, 15000);
		this.reconnectAttempt += 1;

		this.reconnectTimer = window.setTimeout(() => {
			this.reconnectTimer = null;
			this.connectWS();
		}, delayMs);
	}

	private clearReconnectTimer() {
		if (this.reconnectTimer === null) {
			return;
		}
		window.clearTimeout(this.reconnectTimer);
		this.reconnectTimer = null;
	}

	private setLifecycle(lifecycle: TeleopLifecycle) {
		useAppStore.getState().setTeleopLifecycle(lifecycle);
	}

	updateStatus(connected: boolean) {
		useAppStore
			.getState()
			.setConnectionStatus(connected ? "connected" : "disconnected");
	}

	// biome-ignore lint/suspicious/noExplicitAny: legacy
	poseFromObject(object: any): DevicePose | null {
		if (!object?.getWorldPosition || !object?.getWorldQuaternion) {
			return null;
		}
		object.getWorldPosition(this.tempPosition);
		object.getWorldQuaternion(this.tempQuaternion);
		return {
			position: {
				x: this.tempPosition.x,
				y: this.tempPosition.y,
				z: this.tempPosition.z,
			},
			orientation: {
				x: this.tempQuaternion.x,
				y: this.tempQuaternion.y,
				z: this.tempQuaternion.z,
				w: this.tempQuaternion.w,
			},
		};
	}

	buildControllerDevice(
		handedness: "left" | "right",
		// biome-ignore lint/suspicious/noExplicitAny: legacy
		raySpace: any,
		// biome-ignore lint/suspicious/noExplicitAny: IWSDK scene object
		gripSpace: any,
		// biome-ignore lint/suspicious/noExplicitAny: legacy
		gamepad: any,
		isHandPrimary: boolean,
	) {
		if (isHandPrimary) {
			return null;
		}

		const rawGamepad = gamepad?.gamepad;
		const gamepadState = rawGamepad
			? {
				// biome-ignore lint/suspicious/noExplicitAny: legacy
				buttons: Array.from(rawGamepad.buttons).map((button: any) => ({
					pressed: button.pressed,
					touched: button.touched,
					value: button.value,
				})),
			axes: Array.from(rawGamepad.axes, (axis: unknown) => Number(axis)),
			}
			: null;
		return buildOpenFlexDevice(
			handedness,
			this.poseFromObject(raySpace),
			this.poseFromObject(gripSpace),
			gamepadState,
		);
	}

	update(_delta: number, time: number) {
		if (this.lastFpsTime === 0) {
			this.lastFpsTime = time;
		}

		this.frameCount += 1;
		if (time - this.lastFpsTime >= 1.0) {
			this.currentFps = Math.round(this.frameCount / (time - this.lastFpsTime));
			this.frameCount = 0;
			this.lastFpsTime = time;
		}

		const elapsed = time - this.lastSendTime;
		if (elapsed + 1e-9 < this.updateInterval) {
			return;
		}
		this.lastSendTime += Math.floor((elapsed + 1e-9) / this.updateInterval) * this.updateInterval;
		// biome-ignore lint/suspicious/noExplicitAny: legacy
		const input = (this as any).input ?? this.world.input;

		const appState = useAppStore.getState();
		const { speed, turnSpeed, precisionMode } = appState.teleopSettings;
		const teleopSettings: TeleopSettings = {
			speed,
			turnSpeed,
			precisionMode,
		};
		const state = this.gatherInputState(input, teleopSettings);
		const leftGrip = state?.devices.find((device) => device.handedness === "left")?.gamepad?.buttons[1]?.value ?? 0;
		const rightGrip = state?.devices.find((device) => device.handedness === "right")?.gamepad?.buttons[1]?.value ?? 0;
		appState.setGripValues(leftGrip, rightGrip);
		const liveArms = alignment.state?.active === true && alignment.state.liveArms === true;
		const controllers = state?.devices.filter((device) => device.role === "controller") ?? [];
		if (liveArms && !alignment.pending && !appState.teleopPaused &&
			(controllers.length !== 2 || appState.headDisplay.mode !== "immersive" ||
				appState.robotFeedback.status !== "live" ||
				!GlobalRefs.teleopPanelRoot?.immersiveRegistrationVideoReady || !alignment.f1Display)) {
			// Losing either controller, video, TF or immersive view stops live arms.
			// Explicitly re-enable in ALIGN after the failure has cleared.
			appState.setTeleopPaused(true);
			alignment.error = "Live input unavailable; enable arms again";
			return;
		}
		if (alignment.pending || (alignment.blocked && !liveArms) || appState.teleopPaused || appState.workspaceHidden) {
			appState.setTeleopEngaged(false);
			return;
		}
		if (appState.teleopResumePending) {
			const neutral = controllers.length === 2 && controllers.every((device) =>
				device.gamepad?.buttons.every((button) => !button.pressed && button.value < 0.1) &&
				device.gamepad.axes.every((axis) => Math.abs(axis) < 0.1));
			if (!neutral) {
				appState.setTeleopEngaged(false);
				return;
			}
			useAppStore.setState({ teleopResumePending: false });
			// The server arm-only gate must also receive this neutral frame.
			if (!liveArms) return;
		}
		appState.setTeleopEngaged(isEitherGripEngaged(leftGrip, rightGrip));

		const latency = state ? state.fetch_latency_ms : 0;
		const head = state?.devices.find((device) => device.role === "head");
		this.updateLocalStats(
			head?.pose ?? null,
			this.currentFps,
			latency,
			appState.setTeleopTelemetry,
		);

		if (!state || state.devices.length === 0) {
			this.sendRelease();
			return;
		}

		if (this.ws && this.ws.readyState === WebSocket.OPEN && this.ws.bufferedAmount < 65536) {
			this.ws.send(
				JSON.stringify({
					type: "xr_state",
					client_id: this.clientId,
					data: state,
				}),
			);
		}
	}

	updateLocalStats(
		_pose: DevicePose | null,
		fps: number,
		latency: number,
		setTeleopTelemetry: (telemetry: TeleopTelemetry) => void,
	) {
		const latencyMsValue = Number.isFinite(latency) ? latency : 0;
		setTeleopTelemetry({ fps, latencyMs: latencyMsValue });
	}

	// biome-ignore lint/suspicious/noExplicitAny: legacy
	gatherInputState(input: any, teleopSettings: TeleopSettings) {
		const session = this.xrManager.getSession();
		const frame = this.xrFrame;
		const referenceSpace = this.xrManager.getReferenceSpace();
		if (
			document.hidden || session?.visibilityState !== "visible" ||
			!frame || frame.session !== session || !referenceSpace ||
			!frame.getViewerPose(referenceSpace)
		) {
			return null;
		}

		const fetchStart = performance.now();
		const timestamp_unix_ms = Date.now();
		const devices: Array<{
			role: string;
			handedness: string;
			pose?: DevicePose;
			aimPose?: DevicePose;
			gripPose?: DevicePose;
			gamepad?: {
				buttons: Array<{ pressed: boolean; touched: boolean; value: number }>;
				axes: number[];
			};
		}> = [];

		// biome-ignore lint/suspicious/noExplicitAny: legacy
		const player = (this as any).player ?? this.world.player;
		const headPose = this.poseFromObject(player?.head);
		if (headPose) {
			devices.push({
				role: "head",
				handedness: "none",
				pose: headPose,
			});
		}

		for (const handedness of ["left", "right"] as const) {
			const gamepad = input?.gamepads?.[handedness];
			const source: XRInputSource | undefined = gamepad?.inputSource;
			if (
				!source || source.handedness !== handedness ||
				!Array.from(session.inputSources).includes(source) || !source.gripSpace ||
				!frame.getPose(source.targetRaySpace, referenceSpace) ||
				!frame.getPose(source.gripSpace, referenceSpace)
			) {
				continue;
			}
			const device = this.buildControllerDevice(
				handedness,
				player?.raySpaces?.[handedness],
				player?.gripSpaces?.[handedness],
				gamepad,
				Boolean(input?.isPrimary?.("hand", handedness)),
			);
			if (device) {
				devices.push(device);
			}
		}

		if (devices.length === 0) {
			return null;
		}

		const fetch_latency_ms = performance.now() - fetchStart;

		return {
			timestamp_unix_ms,
			devices,
			fps: this.currentFps,
			fetch_latency_ms,
			teleop_settings: teleopSettings,
		};
	}
}
