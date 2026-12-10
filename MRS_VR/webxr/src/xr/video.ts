import { receivedVideoFrame, canvasVideoFrame, resetVideoDiagnostics, type FrameTiming } from "./video_diagnostics";

export type VideoView = "main" | "left" | "right" | "stereo";

export function activeVideoViews(config: Record<string, boolean>): VideoView[] {
	const views: VideoView[] = [];
	if (config.head !== false) views.push("main");
	if (config.wrist_left !== false) views.push("left");
	if (config.wrist_right !== false) views.push("right");
	return views;
}

export function parseVideoFrame(packet: ArrayBuffer): {
	type: "key" | "delta";
	timestamp: number;
	data: Uint8Array;
} | null {
	if (packet.byteLength <= 9) return null;
	const header = new DataView(packet);
	return {
		type: (header.getUint8(0) & 1) !== 0 ? "key" : "delta",
		timestamp: Number(header.getBigUint64(1, false)),
		data: new Uint8Array(packet, 9),
	};
}

// equirectangular_sbs: logical left first, each half spans 160x120 degrees.
export type VideoLayout = "mono" | "side_by_side" | "equirectangular_sbs";

type StreamConfig = {
	type: "config";
	codec: string;
	width: number;
	height: number;
	layout: VideoLayout;
};

const activeClients = new Set<VideoClient>();

export function presentVideoFrames() {
	for (const client of activeClients) client.present();
}

export class VideoClient {
	private layout: VideoLayout = "mono";
	private canvas = document.createElement("canvas");
	private socket: WebSocket | null = null;
	private decoder: VideoDecoder | null = null;
	private stopped = false;
	private reconnectTimer: number | null = null;
	private needsKeyframe = true;
	private decoderConfig: VideoDecoderConfig | null = null;
	private pendingTimings = new Map<number, FrameTiming>();
	private pendingFrame: { frame: VideoFrame; timing: FrameTiming | undefined } | null = null;
	private context: CanvasRenderingContext2D;

	constructor(
		private view: VideoView,
		private onFrame: (canvas: HTMLCanvasElement, layout: VideoLayout, sourceTimestampUs: number) => void,
		private onStatus: (message: string) => void,
	) {
		const context = this.canvas.getContext("2d", { alpha: false });
		if (!context) throw new Error("Canvas 2D context unavailable");
		this.context = context;
		if (typeof VideoDecoder === "undefined") {
			this.onStatus(`视频不可用：当前浏览器不支持 WebCodecs (${this.view})`);
			return;
		}
		activeClients.add(this);
		this.connect();
	}

	private connect() {
		if (this.stopped) return;
		const protocol = location.protocol === "https:" ? "wss:" : "ws:";
		this.socket = new WebSocket(`${protocol}//${location.host}/video/${this.view}`);
		this.socket.binaryType = "arraybuffer";
		this.socket.onmessage = (event) => {
            const receivedAt = performance.now();
			if (typeof event.data === "string") {
				try {
					this.configure(JSON.parse(event.data) as StreamConfig);
				} catch (error) {
					this.onStatus(`视频配置错误 (${this.view}): ${String(error)}`);
				}
			} else if (event.data instanceof ArrayBuffer) {
				this.decode(event.data, receivedAt);
			}
		};
		this.socket.onclose = () => {
			if (this.decoder?.state !== "closed") this.decoder?.close();
			this.decoder = null;
			this.needsKeyframe = true;
			this.clearTimings();
			if (!this.stopped) {
				this.onStatus(`视频连接已断开 (${this.view})，正在重试`);
				this.reconnectTimer = window.setTimeout(() => this.connect(), 1500);
			}
		};
		this.socket.onerror = () => this.onStatus(`视频连接错误 (${this.view})`);
	}

