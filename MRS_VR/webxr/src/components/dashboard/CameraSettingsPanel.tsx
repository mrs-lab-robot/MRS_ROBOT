"use client";

import { Button } from "@/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useAppStore } from "@/lib/store";
import { HeadDisplaySettings } from "./HeadDisplaySettings";

const formatCameraLabel = (key: string) => {
	switch (key) {
		case "head":
			return "头部主视角";
		case "wrist_left":
			return "左腕视角";
		case "wrist_right":
			return "右腕视角";
		default:
			return key.replace(/[_-]/g, " ").replace(/\b\w/g, (l) => l.toUpperCase());
	}
};

export function CameraSettingsPanel() {
	const availableCameras = useAppStore((state) => state.availableCameras);
	const cameraConfig = useAppStore((state) => state.cameraConfig);
	const setCameraEnabled = useAppStore((state) => state.setCameraEnabled);
	const toggleAllCameras = useAppStore((state) => state.toggleAllCameras);
	const videoStatus = useAppStore((state) => state.videoStatus);

	const allEnabled =
		availableCameras.length > 0 &&
		availableCameras.every((key) => cameraConfig[key] !== false);

	return (
		<Card className="console-card">
			<CardHeader className="gap-3 pb-5">
				<CardTitle className="flex items-center justify-between text-lg">
					<span>视频视角</span>
					{availableCameras.length > 0 && (
						<Button
							variant="outline"
							size="sm"
							onClick={() => toggleAllCameras(!allEnabled)}
						>
							{allEnabled ? "全部关闭" : "全部开启"}
						</Button>
					)}
				</CardTitle>
				<CardDescription>
					按需开启画面，关闭不使用的视角。
				</CardDescription>
			</CardHeader>
			<CardContent className="space-y-4">
				{availableCameras.length === 0 && (
					<div className="text-sm text-muted-foreground">
						进入沉浸模式后获取可用视频通道。
					</div>
				)}
				{availableCameras.map((key) => (
					<div
						key={key}
						className="flex items-center justify-between gap-3 rounded-xl border border-border/60 bg-background/25 px-3 py-3"
					>
						<Label htmlFor={`camera-${key}`} className="text-sm font-normal">{formatCameraLabel(key)}</Label>
						<Switch
							id={`camera-${key}`}
							checked={cameraConfig[key] !== false}
							onCheckedChange={(checked) => setCameraEnabled(key, checked)}
						/>
					</div>
				))}
				{videoStatus && <p role="status" className="text-xs leading-5 text-muted-foreground">{videoStatus}</p>}
				<HeadDisplaySettings />
			</CardContent>
		</Card>
	);
}
