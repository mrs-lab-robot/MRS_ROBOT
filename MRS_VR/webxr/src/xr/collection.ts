import { useAppStore } from "../lib/store";

export type CollectionAction = "start" | "save" | "redo" | "next" | "stop";

export type CollectionState = {
	phase: string;
	revision: string;
	saved: number;
	current: number;
	total: number;
	elapsed_s: number;
	duration_s: number;
	actions: CollectionAction[];
	message: string;
};

export const emptyCollection: CollectionState = {
	phase: "offline", revision: "", saved: 0, current: 0, total: 0,
	elapsed_s: 0, duration_s: 0, actions: [], message: "请在桌面准备 VR 采集",
};

const phaseLabels: Record<string, string> = {
	offline: "未连接采集", idle: "等待桌面准备", ready: "准备就绪",
	starting: "正在准备录制", recording: "正在录制", resetting: "整理环境",
	saving: "正在结束本集", saved: "正在保存", rerecording: "正在重录",
	stopping: "正在结束采集", stopped: "采集已结束", completed: "采集完成",
	unsupported: "请切换真机采集",
	error: "采集异常",
};

export const collectionPhaseLabel = (state: CollectionState) => phaseLabels[state.phase] ?? "正在同步";

export function collectionTime(state: CollectionState): string {
	const format = (value: number) => {
		const seconds = Math.max(0, Math.floor(value));
		return `${Math.floor(seconds / 60).toString().padStart(2, "0")}:${(seconds % 60).toString().padStart(2, "0")}`;
	};
	return `${format(state.elapsed_s)} / ${format(state.duration_s)}`;
}

export function collectionHint(state: CollectionState): string {
	if (state.phase === "recording") return "完成动作后保存本集；不满意可重录";
	if (state.phase === "resetting") return "控制已暂停，可隐藏画面整理环境；结束后进入下一集，也会按桌面设定时间自动继续";
	if (state.phase === "error") return "请查看桌面采集日志，确认后重新准备采集";
	if (state.phase === "ready" && !state.actions.includes("start")) return "采集条件暂未就绪，请查看桌面检查结果";
	if (state.phase === "ready") return "配置已在桌面准备，点击开始采集";
	if (state.phase === "completed") return `已保存全部 ${state.saved} 集`;
	if (state.phase === "stopped") return `已保留 ${state.saved} 集；下一次采集请在桌面准备`;
	if (["offline", "idle", "unsupported"].includes(state.phase)) return "戴头显前，在桌面设置参数并点击「准备 VR 采集」";
	return "正在处理，请稍候";
}

export class CollectionClient {
	private timer: ReturnType<typeof setInterval>;
	private reading = false;
	private stopped = false;
	private waitingRevision: string | null = null;
	private commandStarted = 0;
	private controller = new AbortController();

	constructor() {
		void this.refresh();
		this.timer = setInterval(() => void this.refresh(), 500);
	}

	async refresh() {
		if (this.reading || this.stopped) return;
		this.reading = true;
		try {
			const response = await fetch("/api/collection", { cache: "no-store", signal: this.controller.signal });
			if (!response.ok) throw new Error("采集状态暂不可用");
			const state = await response.json() as CollectionState;
			if (this.stopped) return;
			if (this.waitingRevision !== null && state.revision !== this.waitingRevision) {
				this.waitingRevision = null;
				useAppStore.setState({ collectionPending: false });
			} else if (this.waitingRevision !== null && performance.now() - this.commandStarted > 8000) {
				this.waitingRevision = null;
				useAppStore.setState({ collectionPending: false, collectionError: "尚未确认操作结果，请查看当前采集状态" });
			}
			const previousPhase = useAppStore.getState().collection.phase;
			useAppStore.setState({ collection: state });
			if (state.phase === "resetting" && previousPhase !== "resetting") useAppStore.getState().setTeleopPaused(true);
		} catch {
			if (!this.stopped) useAppStore.setState({ collection: emptyCollection });
		} finally {
			this.reading = false;
		}
	}

	async command(action: CollectionAction, revision: string) {
		const state = useAppStore.getState();
		if (state.collectionPending || !state.collection.actions.includes(action)) return;
		if (action === "save" || action === "stop") state.setTeleopPaused(true);
		useAppStore.setState({ collectionPending: true, collectionError: "" });
		this.waitingRevision = revision;
		this.commandStarted = performance.now();
		try {
			const response = await fetch("/api/collection", {
				method: "POST", headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ action, revision }), signal: this.controller.signal,
			});
			const result = await response.json();
			if (!response.ok || !result.accepted) throw new Error(result.error || "采集操作未完成");
		} catch (error) {
			this.waitingRevision = null;
			if (!this.stopped) useAppStore.setState({ collectionPending: false, collectionError: error instanceof Error ? error.message : "采集连接中断" });
		}
		void this.refresh();
	}

	close() {
		this.stopped = true;
		clearInterval(this.timer);
		this.controller.abort();
	}
}

let client: CollectionClient | null = null;

export function connectCollection() {
	client = new CollectionClient();
	return () => { client?.close(); client = null; };
}

export function requestCollection(action: CollectionAction, revision: string) {
	return client?.command(action, revision);
}
