import { tickVideoDiagnostics } from "./video_diagnostics";
import { presentVideoFrames } from "./video";
import { createSystem, PanelDocument, PanelUI, type UIKitDocument } from "@iwsdk/core";
import { getPointerById, type PointerEvent as XRPointerEvent } from "@pmndrs/pointer-events";
import { type Object3D, Vector3 } from "three";
import { useAppStore } from "../lib/store";
import { collectionPhaseLabel, collectionTime, requestCollection, type CollectionAction } from "./collection";
import { GlobalRefs } from "./global_refs";
import { getHeadImmersiveConfig } from "./head_display_config";
import { alignment, type AlignmentAxis } from "./model_alignment";
import { headWindowDimensions } from "./head_window";
import type { Slider } from "@pmndrs/uikit-horizon";

type ExposureState = {
 mode: "auto" | "fixed"; enabled: boolean; target_luma: number;
 fixed_exposure_ms: number; min_exposure_ms: number; max_exposure_ms: number;
 current_exposure_ms: number; hardware_min_exposure_ms: number; hardware_max_exposure_ms: number;
 update_interval: number; exposure_step_ms: number;
};
type ExposureField = "target_luma" | "fixed_exposure_ms" | "min_exposure_ms" | "max_exposure_ms" | "update_interval" | "exposure_step_ms";
type ExposureSettings = Pick<ExposureState, ExposureField | "mode">;
type ExposureDisplayMode = "panel" | "immersive";
const exposureProfileStorageKey = "mrs-vr-mode-exposure";
const alignmentAxes = ["x", "y", "z", "rx", "ry", "rz"] as const;
const alignmentStepAxes = [...alignmentAxes, "j7"] as const;
const alignmentModes = ["A", "B", "C", "D", "E"] as const;
const alignmentSides = ["left", "right"] as const;
const alignmentSpacings = [150] as const;

function alignmentButtonColor(id: string) {
	if (id.startsWith("alignment-mode-")) return id === `alignment-mode-${alignment.mode}` ? 0x50665d : 0x44535f;
	if (id.startsWith("alignment-side-")) return id === `alignment-side-${alignment.side}` ? 0x50665d : 0x44535f;
	if (id === "alignment-open") return 0x35434e;
	return 0x44535f;
}
const exposureSliders = [
 ["target", "target_luma", "", "auto"], ["fixed", "fixed_exposure_ms", "ms", "fixed"],
 ["minimum", "min_exposure_ms", "ms", "auto"], ["maximum", "max_exposure_ms", "ms", "auto"],
 ["interval", "update_interval", "s", "auto"], ["step", "exposure_step_ms", "ms", "auto"],
] as const;

