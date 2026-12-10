"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { useAppStore } from "@/lib/store";

export function AdvancedSettingsPanel() {
	const [isOpen, setIsOpen] = useState(false);

	const advancedSettings = useAppStore((state) => state.advancedSettings);
	const setAdvancedSettings = useAppStore((state) => state.setAdvancedSettings);

	const { updateRate } = advancedSettings;

	const handleUpdateRateChange = (value: number[]) => {
		setAdvancedSettings({ updateRate: value[0] });
	};

	return (
		<Card className="console-card">
			<CardHeader className="py-5">
				<button type="button" className="flex items-center justify-between gap-4 text-left" aria-expanded={isOpen} aria-controls="frequency-settings" onClick={() => setIsOpen(!isOpen)}>
					<div className="space-y-2">
						<CardTitle className="text-sm">控制发送频率 <span className="ml-2 font-mono font-normal text-primary">{updateRate} Hz</span></CardTitle>
						<CardDescription className="text-xs">实际发送频率受头显刷新率限制</CardDescription>
					</div>
					{isOpen ? (
						<ChevronUp className="h-4 w-4" />
					) : (
						<ChevronDown className="h-4 w-4" />
					)}
				</button>
			</CardHeader>
			{isOpen && (
				<CardContent id="frequency-settings" className="space-y-6">
					<div className="space-y-4">
						<h4 className="text-sm font-medium leading-none text-muted-foreground">
							控制数据
						</h4>

						<div className="space-y-2">
							<div className="flex items-center justify-between">
								<Label htmlFor="update-rate">目标发送频率</Label>
								<span className="text-sm text-muted-foreground">
									{updateRate} Hz
								</span>
							</div>
							<Slider
								id="update-rate"
								min={30}
								max={100}
								step={1}
								value={[updateRate]}
								onValueChange={handleUpdateRateChange}
							/>
						</div>

					</div>
				</CardContent>
			)}
		</Card>
	);
}
