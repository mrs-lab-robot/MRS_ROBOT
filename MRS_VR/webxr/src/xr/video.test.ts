import { describe, expect, it, vi } from "vitest";
import { parseVideoFrame, activeVideoViews, VideoClient, presentVideoFrames } from "./video";

vi.mock("./video_diagnostics", () => ({
	receivedVideoFrame: vi.fn(), canvasVideoFrame: vi.fn(), resetVideoDiagnostics: vi.fn(),
}));

describe("OpenFlex video wire format", () => {
	it("extracts keyframe flag, big endian microsecond timestamp and Annex-B bytes", () => {
		const packet = new Uint8Array([1, 0, 0, 0, 0, 0, 0, 0, 42, 0, 0, 0, 1, 0x65]);
		expect(parseVideoFrame(packet.buffer)).toEqual({
			type: "key",
			timestamp: 42,
			data: new Uint8Array([0, 0, 0, 1, 0x65]),
		});
	});

	it("rejects short packets instead of feeding truncated data to decoder", () => {
		expect(parseVideoFrame(new Uint8Array([1, 0, 0]).buffer)).toBeNull();
	});

	it("opens only enabled streams so disabled wrist cameras consume no video bandwidth", () => {
		expect(activeVideoViews({ head: true, wrist_left: false, wrist_right: false })).toEqual(["main"]);
		expect(activeVideoViews({ head: true, wrist_left: true, wrist_right: false })).toEqual(["main", "left"]);
	});
});


describe("stereo video metadata", () => {
	it("passes the side-by-side layout to the scene without changing the frame size", () => {
		const canvas = { width: 0, height: 0, getContext: () => ({ drawImage: vi.fn() }) };
		const frame = vi.fn();
		const close = vi.fn();
		let output: (frame: unknown) => void = () => {};
		let socket: { onmessage: (event: unknown) => void };
		vi.stubGlobal("document", { createElement: () => canvas });
		vi.stubGlobal("WebSocket", class {
			constructor() { socket = this as unknown as typeof socket; }
			close() {}
		});
		vi.stubGlobal("location", { protocol: "https:", host: "localhost" });
		vi.stubGlobal("VideoDecoder", class {
			state = "configured";
			constructor(options: { output: typeof output }) { output = options.output; }
			configure() {}
			close() { this.state = "closed"; }
		});
		try {
			const client = new VideoClient("main", frame, vi.fn());
			socket!.onmessage({ data: JSON.stringify({ type: "config", codec: "avc1.640033", width: 3840, height: 1080, layout: "side_by_side" }) });
			const supersededClose = vi.fn();
			output({ close: supersededClose });
			output({ close });
			expect(frame).not.toHaveBeenCalled();
			expect(supersededClose).toHaveBeenCalledOnce();
			expect(close).not.toHaveBeenCalled();
			presentVideoFrames();
			expect(frame).toHaveBeenCalledWith(canvas, "side_by_side");
			expect([canvas.width, canvas.height]).toEqual([3840, 1080]);
			expect(close).toHaveBeenCalledOnce();
			presentVideoFrames();
			expect(frame).toHaveBeenCalledTimes(1);
			const pendingClose = vi.fn();
			output({ close: pendingClose });
			client.close();
			expect(pendingClose).toHaveBeenCalledOnce();
			presentVideoFrames();
			expect(frame).toHaveBeenCalledTimes(1);
		} finally { vi.unstubAllGlobals(); }
	});
});