export class PanelSystem extends createSystem({
	teleopPanel: { required: [PanelUI, PanelDocument] },
}) {
	private documents = new Map<number, UIKitDocument>();
	private lastDisplay = "";
	private displayElapsed = 0;
	private displayedProperties = new Map<string, unknown>();
	private lastWristImmersive: boolean | null = null;
	private lastWorkspaceHidden: boolean | null = null;
	private confirmation: { action: CollectionAction; revision: string } | null = null;
	private exposureState: ExposureState | null = null;
 private exposureDraft: Partial<ExposureSettings> = {};
 private exposureDragging: ExposureField | null = null;
 private exposureSettingsOpen = false;
 private exposureModalOpen = false;
 private lastHeadMode = useAppStore.getState().headDisplay.mode;
 private exposureProfiles: Partial<Record<ExposureDisplayMode, ExposureSettings>> = {};
 private exposureActiveMode: ExposureDisplayMode | null = null;
 private exposureRevision = 0;
 private exposureReading = false;
 private exposurePollElapsed = 0;
	private exposurePending = false;
	private exposureMessage = "连接中";
	private drag: { pointerId: number; offset: Vector3; direction: Vector3; distance: number; target: XRPointerEvent["target"]; root: Object3D } | null = null;

	init() {
        try {
            const stored = JSON.parse(localStorage.getItem(exposureProfileStorageKey) || "{}");
            for (const mode of ["panel", "immersive"] as const) {
                const profile = stored[mode];
                if (profile && ["auto", "fixed"].includes(profile.mode) &&
                    exposureSliders.every(([, field]) => Number.isFinite(profile[field])))
                    this.exposureProfiles[mode] = this.exposureSettings(profile);
            }
        } catch { /* Browser storage may be unavailable. */ }
		this.queries.teleopPanel.subscribe("qualify", (entity) => {
			const document = PanelDocument.data.document[entity.index] as UIKitDocument;
			if (!document) return;
			this.documents.set(entity.index, document);
			this.lastDisplay = "";
			this.displayedProperties.clear();
			this.lastWristImmersive = null;
			this.lastWorkspaceHidden = null;
			document.getElementById("panel-content")?.setProperties({
				fontFamilies: { mrs: { 400: "./fonts/mrs-vr.json", 700: "./fonts/mrs-vr.json" } }, fontFamily: "mrs",
			});
			const name = entity.object3D!.name.replace("openflex-panel-", "");
			if (name === "console") void this.readExposure();
			const cameraLabels: Record<string, string> = { head: "头部", wrist_left: "左手", wrist_right: "右手" };
			if (cameraLabels[name]) document.getElementById("camera-label")?.setProperties({ text: cameraLabels[name] });
			const refreshAlignmentSelection = () => {
				for (const id of [...alignmentModes.map(m => `alignment-mode-${m}`), ...alignmentSides.map(s => `alignment-side-${s}`)])
					document.getElementById(id)?.setProperties({backgroundColor: alignmentButtonColor(id)});
			};
			const alignmentGripsHeld = () => alignment.state?.liveArms === true &&
				(useAppStore.getState().gripValues.left > .5 || useAppStore.getState().gripValues.right > .5);
			const onClick = (id: string, action: () => void) => {
				const button = document.getElementById(id);
				const pressed = new Set<number>();
				// ALIGN uses plain containers instead of the kit Button's retained
				// hover/active state. Only selectors have a persistent highlight.
				const paint = (down = false) => {
					if (id.startsWith("alignment-")) button?.setProperties({
						backgroundColor: down ? 0x7e9e8c : alignmentButtonColor(id)
					});
				};
				paint();
				button?.addEventListener("pointerdown", (event) => {
					if (event.button !== 0 || (id.startsWith("alignment-") && alignmentGripsHeld())) return;
					pressed.add(event.pointerId);
					paint(true);
					event.currentTarget.setPointerCapture(event.pointerId);
				});
				button?.addEventListener("pointerup", (event) => {
					event.currentTarget.releasePointerCapture(event.pointerId);
					if (event.button === 0 && pressed.delete(event.pointerId) &&
						(!id.startsWith("alignment-") || !alignmentGripsHeld())) action();
					paint(pressed.size > 0);
				});
				button?.addEventListener("pointercancel", (event) => {
					pressed.delete(event.pointerId);
					event.currentTarget.releasePointerCapture(event.pointerId);
					paint(pressed.size > 0);
				});
				if (id.startsWith("alignment-"))
					button?.addEventListener("pointerleave", () => paint());
				this.cleanupFuncs.push(() => { pressed.clear(); paint(); });
			};
			onClick("recenter-button", () => { if (useAppStore.getState().headDisplay.mode === "panel") this.recenter(); });
			onClick("head-display-button", () => {
				if (alignment.blocked || alignment.open) return;
				const state = useAppStore.getState();
				state.setHeadDisplay({ mode: state.headDisplay.mode === "panel" ? "immersive" : "panel" });
			});
			onClick("exposure-down", () => { void this.changeExposure(-10); });
			onClick("exposure-up", () => { void this.changeExposure(10); });
            onClick("exposure-open", () => this.openExposure(false));
            onClick("exposure-open-immersive", () => { if (useAppStore.getState().headDisplay.mode === "immersive") this.openExposure(true); });
            onClick("exposure-close", () => this.closeExposure());
            onClick("exposure-save", () => { void this.saveExposureDraft(); });
            for (const mode of ["auto", "fixed"] as const) onClick(`exposure-${mode}`, () => {
                if (!this.exposureState || this.exposurePending) return;
                this.exposureDraft.mode = mode;
                this.exposureMessage = "";
            });
            for (const [id, field, unit, mode] of exposureSliders) {
                const slider = document.getElementById(`exposure-slider-${id}`) as Slider | null;
                if (!slider) continue;
                slider.track.setProperties({backgroundColor:0x526570});
                slider.progress.setProperties({backgroundColor:0x7e9e8c});
                slider.thumb.setProperties({backgroundColor:0xb6cdbf,width:28,height:28,minWidth:28,borderRadius:14});
                slider.thumbText.setProperties({display:"none"});
                slider.leftLabel.setProperties({color:0xafbec9,fontSize:20});
                slider.rightLabel.setProperties({color:0xafbec9,fontSize:20});
                slider.setProperties({
                    valueFormat: value => unit ? `${value.toFixed(1)} ${unit}` : String(Math.round(value)),
                    onValueChange: value => {
                        if (!this.exposureState || this.exposurePending || (this.exposureDraft.mode ?? this.exposureState.mode) !== mode) return;
                        const rounded = unit ? Math.round(value * 10) / 10 : Math.round(value);
                        this.exposureDragging = field;
                        this.exposureDraft[field] = rounded;
                        this.exposureMessage = "";
                        slider.setProperties({value:rounded});
                    },
                });
                slider.addEventListener("pointerdown", (event) => {
                    GlobalRefs.teleopPanelRoot?.interactionPointers.add(entity.index + ":" + event.pointerId);
                });
                slider.addEventListener("pointerup", (event) => {
                    GlobalRefs.teleopPanelRoot?.interactionPointers.delete(entity.index + ":" + event.pointerId);
                    if (this.exposureDragging !== field) return;
                    this.exposureDragging = null;

                });
                slider.addEventListener("pointercancel", (event) => {
                    GlobalRefs.teleopPanelRoot?.interactionPointers.delete(entity.index + ":" + event.pointerId);
                    this.exposureDragging = null;

                });
            }
			const closeAlignment = (resumeOnExit: boolean) => {
				if (alignment.pending) return;
				if (alignment.state?.active) alignment.command({action: "end"}, resumeOnExit);
				else alignment.open = false;
			};
			onClick("alignment-open", () => {
				if (alignment.open) {
					closeAlignment(false);
					return;
				}
				this.closeExposure();
				alignment.open = true;
				GlobalRefs.teleopPanelRoot?.placeAlignmentPanel();
				const nominal = GlobalRefs.immersiveRobot?.alignmentGeometry();
				const config = getHeadImmersiveConfig();
				if (!nominal || !config.calibration?.videoReady) {
					alignment.error = "Select calibration, restart video, refresh";
					return;
				}
				alignment.command({action: "begin", nominal, registration: config.registration});
			});
			onClick("alignment-close", () => closeAlignment(true));
			for (const mode of alignmentModes)
				onClick(`alignment-mode-${mode}`, () => { alignment.mode = mode; refreshAlignmentSelection(); });
			for (const side of alignmentSides)
				onClick(`alignment-side-${side}`, () => { alignment.side = side; refreshAlignmentSelection(); });
            // A spacing choice is a command, not a persistent toggle.
            // Dispatch on the actual press (no dependency on a captured
            // pointer-up after the ACK changes the interactive panel).
            for (const mm of alignmentSpacings) {
                const button = document.getElementById(`alignment-spacing-${mm}`);
                if (!button) continue;
                let flash: number | undefined;
                button.addEventListener("pointerdown", (event) => {
                    if (event.button !== 0 || !alignment.state?.active || alignment.pending || alignmentGripsHeld()) return;
                    if (!alignment.command({action: "set_base_spacing", spacing_mm: mm})) return;
                    if (flash !== undefined) window.clearTimeout(flash);
                    button.setProperties({backgroundColor: 0x7e9e8c});
                    flash = window.setTimeout(() => {
                        button.setProperties({backgroundColor: 0x44535f});
                        flash = undefined;
                    }, 180);
                });
                this.cleanupFuncs.push(() => {
                    if (flash !== undefined) window.clearTimeout(flash);
                    button.setProperties({backgroundColor: 0x44535f});
                });
            }
			for (const axis of alignmentStepAxes) for (const [suffix, step] of [["minus", -1], ["plus", 1]] as const)
				onClick(`alignment-${axis}-${suffix}`, () => {
					if (alignment.state?.active && !alignment.state.bypass &&
						useAppStore.getState().robotFeedback.status === "live" &&
						GlobalRefs.teleopPanelRoot?.immersiveRegistrationVideoReady)
						alignment.command({action: "step", mode: alignment.mode, side: alignment.side, axis, step});
				});
			onClick("alignment-live_arms", () => {
				const state = useAppStore.getState();
				if (!alignment.state?.active || alignment.pending) return;
				const enabled = !alignment.state.liveArms || state.teleopPaused;
				if (enabled && (state.robotFeedback.status !== "live" ||
					!GlobalRefs.teleopPanelRoot?.immersiveRegistrationVideoReady ||
					!GlobalRefs.immersiveRobot?.tfMode || !alignment.f1Display)) return;
				alignment.command({action: "live_arms", enabled});
			});
			for (const action of ["bypass", "undo", "reset", "restore_distance", "restore_layout", "transfer_left", "save"] as const)
				onClick(`alignment-${action}`, () => {
					if (alignment.state?.active) {
						if (action === "transfer_left" && alignment.state.bypass) return;
						if (action === "reset" && alignment.mode === "E")
							alignment.command({action: "reset_endpoint", side: alignment.side});
                        else if (action === "save") {
                            if (alignment.state.bypass) return;
                            const f1 = GlobalRefs.immersiveRobot?.tfMode === true;
                            const rendered = alignment.f1Display;
                            if (f1 && (!rendered || rendered.source !== "editing" || rendered.revision !== alignment.state.revision ||
                                rendered.baseSpacingMm !== alignment.state.baseSpacingMm ||
                                alignment.state.distanceMm === undefined ||
                                Math.abs(rendered.distanceMm - alignment.state.distanceMm) > .011)) return;
                            alignment.command({action, expected_revision: alignment.state.revision,
                                expected_spacing_mm: alignment.state.baseSpacingMm});
                        }
						else alignment.command({action});
					}
				});
			onClick("teleop-toggle", () => {
				if (alignment.blocked) return;
				const state = useAppStore.getState();
				state.setTeleopPaused(!state.teleopPaused);
			});
			onClick("workspace-visibility-button", () => {
				this.endDrag();
				const state = useAppStore.getState();
				state.setWorkspaceHidden(!state.workspaceHidden);
				if (state.workspaceHidden) this.recenter();
			});
			onClick("follow-mode-button", () => {
				this.endDrag();
				const workspace = GlobalRefs.teleopPanelRoot;
				if (workspace) workspace.mode = workspace.mode === "manual" ? "follow" : "manual";
			});
			onClick("video-nearer-button", () => {
				const workspace = GlobalRefs.teleopPanelRoot;
				if (workspace && useAppStore.getState().headDisplay.mode === "panel") workspace.setVideoDistance(workspace.videoDistance - headWindowDimensions().distanceStep);
			});
			onClick("video-farther-button", () => {
				const workspace = GlobalRefs.teleopPanelRoot;
				if (workspace && useAppStore.getState().headDisplay.mode === "panel") workspace.setVideoDistance(workspace.videoDistance + headWindowDimensions().distanceStep);
			});
			const content = document.getElementById("panel-content");
			if (name === "dock" || name === "console" || name === "exposure" || name === "alignment") {
				content?.addEventListener("pointerdown", (event) => {
					if (getPointerById(event.pointerId)?.getPointerCapture())
						GlobalRefs.teleopPanelRoot?.interactionPointers.add(`${entity.index}:${event.pointerId}`);
				});
				for (const type of ["pointerup", "pointercancel"] as const) content?.addEventListener(type, (event) => {
					GlobalRefs.teleopPanelRoot?.interactionPointers.delete(`${entity.index}:${event.pointerId}`);
				});
			} else content?.setProperties({ pointerEvents: "none" });
			for (const mode of ["gripper", "hand"] as const) onClick(`${mode}-mode-button`, () => {
				const state = useAppStore.getState();
				if (state.connectionStatus === "connected") state.setPoseMode(mode);
			});
			for (const [key, prefix] of [["speed", "speed"], ["turnSpeed", "turn-speed"]] as const) {
				for (const [suffix, amount] of [["down", -0.05], ["up", 0.05]] as const) onClick(`${prefix}-${suffix}`, () => {
					const state = useAppStore.getState();
					if (state.teleopEngaged || state.connectionStatus !== "connected") return;
					state.setTeleopSettings({ [key]: Math.max(0, Math.min(2, Math.round((state.teleopSettings[key] + amount) * 100) / 100)) });
				});
			}
			const handle = document.getElementById("workspace-drag-handle");
			handle?.addEventListener("pointerdown", (event) => {
				const workspace = GlobalRefs.teleopPanelRoot;
				const root = workspace?.entity.object3D;
				if (!root || !workspace || useAppStore.getState().teleopEngaged || this.drag || event.button !== 0) return;
				event.stopPropagation();
				workspace.mode = "manual";
				this.drag = {
					pointerId: event.pointerId, target: event.target, root,
					offset: root.getWorldPosition(new Vector3()).sub(event.point),
					direction: event.point.clone().sub(event.pointerPosition).normalize().applyQuaternion(event.pointerQuaternion.clone().invert()),
					distance: event.point.distanceTo(event.pointerPosition),
				};
				workspace.dragging = true;
				event.target.setPointerCapture(event.pointerId);
			});
			handle?.addEventListener("pointermove", (event) => {
				const root = this.drag?.root;
				if (!this.drag || event.pointerId !== this.drag.pointerId || !root) return;
				if (useAppStore.getState().teleopEngaged) { this.endDrag(); return; }
				root.position.copy(this.drag.direction).applyQuaternion(event.pointerQuaternion).multiplyScalar(this.drag.distance).add(event.pointerPosition).add(this.drag.offset);
				if (root.parent) root.parent.worldToLocal(root.position);
			});
			for (const name of ["pointerup", "pointercancel"] as const) handle?.addEventListener(name, (event) => {
				if (event.pointerId === this.drag?.pointerId) this.endDrag();
			});
			this.cleanupFuncs.push(() => this.endDrag());
			onClick("exit-xr-button", () => this.world.exitXR());
			onClick("collection-primary", () => {
				const state = useAppStore.getState();
				const action = this.primaryAction();
				if (action && !state.collectionPending) void requestCollection(action, state.collection.revision);
			});
			for (const action of ["redo", "stop"] as const) {
				onClick(`collection-${action}`, () => {
					const state = useAppStore.getState();
					if (state.collectionPending || !state.collection.actions.includes(action)) return;
					this.confirmation = { action, revision: state.collection.revision };
				});
			}
			onClick("confirm-cancel", () => { this.confirmation = null; });
			onClick("confirm-accept", () => {
				const confirmation = this.confirmation;
				this.confirmation = null;
				if (confirmation) void requestCollection(confirmation.action, confirmation.revision);
			});
			for (const [side, key] of [["head", "head"], ["left", "wrist_left"], ["right", "wrist_right"]] as const) {
				onClick(`${side}-camera-button`, () => {
					const state = useAppStore.getState();
					state.setCameraEnabled(key, !state.getCameraEnabled(key));
				});
			}
		});
		this.queries.teleopPanel.subscribe("disqualify", (entity) => {
			this.documents.delete(entity.index);
			const pointers = GlobalRefs.teleopPanelRoot?.interactionPointers;
			if (pointers) for (const key of pointers) if (key.startsWith(`${entity.index}:`)) pointers.delete(key);
		});
	}

	private primaryAction() {
		const { actions } = useAppStore.getState().collection;
		return (["save", "next", "start"] as const).find((action) => actions.includes(action));
	}

    private openExposure(modal: boolean) {
        const mode = useAppStore.getState().headDisplay.mode;
        this.exposureDraft = { ...(this.exposureProfiles[mode] ??
            (this.exposureState ? this.exposureSettings(this.exposureState) : {})) };
        this.exposureDragging = null;
        this.exposureMessage = "";
        this.exposureModalOpen = modal;
        this.exposureSettingsOpen = !modal;
        GlobalRefs.teleopPanelRoot?.setExposurePanelOpen(modal);
        void this.readExposure();
    }

    private releasePanelPointers(index: number | undefined) {
        const pointers = GlobalRefs.teleopPanelRoot?.interactionPointers;
        if (!pointers || index === undefined) return;
        const prefix = index + ":";
        for (const key of [...pointers]) {
            if (!key.startsWith(prefix)) continue;
            const pointer = getPointerById(Number(key.slice(prefix.length)));
            if (pointer?.getPointerCapture()) {
                pointer.cancel({ timeStamp: performance.now() });
                pointer.setCapture(undefined);
            }
            pointers.delete(key);
        }
    }

    private closeExposure() {
        this.releasePanelPointers(GlobalRefs.teleopPanelRoot?.exposurePanel.index);
        this.releasePanelPointers(GlobalRefs.teleopPanelRoot?.panelEntity.index);
        this.exposureMessage = "";
        this.exposureSettingsOpen = false;
        this.exposureModalOpen = false;
        this.exposureDraft = {};
        this.exposureDragging = null;
        GlobalRefs.teleopPanelRoot?.setExposurePanelOpen(false);
    }

    private exposureSettings(state: ExposureSettings): ExposureSettings {
        const { mode, target_luma, fixed_exposure_ms, min_exposure_ms, max_exposure_ms,
            update_interval, exposure_step_ms } = state;
        return { mode, target_luma, fixed_exposure_ms, min_exposure_ms, max_exposure_ms,
            update_interval, exposure_step_ms };
    }

    private rememberExposure(mode: ExposureDisplayMode, state: ExposureSettings) {
        this.exposureProfiles[mode] = this.exposureSettings(state);
        try { localStorage.setItem(exposureProfileStorageKey, JSON.stringify(this.exposureProfiles)); }
        catch { /* Keep mode settings in memory when browser storage is unavailable. */ }
    }

    private async saveExposureDraft() {
        if ((!this.exposureModalOpen && !this.exposureSettingsOpen) || !this.exposureState || this.exposurePending) return;
        const mode = useAppStore.getState().headDisplay.mode;
        const settings = this.exposureSettings({ ...this.exposureState, ...this.exposureDraft });
        if (settings.min_exposure_ms >= settings.max_exposure_ms) {
            this.exposureMessage = "曝光上下限无效";
            return;
        }
        if (await this.sendExposure(settings, mode) && useAppStore.getState().headDisplay.mode === mode &&
            (this.exposureModalOpen || this.exposureSettingsOpen)) {
            this.exposureDraft = { ...this.exposureProfiles[mode] };
            this.exposureMessage = "已保存";
        }
    }

    private async readExposure() {
        if (this.exposureReading || this.exposurePending) return;
        this.exposureReading = true;
        const revision = this.exposureRevision;
        try {
            const response = await fetch("/api/head-exposure", {cache:"no-store"});
            const result = await response.json();
            if (revision !== this.exposureRevision) return;
            if (!response.ok || !result.enabled) throw new Error(result.error || "相机未就绪");
            const wasReady = this.exposureState !== null;
            this.exposureState = result;
            for (const mode of ["panel", "immersive"] as const)
                if (!this.exposureProfiles[mode]) this.rememberExposure(mode, result);
            if (!wasReady && (this.exposureModalOpen || this.exposureSettingsOpen))
                this.exposureDraft = { ...this.exposureProfiles[useAppStore.getState().headDisplay.mode] };
            if (!wasReady) this.exposureMessage = "";
        } catch (error) {
            if (revision !== this.exposureRevision) return;
            this.exposureState = null;
            this.exposureMessage = error instanceof Error ? error.message : "相机未就绪";
        } finally { this.exposureReading = false; }
    }

    private async sendExposure(patch: Partial<ExposureSettings>, mode = useAppStore.getState().headDisplay.mode): Promise<boolean> {
        if (this.exposurePending) return false;
        this.exposurePending = true;
        this.exposureRevision++;
        try {
            const response = await fetch("/api/head-exposure", {
                method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(patch),
            });
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || "曝光设置未生效");
            this.exposureState = result;
            this.rememberExposure(mode, result);
            this.exposureActiveMode = mode;
            this.exposureMessage = "";
            return true;
        } catch (error) {
            this.exposureMessage = error instanceof Error ? error.message : "曝光设置未生效，请重试";
            return false;
        } finally {
            this.exposurePending = false;

        }
    }

    private restoreExposureMode(mode: ExposureDisplayMode) {
        const settings = this.exposureProfiles[mode];
        if (!settings || !this.exposureState || this.exposurePending || this.exposureReading || this.exposureActiveMode === mode) return;
        this.exposureActiveMode = mode;
        if (Object.entries(settings).some(([key, value]) => this.exposureState![key as keyof ExposureSettings] !== value))
            void this.sendExposure(settings, mode);
    }

    private async changeExposure(amount: number) {
        if (!this.exposureState || this.exposureState.mode !== "auto") return;
        await this.sendExposure({target_luma: Math.max(40,Math.min(160,this.exposureState.target_luma+amount))});
    }

	private recenter() {
		this.endDrag();
		GlobalRefs.teleopPanelRoot?.resetLayout();
		GlobalRefs.teleopPanelRoot?.recenter();
	}

	private endDrag() {
		const drag = this.drag;
		this.drag = null;
		if (GlobalRefs.teleopPanelRoot) GlobalRefs.teleopPanelRoot.dragging = false;
		if (drag) {
			drag.target.releasePointerCapture(drag.pointerId);
			const workspace = GlobalRefs.teleopPanelRoot;
			if (workspace) {
				const distance = workspace.measureVideoDistance();
				workspace.videoDistance = distance;
				workspace.setVideoDistance(distance);
			}
		}
	}

	update(delta: number) {
		presentVideoFrames();
        tickVideoDiagnostics(useAppStore.getState().headDisplay.mode, this.xrManager.isPresenting && this.xrManager.getSession()?.visibilityState === "visible");
		const workspace = GlobalRefs.teleopPanelRoot;
		const headMode = useAppStore.getState().headDisplay.mode;
		const immersive = headMode === "immersive";
		if (workspace && immersive !== this.lastWristImmersive) {
			for (const key of ["wrist_left", "wrist_right"]) {
				const camera = workspace.cameraFrames.get(key);
				this.documents.get(camera?.index ?? -1)?.rootElement?.setProperties({
					display: immersive ? "none" : "flex",
				});
			}
			this.lastWristImmersive = immersive;
		}
		if (headMode !== this.lastHeadMode || (useAppStore.getState().workspaceHidden && this.exposureModalOpen)) {
			this.closeExposure();
			this.lastHeadMode = headMode;
		}
		this.restoreExposureMode(headMode);
		workspace?.setExposurePanelOpen(this.exposureModalOpen && headMode === "immersive");
		workspace?.update(delta);
		if (this.drag && (!this.xrManager.getSession() || useAppStore.getState().teleopEngaged)) this.endDrag();
		if (!this.documents.size) return;
        if (this.exposureSettingsOpen || this.exposureModalOpen) {
            this.exposurePollElapsed += delta;
            if (this.exposurePollElapsed >= 1 && !this.exposurePending && !this.exposureDragging) {
                this.exposurePollElapsed = 0;
                void this.readExposure();
            }
        }
		this.displayElapsed += delta;
		if (this.displayElapsed < 0.1) return;
		this.displayElapsed = 0;
		const state = useAppStore.getState();
		const collection = state.collection;
		if (this.confirmation && this.confirmation.revision !== collection.revision) this.confirmation = null;
		const display = JSON.stringify([state.connectionStatus, state.connectionError, state.videoStatus,
			collection, state.collectionPending, state.collectionError, state.cameraConfig,
			state.robotFeedback, state.poseMode, state.teleopSettings, state.headDisplay.mode, workspace?.mode, workspace?.videoDistance, Boolean(this.drag), state.teleopEngaged, state.teleopPaused, state.teleopResumePending, state.gripValues, state.workspaceHidden, this.confirmation, this.exposureState, this.exposureDraft, this.exposureDragging, this.exposureSettingsOpen, this.exposureModalOpen, this.exposurePending, this.exposureMessage, alignment.state, alignment.open, alignment.pending, alignment.mode, alignment.side, alignment.error, alignment.f1Display, workspace?.immersiveRegistrationVideoReady]);
		if (display === this.lastDisplay) return;
		this.lastDisplay = display;
		const properties = (id: string, value: Record<string, unknown>) => {
			const changed: Record<string, unknown> = {};
			for (const [property, next] of Object.entries(value)) {
				const key = `${id}:${property}`;
				if (this.displayedProperties.get(key) === next) continue;
				this.displayedProperties.set(key, next);
				changed[property] = next;
			}
			if (Object.keys(changed).length) for (const document of this.documents.values()) document.getElementById(id)?.setProperties(changed);
		};
		const text = (id: string, value: string) => properties(id, { text: value });
		const connected = state.connectionStatus === "connected";
		const a = alignment.state;
		const gripHeld = a?.liveArms === true && (state.gripValues.left > .5 || state.gripValues.right > .5);
		const editing = a?.active === true && !alignment.pending && !gripHeld;
		const live = state.robotFeedback.status === "live" && workspace?.immersiveRegistrationVideoReady === true;
		properties("alignment-open", {display: !state.workspaceHidden && state.headDisplay.mode === "immersive" ? "flex" : "none"});
		text("alignment-dock-text", alignment.open ? "CLOSE" : state.teleopResumePending ? "回中" : "ALIGN");
        const f1 = GlobalRefs.immersiveRobot?.tfMode === true;
        const rendered = alignment.f1Display;
        const baseMm = a?.baseSpacingMm ?? 150;
        const synced = !f1 || (rendered !== null && rendered.source === (a?.bypass ? "compare" : "editing") &&
            rendered.revision === a?.revision &&
            rendered.baseSpacingMm === baseMm && a?.distanceMm !== undefined &&
            Math.abs(rendered.distanceMm - a.distanceMm) <= .011);
        const armsLive = a?.liveArms === true && !state.teleopPaused;
        text("alignment-live-text", armsLive ? "Pause arms" : "Enable arms");
        properties("alignment-live_arms", {opacity: editing && (armsLive || (live && f1 && synced)) ? 1 : .4,
            pointerEvents: editing && (armsLive || (live && f1 && synced)) ? "auto" : "none"});
        text("alignment-status", alignment.pending ? "Waiting for robot..." : a?.error ||
            (a?.active && !synced ? "Waiting for TF display..." :
            !a?.active ? alignment.error || "Calibration required" : !live ? "Waiting for live video/joints" :
            armsLive ? (state.teleopResumePending ? "Release all buttons / center sticks" :
                gripHeld ? "Arm control | release grips to edit" : "Live arms | hold grip to move") :
            alignment.error || (a?.dirty ? "Unsaved changes | motion paused" : "Motion paused")));
        const actual = f1 ? rendered?.distanceMm : a?.distanceMm;
        text("alignment-spacing", `Actual: ${actual?.toFixed(2) ?? "--"} mm | Base: ${baseMm} mm`);
		const profile = getHeadImmersiveConfig().calibration?.profile;
		text("alignment-title", profile && profile.length <= 8 ? `${profile} MODEL ALIGNMENT` : "MODEL ALIGNMENT");
		text("alignment-bypass-text", a?.bypass ? "Show edited" : profile && profile.length <= 8 ? `Compare ${profile}` : "Compare baseline");
		text("alignment-restore-distance-text", `Restore ${baseMm} mm`);
		for (const mm of alignmentSpacings) {
			const id = `alignment-spacing-${mm}`;
			properties(id, {opacity: editing ? 1 : .4, pointerEvents: editing ? "auto" : "none"});
		}
		const offsets = (side: "left" | "right") => {
			const o = a?.offsets?.[side];
			return o ? `${side === "left" ? "L" : "R"} mm ${o.mm.map(n=>n.toFixed(1)).join(" / ")} | deg ${o.deg.map(n=>n.toFixed(1)).join(" / ")}` : "--";
		};
		text("alignment-left", offsets("left"));
		text("alignment-right", offsets("right"));
		const endMode = alignment.mode === "E";
		const end = a?.endpointOffsets?.[alignment.side];
		properties("alignment-base-info", {display: endMode ? "none" : "flex"});
		properties("alignment-end-info", {display: endMode ? "flex" : "none"});
		properties("alignment-row-j7", {display: endMode ? "flex" : "none"});
		text("alignment-label-j7", `J7 wrist (°)  ${end?.wristDeg.toFixed(0) ?? "--"}`);
		text("alignment-reset-text", endMode ? "Reset this tool" : "Reset 150 mm");
		for (const axis of alignmentAxes) {
			const allowed = alignment.mode !== "B" || ["x", "ry", "rz"].includes(axis);
			properties(`alignment-row-${axis}`, {display: allowed ? "flex" : "none"});
			const rotation = axis.startsWith("r");
			const index = "xyz".indexOf(axis.slice(-1));
			const value = end ? (rotation ? end.deg[index] : end.mm[index]) : undefined;
			const label = endMode ? `${rotation ? "Rot " : "Local "}${axis.slice(-1).toUpperCase()} (${rotation ? "°" : "mm"})  ${value?.toFixed(1) ?? "--"}` :
				alignment.mode === "B" && axis === "x" ? "Outward (mm)" :
				alignment.mode === "B" && axis === "rz" ? "Outward (deg)" :
				alignment.mode === "B" && axis === "ry" ? "Mirror Rot Y (deg)" :
				({x:"X right (mm)", y:"Y forward (mm)", z:"Z up (mm)", rx:"Rot X (deg)", ry:"Rot Y (deg)", rz:"Rot Z (deg)"} as Record<AlignmentAxis,string>)[axis];
			text(`alignment-label-${axis}`, label);
		}
		for (const axis of alignmentStepAxes) {
			const available = editing && live && !a?.bypass && (axis !== "j7" || endMode);
			for (const suffix of ["minus", "plus"]) properties(`alignment-${axis}-${suffix}`, {opacity: available ? 1 : .4, pointerEvents: available ? "auto" : "none"});
		}
		for (const action of ["bypass", "undo", "reset", "restore_distance", "restore_layout", "transfer_left", "save"]) {
			const available = editing && (action !== "undo" || a?.canUndo) &&
                (action !== "save" || (!a?.bypass && synced)) &&
                (action !== "transfer_left" || (!a?.bypass && live && synced));
			const hidden = endMode && (action === "restore_distance" || action === "restore_layout" || action === "transfer_left");
			properties(`alignment-${action}`, {display: hidden ? "none" : "flex", opacity: available ? 1 : .4, pointerEvents: available && !hidden ? "auto" : "none"});
		}
        const exposure = this.exposureState;
        const editable = Boolean(exposure?.enabled) && !this.exposurePending;
        const settings = exposure ? {...exposure,...this.exposureDraft} : null;
        text("exposure-text", this.exposurePending ? "正在应用" : this.exposureMessage ||
             (exposure?.mode === "fixed" ? `固定 ${exposure.fixed_exposure_ms.toFixed(1)} ms` : String(exposure?.target_luma ?? "—")));
        for (const suffix of ["down","up"]) properties(`exposure-${suffix}`, {
            opacity: editable && exposure?.mode === "auto" ? 1 : .4,
            pointerEvents: editable && exposure?.mode === "auto" ? "auto" : "none",
        });
        text("exposure-title", state.headDisplay.mode === "immersive" ? "沉浸曝光" : "平面曝光");
        properties("console-controls", {display:this.exposureSettingsOpen?"none":"flex"});
        properties("exposure-controls", {display:this.exposureSettingsOpen||this.exposureModalOpen?"flex":"none"});
        for (const mode of ["auto","fixed"]) properties(`exposure-${mode}`, {
            backgroundColor:settings?.mode===mode?0x50665d:0x44535f,
            opacity:editable?1:.4, pointerEvents:editable?"auto":"none",
        });
        text("exposure-current", exposure ? `当前曝光 ${exposure.current_exposure_ms.toFixed(1)} ms · 两眼共用` : "相机未就绪");
        text("exposure-settings-status", this.exposurePending?"正在应用":this.exposureMessage || "保存后生效");
        properties("exposure-save", { opacity: editable ? 1 : .4, pointerEvents: editable ? "auto" : "none" });
        for (const [id,field,unit,mode] of exposureSliders) {
            const value = settings?.[field];
            const enabled = editable && settings?.mode===mode;
            text(`exposure-value-${id}`, value===undefined?"—":unit?`${value.toFixed(1)} ${unit}`:String(value));
            properties(`exposure-row-${id}`,{opacity:enabled?1:.4});
            const limits = !settings ? {} : id==="minimum" ? {min:settings.hardware_min_exposure_ms,max:Math.round((settings.max_exposure_ms-.1)*10)/10} :
                id==="maximum" ? {min:Math.round((settings.min_exposure_ms+.1)*10)/10,max:settings.hardware_max_exposure_ms} :
                id==="fixed" ? {min:settings.hardware_min_exposure_ms,max:settings.hardware_max_exposure_ms} : {};
            properties(`exposure-slider-${id}`,{...limits,...(value===undefined?{}:{value}),pointerEvents:enabled?"auto":"none"});
        }
		text("teleop-toggle-text", state.teleopPaused ? "启用控制" : state.teleopResumePending ? "松开按键" : "暂停控制");
		properties("teleop-toggle", { backgroundColor: state.teleopPaused || state.teleopResumePending ? 0x50665d : 0x785448, opacity: state.workspaceHidden ? 0.4 : 1 });
		text("workspace-visibility-text", state.workspaceHidden ? "显示 · 已暂停" : "隐藏");
		const dock = this.documents.get(workspace?.dockPanel.index ?? -1);
		if (dock && state.workspaceHidden !== this.lastWorkspaceHidden) {
			dock.rootElement?.setProperties({ width: state.workspaceHidden ? 260 : 1000 });
			dock.getElementById("panel-content")?.setProperties({ justifyContent: state.workspaceHidden ? "center" : "flex-start" });
			this.lastWorkspaceHidden = state.workspaceHidden;
		}
		properties("workspace-visibility-button", { width: state.workspaceHidden ? 240 : 118 });
		properties("workspace-drag-handle", { display: state.workspaceHidden ? "none" : "flex" });
		for (const id of ["video-nearer-button", "video-farther-button", "follow-mode-button", "head-display-button"]) properties(id, { display: state.workspaceHidden ? "none" : "flex" });
		const distanceConfig = headWindowDimensions();
		const planar = state.headDisplay.mode === "panel";
		properties("video-nearer-button", { opacity: !planar || workspace && workspace.videoDistance <= distanceConfig.distanceMin ? 0.4 : 1, pointerEvents: planar ? "auto" : "none" });
		properties("video-farther-button", { opacity: !planar || workspace && workspace.videoDistance >= distanceConfig.distanceMax ? 0.4 : 1, pointerEvents: planar ? "auto" : "none" });
		properties("recenter-button", { display: !state.workspaceHidden && planar ? "flex" : "none" });
		properties("exposure-open-immersive", { display: !state.workspaceHidden && !planar ? "flex" : "none" });
		text("head-display-text", state.headDisplay.mode === "immersive" ? "平面" : "沉浸");
		properties("head-display-button", { backgroundColor: state.headDisplay.mode === "immersive" ? 0x50665d : 0x35434e });
		const feedbackLabels = { live: "本体同步", partial: "部分同步", stale: "反馈过期", disconnected: "反馈断开", unavailable: "未接入本体", waiting: "等待本体" };
		workspace?.setStatus([
			[state.connectionError ? "连接异常" : connected ? "已连接" : state.connectionStatus === "connecting" ? "连接中" : "未连接", feedbackLabels[state.robotFeedback.status], state.teleopPaused ? "控制已暂停" : state.teleopResumePending ? "松开双手按键、摇杆回中" : "控制已启用"],
			[collection.current > 0 && collection.phase !== "completed" ? `${collection.current} / ${collection.total} 集` : collection.phase === "completed" ? "已完成" : "采集", collectionPhaseLabel(collection), collection.total > 0 ? `已存 ${collection.saved}` : "", ["recording", "resetting"].includes(collection.phase) ? collectionTime(collection) : ""],
		], collection.total > 0 ? collection.saved / collection.total : 0, connected && !state.connectionError, state.teleopPaused || state.teleopResumePending);
		properties("workspace-grip-line", { backgroundColor: state.teleopEngaged ? 0x657079 : this.drag ? 0xb6cdbf : 0x93a7b2 });
		text("follow-mode-text", workspace?.mode === "follow" ? "固定" : "跟随");
		properties("follow-mode-button", { backgroundColor: workspace?.mode === "follow" ? 0x50665d : 0x35434e });
		const controlsEnabled = connected && !state.teleopEngaged;
		text("speed-text", `${state.teleopSettings.speed.toFixed(2)} m/s`);
		text("turn-speed-text", `${state.teleopSettings.turnSpeed.toFixed(2)} rad/s`);
		for (const prefix of ["speed", "turn-speed"]) for (const suffix of ["down", "up"]) properties(`${prefix}-${suffix}`, { opacity: controlsEnabled ? 1 : 0.35 });
		for (const mode of ["gripper", "hand"] as const) {
			properties(`${mode}-mode-button`, { opacity: controlsEnabled ? 1 : 0.35, backgroundColor: state.poseMode === mode ? 0x50665d : 0x35434e });
		}
		const primary = this.primaryAction();
		text("collection-primary-text", state.collectionPending ? "处理中" : primary === "save" ? "结束录制 → 恢复环境" : primary === "next" ? "恢复完成 → 下一集" : collection.phase === "completed" ? "已完成" : "开始录制");
		properties("collection-primary", { opacity: !primary || state.collectionPending ? 0.4 : 1 });
		for (const action of ["redo", "stop"] as const) properties(`collection-${action}`, { display: collection.actions.includes(action) ? "flex" : "none", opacity: state.collectionPending ? 0.5 : 1 });
		const hint = state.connectionError || state.collectionError || (["offline", "idle", "unsupported"].includes(collection.phase) ? "请在桌面准备采集" : collection.phase === "error" ? "请查看桌面日志" : "");
		text("collection-hint", hint);
		properties("collection-hint", { display: hint ? "flex" : "none" });
		properties("collection-hint", { color: state.collectionError || state.connectionError ? 0xe0b695 : 0xafbec9 });
		properties("collection-confirm", { display: this.confirmation ? "flex" : "none" });
		properties("collection-content", { display: this.confirmation ? "none" : "flex" });
		text("confirm-title", this.confirmation?.action === "stop" ? "结束采集？" : "重录本集？");
		text("confirm-detail", "丢弃未保存内容");
		text("confirm-accept-text", "确认");
		for (const [side, key, label] of [["head", "head", "头部"], ["left", "wrist_left", "左手"], ["right", "wrist_right", "右手"]] as const) {
			const enabled = state.getCameraEnabled(key);
			text(`${side}-camera-text`, `${label} · ${enabled ? "开" : "关"}`);
			text(`${side}-camera-status`, enabled ? "已开启" : "已关闭");
			const camera = workspace?.cameraFrames.get(key);
			if (camera) this.documents.get(camera.index)?.getElementById("camera-label")?.setProperties({ color: enabled ? 0xe3ebee : 0x75858f });
			properties(`${side}-camera-button`, { backgroundColor: enabled ? 0x50665d : 0x44535f });
		}
		text("video-warning", state.videoStatus);
	}
}
