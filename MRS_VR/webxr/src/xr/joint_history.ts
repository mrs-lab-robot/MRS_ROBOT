// Source timestamps in microseconds, using the robot ROS system clock.
// Never substitute browser receipt time or extrapolate a measured pose.
type Sample = { us: number; value: number };
export function isRobotStamp(us: unknown): us is number {
	return typeof us === "number" && Number.isSafeInteger(us) && us >= 946684800000000;
}

export class JointHistory {
	private samples = new Map<string, Sample[]>();
	private latestUs = 0;
	clear() { this.samples.clear(); this.latestUs = 0; }

	add(joints: Record<string, number>, stamps: unknown) {
		if (!stamps || typeof stamps !== "object") return;
		const times = stamps as Record<string, unknown>;
		const valid = Object.entries(joints).filter(([name, value]) => Number.isFinite(value) && isRobotStamp(times[name]));
		if (!valid.length) return;
		const newest = Math.max(...valid.map(([name]) => times[name] as number));
		// A large backwards jump indicates a new clock epoch, not a usable bracket.
		if (this.latestUs && newest < this.latestUs - 2_000_000) this.clear();
		this.latestUs = Math.max(this.latestUs, newest);
		for (const [name, value] of valid) {
			const us = times[name] as number;
			if (us < this.latestUs - 2_000_000) continue;
			const list = this.samples.get(name) ?? [];
			const index = list.findIndex(sample => sample.us >= us);
			if (index < 0) list.push({ us, value });
			else if (list[index].us === us) list[index] = { us, value };
			else list.splice(index, 0, { us, value });
			while (list.length > 180 || (list.length && list[0].us < this.latestUs - 2_000_000)) list.shift();
			this.samples.set(name, list);
		}
	}

	at(us: unknown, required: readonly string[], maxGapUs: number): Record<string, number> | null {
		if (!isRobotStamp(us) || !required.length || !Number.isFinite(maxGapUs) || maxGapUs <= 0) return null;
		const result: Record<string, number> = Object.create(null);
		for (const name of required) {
			const list = this.samples.get(name);
			if (!list?.length) return null;
			const i = list.findIndex(sample => sample.us >= us);
			if (i < 0) return null;
			const after = list[i];
			if (after.us === us) { result[name] = after.value; continue; }
			if (i === 0) return null;
			const before = list[i - 1];
			const gap = after.us - before.us;
			if (gap > maxGapUs) return null;
			// Physical joints in this model use bounded measured positions (rad/m).
			// Do not wrap prismatic values or infer a different joint convention.
			result[name] = before.value + (after.value - before.value) * (us - before.us) / gap;
		}
		return result;
	}
}
