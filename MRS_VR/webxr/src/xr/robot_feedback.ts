import { type Object3D, Quaternion, Vector3 } from "three";

type JointDefinition = {
	name: string;
	link: string;
	type: "revolute" | "continuous" | "prismatic";
	axis: [number, number, number];
	mimic?: { joint: string; multiplier: number; offset: number };
};

export type RobotFeedbackDisplay = {
	status: "waiting" | "live" | "partial" | "stale" | "unavailable" | "disconnected";
	tracked: number;
	total: number;
};

export const robotFeedbackText = ({ status, tracked, total }: RobotFeedbackDisplay) => {
	if (status === "live") return `本体反馈 · 实时 ${tracked}/${total} 关节`;
	if (status === "partial") return `本体反馈 · 部分 ${tracked}/${total} 关节`;
	if (status === "stale") return "本体反馈已过期 · 保留最后姿态";
	if (status === "unavailable") return "本体反馈未启动 · 请检查 ROS 订阅";
	if (status === "disconnected") return "本体反馈已断开 · 保留最后姿态";
	return "本体反馈 · 等待关节数据";
};

export class ArticulatedRobot {
	private joints;
	private rotation = new Quaternion();
	private offset = new Vector3();
	readonly total: number;

	constructor(model: Object3D) {
		const definitions = model.userData.kinematics as JointDefinition[];
		if (!Array.isArray(definitions)) throw new Error("本体模型缺少关节层级");
		this.joints = definitions.map((definition) => {
			const node = model.getObjectByName(definition.link);
			if (!node) throw new Error(`本体模型缺少 ${definition.link}`);
			return {
				...definition, node,
				axis: new Vector3(...definition.axis).normalize(),
				position: node.position.clone(),
				quaternion: node.quaternion.clone(),
			};
		});
		this.total = this.joints.filter((joint) => !joint.mimic).length;
	}

	apply(positions: Record<string, number>) {
		let tracked = 0;
		for (const joint of this.joints) {
			const source = joint.mimic ? positions[joint.mimic.joint] : positions[joint.name];
			if (typeof source !== "number" || !Number.isFinite(source)) continue;
			const value = joint.mimic ? source * joint.mimic.multiplier + joint.mimic.offset : source;
			if (!joint.mimic) tracked++;
			if (joint.type === "prismatic") {
				this.offset.copy(joint.axis).applyQuaternion(joint.quaternion).multiplyScalar(value);
				joint.node.position.copy(joint.position).add(this.offset);
			} else {
				this.rotation.setFromAxisAngle(joint.axis, value);
				joint.node.quaternion.copy(joint.quaternion).multiply(this.rotation);
			}
		}
		return tracked;
	}
}
