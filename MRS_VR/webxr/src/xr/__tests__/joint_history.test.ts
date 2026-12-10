import { describe, expect, it } from "vitest";
import { JointHistory, isRobotStamp } from "../joint_history";

const t = 1796886000000000;
describe("capture-time joint history", () => {
	it("interpolates arm and head at the same image timestamp using independent sample times", () => {
		const h = new JointHistory();
		h.add({arm: 0, head: 1}, {arm: t, head: t + 10000});
		h.add({arm: 2, head: 3}, {arm: t + 40000, head: t + 50000});
		expect(h.at(t + 20000, ["arm", "head"], 100000)).toEqual({arm: 1, head: 1.5});
	});
	it("rejects missing joints, extrapolation, wide gaps and monotonic fallback timestamps", () => {
		const h = new JointHistory();
		h.add({arm: 0}, {arm: t});
		h.add({arm: 2}, {arm: t + 200000});
		expect(h.at(t, ["arm"], 100000)).toEqual({arm: 0});
		expect(h.at(t + 100000, ["arm"], 100000)).toBeNull();
		expect(h.at(t + 200001, ["arm"], 100000)).toBeNull();
		expect(h.at(t, ["head"], 100000)).toBeNull();
		expect(isRobotStamp(123456789)).toBe(false);
	});
	it("handles repeated snapshots without inventing newer samples and clears on reconnect", () => {
		const h = new JointHistory();
		h.add({arm: 0}, {arm: t});
		h.add({arm: 0}, {arm: t});
		expect(h.at(t + 1, ["arm"], 100000)).toBeNull();
		h.clear();
		expect(h.at(t, ["arm"], 100000)).toBeNull();
	});
	it("does not mix samples across a backwards clock reset", () => {
		const h = new JointHistory();
		h.add({arm: 1, head: 2}, {arm: t, head: t});
		h.add({arm: 3}, {arm: t - 3000000});
		expect(h.at(t, ["head"], 100000)).toBeNull();
	});
});
