"use client";

import { ArrowUpRight, MoveHorizontal } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Button } from "@/components/ui/button";
import { useAppStore } from "@/lib/store";

export function TeleopPanel() {
	const teleopSettings = useAppStore((state) => state.teleopSettings);
	const setTeleopSettings = useAppStore((state) => state.setTeleopSettings);
	const poseMode = useAppStore((state) => state.poseMode);
	const setPoseMode = useAppStore((state) => state.setPoseMode);
	const leftHeld = useAppStore((state) => state.gripValues.left > 0.5);
	const rightHeld = useAppStore((state) => state.gripValues.right > 0.5);
	const connectionStatus = useAppStore((state) => state.connectionStatus);
	const connectionError = useAppStore((state) => state.connectionError);
	const modeLocked = leftHeld || rightHeld;
	const connected = connectionStatus === "connected";
	const channelLabel = connected ? "已连接" : connectionStatus === "connecting" ? "连接中" : "未连接";

	return (
		<Card className="console-card">
			<CardHeader className="gap-3 pb-5">
				<div className="flex flex-wrap items-center justify-between gap-3">
					<span className={connected ? "flex items-center gap-2 rounded-full border border-primary/25 bg-primary/5 px-3 py-1 text-xs text-primary" : "flex items-center gap-2 rounded-full border border-border px-3 py-1 text-xs text-muted-foreground"}>
						<span className={connected ? "h-1.5 w-1.5 rounded-full bg-primary" : "h-1.5 w-1.5 rounded-full bg-muted-foreground"} />
						控制通道 · {channelLabel}
					</span>
				</div>
				<CardTitle className="text-xl">双臂遥操作</CardTitle>
				<CardDescription>按住握把跟随手臂，松开即停止。左右手可独立控制。</CardDescription>
			</CardHeader>
			<CardContent className="space-y-6">
				{connectionError && <p role="alert" className="rounded-xl border border-destructive/25 px-3 py-2 text-sm text-destructive">{connectionError}</p>}
				<div className="grid grid-cols-2 gap-3" aria-live="polite">
					{(["left", "right"] as const).map((side) => {
						const held = side === "left" ? leftHeld : rightHeld;
						const active = connected && held;
						return (
							<div key={side} className={active ? "rounded-xl border border-primary/35 bg-primary/10 p-4" : "rounded-xl border border-border/70 bg-background/30 p-4"}>
								<div className="mb-4 flex items-center justify-between text-muted-foreground">
									<span className="text-xs tracking-widest">{side === "left" ? "L / 左臂" : "R / 右臂"}</span>
									<MoveHorizontal className={active ? "h-4 w-4 text-primary" : "h-4 w-4"} />
								</div>
								<p className={active ? "text-base font-medium text-primary" : "text-base font-medium text-foreground/80"}>{active ? "握把控制中" : held ? "握把按下 · 通道未连接" : "握把已松开"}</p>
							</div>
						);
					})}
				</div>
				<div className="space-y-3">
					<div className="flex items-center justify-between text-sm"><Label>末端模式</Label><span className="font-mono text-xs text-muted-foreground">{poseMode === "gripper" ? "AIM POSE" : "GRIP POSE"}</span></div>
					<div className="grid grid-cols-2 gap-2 rounded-xl border border-border/70 bg-background/30 p-1.5">
						{(["gripper", "hand"] as const).map((mode) => (
							<Button key={mode} type="button" disabled={modeLocked} aria-pressed={poseMode === mode} variant="ghost" className={poseMode === mode ? "h-11 bg-primary/15 text-primary hover:bg-primary/20 hover:text-primary" : "h-11 text-muted-foreground"} onClick={() => setPoseMode(mode)}>{mode === "gripper" ? "普通夹爪" : "灵巧手"}{poseMode === mode && <ArrowUpRight className="ml-2 h-3.5 w-3.5" />}</Button>
						))}
					</div>
					<p className="text-xs text-muted-foreground">{modeLocked ? "握把按下，松开双侧握把后可切换模式。" : "双侧握把松开时可切换末端模式。"}</p>
				</div>
				<div className="console-divider grid gap-6 pt-6 sm:grid-cols-2">
					<div className="space-y-4">
						<div className="flex items-center justify-between gap-2"><Label htmlFor="speed-slider" className="text-xs text-muted-foreground">底盘平移上限</Label><span className="font-mono text-sm">{teleopSettings.speed.toFixed(2)} <span className="text-xs text-muted-foreground">m/s</span></span></div>
						<Slider id="speed-slider" min={0} max={2} step={0.01} value={[teleopSettings.speed]} onValueChange={(value) => setTeleopSettings({ speed: value[0] })} />
					</div>
					<div className="space-y-4">
						<div className="flex items-center justify-between gap-2"><Label htmlFor="turn-speed-slider" className="text-xs text-muted-foreground">底盘旋转上限</Label><span className="font-mono text-sm">{teleopSettings.turnSpeed.toFixed(2)} <span className="text-xs text-muted-foreground">rad/s</span></span></div>
						<Slider id="turn-speed-slider" min={0} max={2} step={0.01} value={[teleopSettings.turnSpeed]} onValueChange={(value) => setTeleopSettings({ turnSpeed: value[0] })} />
					</div>
				</div>
			</CardContent>
		</Card>
	);
}
