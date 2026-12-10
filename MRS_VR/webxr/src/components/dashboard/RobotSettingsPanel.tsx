"use client";

import { Box } from "lucide-react";
import { Card, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { useAppStore } from "@/lib/store";
import { robotFeedbackText } from "@/xr/robot_feedback";

export function RobotSettingsPanel() {
	const robotVisible = useAppStore((state) => state.robotSettings.robotVisible);
	const setRobotSettings = useAppStore((state) => state.setRobotSettings);
	const feedback = useAppStore((state) => state.robotFeedback);

	return (
		<Card className="console-card">
			<CardHeader className="gap-3">
				<div className="flex items-center justify-between gap-3">
					<CardTitle className="flex items-center gap-2 text-lg"><Box className="h-4 w-4 text-primary" />本体状态模型</CardTitle>
					<Switch id="robot-visible" aria-label="显示本体状态模型" checked={robotVisible} onCheckedChange={(checked) => setRobotSettings({ robotVisible: checked })} />
				</div>
				<p role="status" className={feedback.status === "live" ? "text-xs text-primary" : "text-xs text-muted-foreground"}>{robotFeedbackText(feedback)}</p>
			</CardHeader>
		</Card>
	);
}