	private configure(config: StreamConfig) {
		if (config.type !== "config" || !config.codec.startsWith("avc1.") ||
			config.width < 1 || config.height < 1) return;
		if (this.decoder?.state !== "closed") this.decoder?.close();
		this.layout = config.layout;
		this.canvas = document.createElement("canvas");
		this.canvas.width = config.width;
		this.canvas.height = config.height;
		this.context = this.canvas.getContext("2d", { alpha: false })!;
		this.needsKeyframe = true;
			this.clearTimings();
		this.decoder = new VideoDecoder({
			output: (frame) => {
                const outputAt = performance.now();
				const timing = this.pendingTimings.get(frame.timestamp);
                this.pendingTimings.delete(frame.timestamp);
                if (timing) timing.t3 = outputAt;
				if (this.pendingFrame) {
					if (this.pendingFrame.timing) this.pendingFrame.timing.outcome = "superseded-before-render";
					this.pendingFrame.frame.close();
				}
				this.pendingFrame = { frame, timing };
			},
			error: (error) => {
				this.onStatus(`视频解码错误 (${this.view}): ${error.message}`);
				this.socket?.close();
			},
		});
		try {
			this.decoderConfig = { codec: config.codec, optimizeForLatency: true,
				...(this.view === "main" ? { colorSpace: { matrix: "smpte170m", primaries: "bt709", transfer: "bt709", fullRange: false } as VideoColorSpaceInit } : {}) };
			this.decoder.configure(this.decoderConfig);
		} catch (error) {
			this.onStatus(`视频编解码器不可用 (${this.view}): ${String(error)}`);
			if (this.decoder.state !== "closed") this.decoder.close();
			this.decoder = null;
		}
	}

	private clearTimings() {
        if (this.pendingFrame) {
            if (this.pendingFrame.timing) this.pendingFrame.timing.outcome = "decoder-reset";
            this.pendingFrame.frame.close();
            this.pendingFrame = null;
        }
        for (const row of this.pendingTimings.values()) row.outcome = "decoder-reset";
        this.pendingTimings.clear(); resetVideoDiagnostics(this.view);
    }

    private decode(packet: ArrayBuffer, t1: number) {
		const chunk = parseVideoFrame(packet);
		if (!chunk || !this.decoder || this.decoder.state !== "configured") return;
        const timing = receivedVideoFrame(this.view, chunk.timestamp, this.decoder.decodeQueueSize, t1);
		if (this.decoder.decodeQueueSize > 5) {
			// Discard queued old work; dropping only incoming frames leaves latency behind.
			this.decoder.reset();
			this.decoder.configure(this.decoderConfig!);
			this.needsKeyframe = true;
			this.clearTimings();
			this.onStatus(`视频解码等待关键帧 (${this.view})`);
		}
        if (this.needsKeyframe && chunk.type !== "key") { timing.outcome = "waiting-keyframe"; return; }
		if (chunk.type === "key") this.needsKeyframe = false;
		try {
			const encoded = new EncodedVideoChunk(chunk);
            timing.t2 = performance.now(); timing.outcome = "decoding";
            this.pendingTimings.set(chunk.timestamp, timing);
            if (this.pendingTimings.size > 180) this.pendingTimings.delete(this.pendingTimings.keys().next().value!);
            this.decoder.decode(encoded);
		} catch (error) {
			this.needsKeyframe = true;
			this.clearTimings();
			this.onStatus(`视频帧丢失 (${this.view}): ${String(error)}`);
		}
	}

	present() {
		const pending = this.pendingFrame;
		if (!pending) return;
		this.pendingFrame = null;
		const sourceTimestampUs = pending.frame.timestamp;
		try {
			this.context.drawImage(pending.frame, 0, 0, this.canvas.width, this.canvas.height);
			if (pending.timing) {
				pending.timing.t4 = performance.now();
				canvasVideoFrame(pending.timing);
			}
		} finally { pending.frame.close(); }
		this.onFrame(this.canvas, this.layout, sourceTimestampUs);
	}

	close() {
		this.stopped = true;
		activeClients.delete(this);
		this.clearTimings();
		if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
		this.socket?.close();
		if (this.decoder?.state !== "closed") this.decoder?.close();
		this.decoder = null;
	}
}
